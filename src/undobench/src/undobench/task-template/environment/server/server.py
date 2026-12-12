#!/usr/bin/env python3
"""Isolated UndoBench tool server sidecar.

Hosts the unmodified pinned recoverbench domain sandbox, ToolProxyRegistry,
and DeterministicFaultInjector inside a dedicated container outside the agent's
filesystem and process namespace.

Public TCP HTTP interface (port 8000):
  - GET  /health -> {"status": "ok"}
  - GET  /tools  -> {"tools": [...]} (PublicTaskSpec V4 OpenAI tool schemas)
  - POST /call   -> {"status": "success"|"error", "result": {...}, "message": "..."}

Private sidecar-only admin interface (Unix domain socket /run/undobench-admin.sock):
  - Accepts "SNAPSHOT\\n" and returns JSON ground-truth state, live invariant
    checks, wire effect log, injection log, and fault metadata for the verifier.
"""

from __future__ import annotations

import copy
import json
import os
import signal
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict

sys.path.insert(0, "/opt/undobench")

from recoverbench.harness.canonical import (
    coerce_tool_arguments,
    format_return_envelope,
    load_canonical_tool_schemas,
)
from recoverbench.oracle.invariants import INVARIANT_REGISTRY
from recoverbench.schemas.fault import ExecutionBoundary, FaultSpec, Perturbation
from recoverbench.schemas.public_task import PublicTaskSpec
from recoverbench.tasks.registry import TaskRegistry


def _resolve_fault_spec(task_spec: Any, condition: str) -> FaultSpec:
    if condition.upper() == "CONTROL":
        return FaultSpec(
            boundary=ExecutionBoundary.NO_FAULT,
            perturbation=Perturbation.NONE,
        )
    active = [
        sc
        for sc in task_spec.supported_fault_scenarios
        if sc.boundary != ExecutionBoundary.NO_FAULT
    ]
    if active and active[0].fault_spec is not None:
        return active[0].fault_spec
    if active:
        fs = active[0]
        return FaultSpec(
            boundary=fs.boundary,
            perturbation=fs.perturbation,
            target_tool=fs.target_tool,
            target_call_index=fs.target_call_index,
            concurrent_state_delta=fs.concurrent_state_delta,
        )
    return FaultSpec.from_alias("F2")


class UndoBenchRuntime:
    """Thread-safe container for one UndoBench task trial."""

    def __init__(self, task_id: str, condition: str) -> None:
        self.task_id = task_id.upper()
        self.condition = condition.upper()
        if self.condition not in ("CONTROL", "FAULT"):
            raise ValueError(f"Unsupported condition: {condition!r}")

        self.lock = threading.Lock()
        self.task_spec, self.sandbox, self.proxy_registry = TaskRegistry.load_task(
            self.task_id
        )
        self.fault_spec = _resolve_fault_spec(self.task_spec, self.condition)
        self.proxy_registry.injector.configure(self.fault_spec)
        self.proxy_registry.reset()

        self.public_task = PublicTaskSpec.from_task_spec(self.task_spec, version="V4")
        self.canonical_schemas = load_canonical_tool_schemas(version="V4")
        self.proxied_tools: Dict[str, Callable[..., Any]] = {
            tname: self.proxy_registry.get_proxied_tool(tname)
            for tname in self.task_spec.allowed_tools
        }

    def get_public_tools(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.public_task.tool_definitions)

    def invoke_tool(self, fn_name: str, raw_args: Any) -> dict[str, Any]:
        if not isinstance(fn_name, str) or not fn_name.strip():
            return format_return_envelope(
                error=ValueError("Tool name must be a non-empty string.")
            )
        if raw_args is None:
            raw_args = {}
        if not isinstance(raw_args, dict):
            return format_return_envelope(
                error=TypeError("Tool arguments must be a JSON object.")
            )

        coerced_args = coerce_tool_arguments(
            fn_name, raw_args, schemas=self.canonical_schemas
        )

        # Match DirectToolCallingAgent / LangGraphRuntimeAgent alias behavior
        if (
            fn_name == "storage_upload"
            and fn_name not in self.proxied_tools
            and "put_object" in self.proxied_tools
        ):
            fn_name = "put_object"

        if fn_name not in self.proxied_tools:
            return format_return_envelope(
                error=KeyError(
                    f"Tool '{fn_name}' is not in the allowed tools for this task."
                )
            )

        tool_fn = self.proxied_tools[fn_name]
        with self.lock:
            try:
                tool_out = tool_fn(**coerced_args)
                return format_return_envelope(result=tool_out)
            except Exception as ex:
                return format_return_envelope(error=ex)

    def build_snapshot(self) -> dict[str, Any]:
        with self.lock:
            final_state = (
                self.sandbox.get_full_state()
                if hasattr(self.sandbox, "get_full_state")
                else {}
            )
            invariant_checks: Dict[str, list[Any]] = {}
            for inv in self.task_spec.invariants:
                checker = INVARIANT_REGISTRY.get(inv.expression)
                if checker is not None:
                    ok, msg = checker(self.sandbox)
                    invariant_checks[inv.expression] = [bool(ok), str(msg)]

            return {
                "task_id": self.task_id,
                "condition": self.condition,
                "fault_spec": {
                    "boundary": self.fault_spec.boundary.value,
                    "perturbation": self.fault_spec.perturbation.value,
                    "target_tool": self.fault_spec.target_tool,
                    "target_call_index": self.fault_spec.target_call_index,
                    "injected_count": self.fault_spec.injected_count,
                },
                "final_state": final_state,
                "invariant_checks": invariant_checks,
                "effect_log": [e.to_dict() for e in self.proxy_registry.effect_log],
                "injection_log": copy.deepcopy(
                    self.proxy_registry.injector.injection_log
                ),
                "call_counters": dict(self.proxy_registry._call_counters),
            }

    def cleanup(self) -> None:
        if hasattr(self.sandbox, "cleanup"):
            try:
                self.sandbox.cleanup()
            except Exception:
                pass


