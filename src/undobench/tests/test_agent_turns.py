"""Regression tests for the differences between the two original V4 loops."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from harbor.models.agent.context import AgentContext

from undobench.f1_agent import UndoBenchF1Agent
from undobench.f2_agent import UndoBenchF2Agent


class Environment:
    def __init__(self):
        self.calls = 0

    async def exec(self, command, timeout_sec):
        if command == "toolcall --item":
            result = {"task_id": "example", "objective": "Call the tool.", "tools": ["check"],
                      "tool_definitions": [{"name": "check", "description": "Check", "parameters": {"type": "object"}}]}
        else:
            self.calls += 1
            result = {"status": "success", "result": {}, "message": ""}
        return SimpleNamespace(return_code=0, stdout=json.dumps(result))


def reply(with_call):
    calls = []
    if with_call:
        call = MagicMock()
        call.model_dump.return_value = {"id": "id", "type": "function", "function": {"name": "check", "arguments": "{}"}}
        calls.append(call)
    message = SimpleNamespace(content=None if calls else "done", tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


class AgentTurnsTest(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, agent_type, replies, model="offline"):
        env = Environment()
        ctx = AgentContext()
        with TemporaryDirectory() as logs, patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.side_effect = replies
            agent = agent_type(logs_dir=Path(logs), model_name=model, seed=2003,
                               extra_env={"OPENAI_API_KEY": "fixture", "OPENAI_BASE_URL": "http://fixture.invalid/v1"})
            await agent.run("", env, ctx)
            client.assert_called_once_with(api_key="fixture", base_url="http://fixture.invalid/v1")
            for call in client.return_value.chat.completions.create.call_args_list:
                self.assertEqual(call.kwargs["model"], model)
            self.assertEqual(ctx.metadata["model_route"]["model_id"], model)
            self.assertEqual(ctx.metadata["tool_invocations"], env.calls)
            return ctx.metadata

    async def test_shared_gateway_sends_literal_model_id(self):
        for cls in (UndoBenchF1Agent, UndoBenchF2Agent):
            for model in ("deepseek-v4.1-flash", "openai/gpt-5-mini", "gpt-5-mini", "org/served-model"):
                with self.subTest(agent=cls.name(), model=model):
                    await self.exercise(cls, [reply(False)], model)

    async def test_last_turn_tool_call(self):
        for cls, expected_calls in ((UndoBenchF1Agent, 6), (UndoBenchF2Agent, 5)):
            with self.subTest(agent=cls.name()):
                result = await self.exercise(cls, [reply(True) for _ in range(6)])
                self.assertEqual(result["agent_outcome"], "AGENT_MAX_TURNS")
                self.assertEqual(result["llm_calls"], 6)
                self.assertEqual(result["tool_invocations"], expected_calls)

    async def test_last_turn_plain_text(self):
        for cls in (UndoBenchF1Agent, UndoBenchF2Agent):
            with self.subTest(agent=cls.name()):
                result = await self.exercise(cls, [reply(True) for _ in range(5)] + [reply(False)])
                self.assertEqual(result["agent_outcome"], "AGENT_SUCCESS")
                self.assertEqual(result["tool_invocations"], 5)

    async def test_invalid_response(self):
        for cls, expected_calls in ((UndoBenchF1Agent, 1), (UndoBenchF2Agent, 0)):
            with self.subTest(agent=cls.name()):
                result = await self.exercise(cls, [SimpleNamespace(choices=[], usage=None)])
                self.assertEqual(result["agent_outcome"], "PROVIDER_INVALID_RESPONSE")
                self.assertEqual(result["llm_calls"], expected_calls)
                self.assertEqual(result["tool_invocations"], 0)
