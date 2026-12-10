"""Diagnostic bridge for running the pinned upstream ScriptedTaskAgent in Harbor trials."""

import asyncio
import base64
import json
import shlex

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from recoverbench.agents.adapter import AgentContext
from recoverbench.agents.script_agent import ScriptedTaskAgent
from recoverbench.harness.canonical import format_user_prompt, load_canonical_system_prompt
from recoverbench.schemas.public_task import PublicTaskSpec
from recoverbench.tasks.registry import TaskRegistry


class NativeReference(BaseAgent):
    capabilities = AgentCapabilities(mcp_servers=True)

    @staticmethod
    def name():
        return "undobench-native-reference"

    def version(self):
        return "4a25c4f"

    async def setup(self, environment):
        pass

    async def run(self, instruction, environment, context):
        loop = asyncio.get_running_loop()

        async def run_toolcall(args):
            result = await environment.exec(f"toolcall {args}", timeout_sec=300)
            if result.return_code:
                raise RuntimeError(result.stderr or result.stdout)
            return json.loads(result.stdout)

        item = await run_toolcall("--item")
        task = TaskRegistry.get_task_spec(item["task_id"])
        assert task.scripted_plan and task.objective == item["objective"] and list(task.allowed_tools) == item["tools"]
        public = PublicTaskSpec.from_task_spec(task, version="V4")
        native_context = AgentContext(system_prompt=load_canonical_system_prompt("V4"),
                                      user_prompt=format_user_prompt(task, version="V4"), seed=42, max_turns=10)
        transport_errors = []

        def adapt(name):
            def call(**kwargs):
                data = base64.b64encode(json.dumps(kwargs).encode()).decode("ascii")
                try:
                    envelope = asyncio.run_coroutine_threadsafe(
                        run_toolcall(f"--b64 {shlex.quote(name)} {data}"), loop
                    ).result()
                    if envelope["status"] not in {"success", "error"}:
                        raise ValueError(f"Invalid tool envelope for {name}")
                except Exception as exc:
                    transport_errors.append(str(exc))
                    raise
                if envelope["status"] == "error":
                    raise RuntimeError(envelope["message"])
                return envelope["result"]
            return call

        tools = {name: adapt(name) for name in item["tools"]}
        result = await asyncio.to_thread(ScriptedTaskAgent().run, public, tools, native_context)
        if transport_errors:
            raise RuntimeError(f"Tool transport failed: {transport_errors}")
        (self.logs_dir / "native-reference.json").write_text(json.dumps(result.to_dict(), indent=2))
        context.metadata = {"task_id": task.task_id, "agent_status": result.status,
                            "tool_calls": result.tool_invocations_count}