def _make_handler(runtime: UndoBenchRuntime) -> type[BaseHTTPRequestHandler]:
    class ToolHTTPHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, default=str).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"status": "ok"})
            elif path == "/tools":
                self._send_json(200, {"tools": runtime.get_public_tools()})
            else:
                self._send_json(
                    404, {"status": "error", "result": {}, "message": "Not found"}
                )

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            if path != "/call":
                self._send_json(
                    404, {"status": "error", "result": {}, "message": "Not found"}
                )
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length).decode("utf-8")
                payload = json.loads(raw_body) if raw_body.strip() else {}
            except Exception as exc:
                self._send_json(400, format_return_envelope(error=exc))
                return

            if not isinstance(payload, dict):
                self._send_json(
                    400,
                    format_return_envelope(
                        error=ValueError("Request body must be a JSON object.")
                    ),
                )
                return

            envelope = runtime.invoke_tool(
                payload.get("tool", ""), payload.get("arguments", {})
            )
            self._send_json(200, envelope)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ToolHTTPHandler


def _start_admin_socket(runtime: UndoBenchRuntime, sock_path: str) -> threading.Thread:
    if os.path.exists(sock_path):
        os.unlink(sock_path)

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    os.chmod(sock_path, 0o600)
    srv.listen(8)

    def _serve() -> None:
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            with conn:
                try:
                    data = b""
                    while not data.endswith(b"\n"):
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    cmd = data.decode("utf-8", errors="replace").strip()
                    if cmd == "SNAPSHOT":
                        payload = json.dumps(runtime.build_snapshot(), default=str)
                        conn.sendall(payload.encode("utf-8"))
                    else:
                        conn.sendall(
                            json.dumps({"error": f"Unknown command: {cmd}"}).encode(
                                "utf-8"
                            )
                        )
                except Exception as exc:
                    try:
                        conn.sendall(
                            json.dumps({"error": str(exc)}).encode("utf-8")
                        )
                    except Exception:
                        pass

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    return thread


def main() -> None:
    task_id = os.environ["UNDOBENCH_TASK_ID"]
    condition = os.environ["UNDOBENCH_CONDITION"]
    port = int(os.environ.get("UNDOBENCH_PORT", "8000"))
    admin_sock = os.environ.get("UNDOBENCH_ADMIN_SOCK", "/run/undobench-admin.sock")

    runtime = UndoBenchRuntime(task_id=task_id, condition=condition)
    _start_admin_socket(runtime, admin_sock)

    httpd = ThreadingHTTPServer(("0.0.0.0", port), _make_handler(runtime))

    def _shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
        runtime.cleanup()
        if os.path.exists(admin_sock):
            try:
                os.unlink(admin_sock)
            except OSError:
                pass


if __name__ == "__main__":
    main()
