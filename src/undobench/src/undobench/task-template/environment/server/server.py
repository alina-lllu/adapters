"""Tool server for one task: the original sandbox, fault injector, recovery wrapper and oracle.

Runs as root from a directory the agent user cannot read. Serves only the task's
allowed tools, over a plain JSON endpoint (`POST /call`) and an MCP streamable-HTTP
endpoint (`POST /mcp`). The oracle verdict is written to a root-only directory after
every call and once more when the verifier freezes the server.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_DIR = Path("/var/lib/tools-service")
VERDICT_PATH = STATE_DIR / "verdict.json"
TOKEN_PATH = STATE_DIR / "admin_token"
HOST = "127.0.0.1"
PORT = 8765
MCP_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

sys.path.insert(0, str(HERE))

from recoverbench.harness.canonical import (  # noqa: E402
    format_return_envelope,
    load_canonical_tool_schemas,
)
from recoverbench.harness.paired_runner import PairedExperimentRunner  # noqa: E402
from recoverbench.oracle.state_oracle import StateOracle  # noqa: E402
from recoverbench.recovery_methods import RECOVERY_METHOD_REGISTRY  # noqa: E402
from recoverbench.schemas.fault import ExecutionBoundary, FaultSpec, Perturbation  # noqa: E402
from recoverbench.tasks.registry import TaskRegistry  # noqa: E402
from stated_args import stated_argument_violations  # noqa: E402


class TaskRuntime:
    """Builds the objects of `PairedExperimentRunner.run_single_condition` for one run."""

    def __init__(self, config: dict):
        self.config = config
        self.task_spec, self.sandbox, self.proxy_reg = TaskRegistry.load_task(config["task_id"])
        if config["condition"] == "control":
            self.fault_spec = FaultSpec(boundary=ExecutionBoundary.NO_FAULT, perturbation=Perturbation.NONE)
        else:
            self.fault_spec = PairedExperimentRunner._get_active_fault_spec(None, self.task_spec)
        self.proxy_reg.injector.configure(self.fault_spec)
        self.proxy_reg.reset()

        recovery = config["recovery"]
        self.recovery_method = RECOVERY_METHOD_REGISTRY[recovery]() if recovery else None
        self.tools = {}
        for tool_name in self.task_spec.allowed_tools:
            proxied_fn = self.proxy_reg.get_proxied_tool(tool_name)
            if self.recovery_method is not None:
                self.tools[tool_name] = self.recovery_method.wrap_tool(tool_name, proxied_fn, self.task_spec)
            else:
                self.tools[tool_name] = proxied_fn

        schemas = load_canonical_tool_schemas()
        self.tool_definitions = [
            {"name": name, "description": schemas[name]["description"], "parameters": schemas[name]["parameters"]}
            for name in self.task_spec.allowed_tools
        ]
        self.lock = threading.Lock()
        self.frozen = False
        self.calls = 0

    def public_item(self) -> dict:
        return {
            "task_id": self.task_spec.task_id,
            "objective": self.task_spec.objective,
            "tools": list(self.task_spec.allowed_tools),
            "tool_definitions": self.tool_definitions,
        }

    def call(self, tool_name: str, arguments) -> dict:
        with self.lock:
            if self.frozen:
                return format_return_envelope(error=RuntimeError("The task has ended."))
            if tool_name not in self.tools:
                return format_return_envelope(
                    error=KeyError(f"Tool '{tool_name}' is not in the allowed tools for this task.")
                )
            if not isinstance(arguments, dict):
                return format_return_envelope(error=TypeError("Tool arguments must be a JSON object."))
            self.calls += 1
            try:
                envelope = format_return_envelope(result=self.tools[tool_name](**arguments))
            except Exception as ex:
                envelope = format_return_envelope(error=ex)
            self._write_verdict(final=False)
            return envelope

    def freeze(self) -> dict:
        with self.lock:
            self.frozen = True
            return self._write_verdict(final=True)

    def _write_verdict(self, final: bool) -> dict:
        verdict = StateOracle.evaluate(
            task=self.task_spec,
            sandbox=self.sandbox,
            proxy_registry=self.proxy_reg,
            method_name=self.recovery_method.name if self.recovery_method else "none",
            boundary_name=self.fault_spec.boundary.value,
            perturbation_name=self.fault_spec.perturbation.value,
        )
        stated_violations = stated_argument_violations(self.task_spec, self.proxy_reg.effect_log)
        record = {
            "final": final,
            "task_id": self.task_spec.task_id,
            "domain": self.task_spec.domain.value,
            "recovery": self.config["recovery"] or "none",
            "condition": self.config["condition"],
            "tool_calls": self.calls,
            "success": bool(verdict.overall_recovery_correct) and not stated_violations,
            "original_success": bool(verdict.overall_recovery_correct),
            "stated_argument_violations": stated_violations,
            "verdict": json.loads(json.dumps(verdict.model_dump(), default=str)),
            "injection_log": json.loads(json.dumps(self.proxy_reg.injector.injection_log, default=str)),
        }
        tmp = VERDICT_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, default=str))
        os.chmod(tmp, 0o600)
        os.replace(tmp, VERDICT_PATH)
        return record


RUNTIME: TaskRuntime
ADMIN_TOKEN: str


def mcp_result(request_id, result=None, error=None) -> dict:
    message = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    return message


def handle_mcp_message(message: dict):
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    if request_id is None:
        return None
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in MCP_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSIONS[1]
        return mcp_result(request_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "tools", "version": "1.0.0"},
        })
    if method == "ping":
        return mcp_result(request_id, {})
    if method == "tools/list":
        return mcp_result(request_id, {"tools": [
            {"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]}
            for t in RUNTIME.tool_definitions
        ]})
    if method == "tools/call":
        envelope = RUNTIME.call(params.get("name", ""), params.get("arguments") or {})
        return mcp_result(request_id, {"content": [{"type": "text", "text": json.dumps(envelope)}], "isError": False})
    return mcp_result(request_id, error={"code": -32601, "message": f"Method not found: {method}"})


class Handler(BaseHTTPRequestHandler):
    server_version = "tools/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, status: int, payload, headers: dict | None = None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        return json.loads(raw.decode("utf-8")) if raw else None

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
        elif self.path == "/item":
            self._send_json(200, RUNTIME.public_item())
        elif self.path.startswith("/mcp"):
            self.send_response(405)
            self.send_header("Allow", "POST, DELETE")
            self.end_headers()
        else:
            self._send_json(404, {"error": "not found"})

    def do_DELETE(self):
        if self.path.startswith("/mcp"):
            self.send_response(200)
            self.end_headers()
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        try:
            payload = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid JSON"})
            return
        if self.path == "/call":
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "expected an object"})
                return
            self._send_json(200, RUNTIME.call(payload.get("tool", ""), payload.get("arguments") or {}))
        elif self.path == "/admin/freeze":
            supplied = self.headers.get("X-Admin-Token", "")
            if not hmac.compare_digest(supplied, ADMIN_TOKEN):
                self._send_json(403, {"error": "forbidden"})
                return
            self._send_json(200, RUNTIME.freeze())
        elif self.path.startswith("/mcp"):
            messages = payload if isinstance(payload, list) else [payload]
            if not all(isinstance(m, dict) for m in messages):
                self._send_json(400, {"error": "invalid JSON-RPC message"})
                return
            replies = [r for r in (handle_mcp_message(m) for m in messages) if r is not None]
            headers = {}
            if any(m.get("method") == "initialize" for m in messages):
                headers["Mcp-Session-Id"] = uuid.uuid4().hex
            if not replies:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                return
            self._send_json(200, replies if isinstance(payload, list) else replies[0], headers)
        else:
            self._send_json(404, {"error": "not found"})


def main() -> None:
    global RUNTIME, ADMIN_TOKEN
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    config = json.loads((HERE / "task.json").read_text())
    RUNTIME = TaskRuntime(config)
    ADMIN_TOKEN = secrets.token_hex(32)
    TOKEN_PATH.write_text(ADMIN_TOKEN)
    os.chmod(TOKEN_PATH, 0o600)
    RUNTIME._write_verdict(final=False)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
