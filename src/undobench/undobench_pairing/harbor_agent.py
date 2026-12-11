"""Custom Harbor 0.28 agent for UndoBench's F1 and F2 official harnesses."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
from harbor.agents.base import BaseAgent


CONTROLLER_SHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


class UndoBenchAgent(BaseAgent):
    def __init__(self, *args, framework="F1", worker_python=None, upstream=None,
                 fixture=None, seed=42, scope=None, **kwargs):
        super().__init__(*args, **kwargs)
        if framework not in ("F1", "F2"):
            raise ValueError("Unknown framework")
        if (fixture is None) == (self.model_name is None):
            raise ValueError("Provide either a fixed reply tape or a model_name")
        self.settings = {"scope":scope,"framework": framework, "fixture": str(Path(fixture).resolve()) if fixture else None,
                         "model": self.model_name, "seed": seed}
        self.worker_python = str(worker_python or sys.executable)
        self.upstream = str(Path(upstream).resolve()) if upstream else None

    @staticmethod
    def name():
        return "undobench-v4"

    def version(self):
        return "1.0"

    async def setup(self, environment):
        pass

    async def run(self, instruction, environment, context):
        async def tool_command(*args):
            cmd = shlex.join(["/usr/local/bin/ub-tool", *args])
            r = await environment.exec(cmd, user="agent")
            if r.return_code:
                raise RuntimeError(f"ub-tool transport failed ({r.return_code}): {r.stderr}")
            return json.loads(r.stdout)
        # Host-side environment attestation, never included in the solver's V4
        # messages or tool catalog. Read only public runtime versions.
        probe=shlex.join(["/usr/local/bin/python","-I","-B","-c",
            "import platform,sqlite3,json;print(json.dumps(dict(system=platform.system(),architecture=platform.machine(),python=platform.python_version(),sqlite=sqlite3.sqlite_version)))"])
        runtime=await environment.exec(probe,user="agent")
        if runtime.return_code: raise RuntimeError("Could not attest the task Python/SQLite runtime")
        sandbox_platform=json.loads(runtime.stdout)
        public = await tool_command("describe")
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        conf = {**self.settings, "public": public}
        env = dict(os.environ)
        # The two Python environments are independent. A pinned source checkout
        # or an installed undobench package supplies the worker's upstream code.
        paths = [str(Path(__file__).resolve().parent.parent)]
        if self.upstream:
            paths.append(self.upstream)
        env["PYTHONPATH"] = os.pathsep.join(paths)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with (self.logs_dir / "worker.stderr").open("wb") as err, (self.logs_dir / "public_calls.jsonl").open("w") as calls:
            proc = await asyncio.create_subprocess_exec(
                self.worker_python, "-m", "undobench_pairing.worker",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=err, env=env,
                limit=64 * 1024 * 1024)
            async def reply(payload):
                proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
                await proc.stdin.drain()
            try:
                await reply(conf)
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        raise RuntimeError("UndoBench worker exited before completion. See worker.stderr")
                    message = json.loads(line)
                    if message["kind"] == "call":
                        envelope = await tool_command("call", message["name"], json.dumps(message["args"]),
                                                      "--request-id", message["request_id"])
                        if set(envelope) != {"status", "result", "message"} or envelope["status"] not in ("error", "success"):
                            raise ValueError("Invalid public tool envelope")
                        calls.write(json.dumps({**message, "envelope": envelope}) + "\n")
                        calls.flush()
                        await reply({"envelope": envelope})
                    elif message["kind"] == "done":
                        record = {**self.settings, "controller_sha256":CONTROLLER_SHA256, "sandbox_platform":sandbox_platform, "task_id": public["task_id"], "mode":
                                  "fixture" if self.settings["fixture"] else "model", **message}
                        (self.logs_dir / "undobench_trace.json").write_text(json.dumps(record, indent=2) + "\n")
                        result = message["execution"]
                        context.metadata = {"framework": self.settings["framework"], "mode": record["mode"],
                                            "agent_outcome": result["agent_outcome"], "seed": self.settings["seed"]}
                        if record["mode"] == "model":
                            context.n_input_tokens = result["total_prompt_tokens"]
                            context.n_output_tokens = result["total_completion_tokens"]
                        if result["error"]:
                            raise RuntimeError("UndoBench framework/provider error. See undobench_trace.json")
                        break
                    else:
                        raise ValueError("Unknown worker message")
                proc.stdin.close()
                if await proc.wait():
                    raise RuntimeError("UndoBench worker exited unsuccessfully")
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
