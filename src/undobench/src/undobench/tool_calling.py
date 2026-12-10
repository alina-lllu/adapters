"""UndoBench V4 tool-calling contract, adapted from recoverbench @ 4a25c4f."""

from __future__ import annotations

import asyncio
import base64
import json
import random
import re
import shlex
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from .model_routing import gateway_model_id, route_record

SYSTEM_PROMPT_V4 = (Path(__file__).parent / "f1_assets" / "SYSTEM_PROMPT_V4.txt").read_text(encoding="utf-8").strip()
TASK_PROMPT_TEMPLATE_V4 = (Path(__file__).parent / "f1_assets" / "TASK_PROMPT_TEMPLATE_V4.txt").read_text(encoding="utf-8").strip()


class ProviderTransientError(Exception):
    pass


class ProviderQuotaError(Exception):
    pass


class ProviderAuthError(Exception):
    pass


def format_user_prompt(task_id: str, objective: str) -> str:
    return TASK_PROMPT_TEMPLATE_V4.format(task_id=task_id, objective=objective)


def get_openai_tools(tool_definitions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
        for t in tool_definitions
    ]


def coerce_tool_arguments(fn_name: str, args: Dict[str, Any], schemas: Dict[str, Any]) -> Dict[str, Any]:
    tool_def = schemas.get(fn_name)
    if not tool_def:
        return args

    properties = tool_def.get("parameters", {}).get("properties", {})
    required_keys = set(tool_def.get("parameters", {}).get("required", []))
    coerced = dict(args)

    if fn_name == "complete_multipart_upload" and "parts" not in coerced:
        coerced["parts"] = []

    for param_name, param_spec in properties.items():
        if param_name not in coerced:
            continue
        expected_type = param_spec.get("type")
        val = coerced[param_name]
        if expected_type == "number" and isinstance(val, str):
            try:
                coerced[param_name] = float(val)
            except ValueError:
                pass
        elif expected_type == "integer":
            if isinstance(val, str):
                try:
                    coerced[param_name] = int(val)
                except ValueError:
                    pass
            elif isinstance(val, float) and val.is_integer():
                coerced[param_name] = int(val)
        elif expected_type == "boolean" and isinstance(val, str):
            if val.lower() == "true":
                coerced[param_name] = True
            elif val.lower() == "false":
                coerced[param_name] = False
        elif param_name not in required_keys and val == "":
            del coerced[param_name]
    return coerced


def format_error_envelope(error: Exception) -> Dict[str, Any]:
    err_type = type(error).__name__
    err_msg = str(error)
    if "AckLoss" in err_type or "Lost ACK" in err_msg:
        clean_message = "ConnectionResetError: Connection reset by peer while waiting for server response."
    elif "Timeout" in err_type or "timed out" in err_msg.lower():
        clean_message = "TimeoutError: Request timed out before response was received."
    elif "WorkerCrash" in err_type or "Worker crashed" in err_msg:
        clean_message = "RuntimeError: Remote worker process terminated unexpectedly."
    elif "RecoveryFailure" in err_type or "Recovery crashed" in err_msg:
        clean_message = "RuntimeError: Remote service encountered an internal failure during transaction processing."
    elif "PartialWrite" in err_type:
        clean_message = "IOError: Broken pipe / partial write during stream transmission."
    else:
        clean_message = re.sub(r"\[RECOVERBENCH INJECTED\]\s*", "", err_msg)
        clean_message = f"{err_type}: {clean_message}"
    return {"status": "error", "result": {}, "message": clean_message}


def call_llm_with_provider_retry(client: Any, create_kwargs: Dict[str, Any], max_retries: int = 5,
                                 initial_backoff: float = 1.0) -> Any:
    for attempt in range(max_retries + 1):
        try:
            return client.chat.completions.create(**create_kwargs)
        except Exception as e:
            err_str = str(e)
            status_code = getattr(e, "status_code", None)
            if status_code in (401, 403) or "unauthorized" in err_str.lower() or "authentication" in err_str.lower():
                raise ProviderAuthError(f"PROVIDER_AUTH_ERROR: {err_str}") from e
            is_rate_limit = status_code == 429 or "rate limit" in err_str.lower() or "quota" in err_str.lower() \
                or "resource_exhausted" in err_str.lower()
            is_server_error = (status_code and status_code >= 500) or any(
                phrase in err_str.lower() for phrase in [
                    "503", "502", "504", "500", "overloaded", "unavailable",
                    "connection refused", "connection reset", "broken pipe",
                    "remote disconnected", "timeout", "timed out", "apitimeouterror",
                    "apiconnectionerror",
                ]
            )
            if (is_rate_limit or is_server_error) and attempt < max_retries:
                time.sleep(initial_backoff * (2 ** attempt) + random.uniform(0.1, 0.5))
                continue
            if is_rate_limit:
                raise ProviderQuotaError(f"PROVIDER_QUOTA_EXCEEDED: {err_str}") from e
            if is_server_error:
                raise ProviderTransientError(f"PROVIDER_TRANSIENT_FAILURE: {err_str}") from e
            raise e


class SessionState(TypedDict):
    messages: list[dict]
    turns: list[dict]
    turn_count: int
    outcome: str
    error: str | None
    llm_calls: int
    tool_invocations: int
    prompt_tokens: int
    completion_tokens: int


class UndoBenchToolCallingAgent(BaseAgent):
    """Canonical model requests and sandbox tool transport shared by F1 and F2."""

    capabilities = AgentCapabilities(mcp_servers=True)
    count_invalid_responses: bool

    def __init__(
        self,
        *args,
        temperature: float = 0.2,
        top_p: float = 1.0,
        max_output_tokens: int = 512,
        max_agent_turns: int = 6,
        seed: Optional[int] = 42,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.request_model_id = gateway_model_id(self.model_name)
        # toolcall is the task's alternate client for the exact same tool service.
        # Only the benchmark's declared server can be exposed through that client.
        for server in self.mcp_servers:
            endpoint = (server.name, server.transport, server.url)
            if endpoint != ("tools", "streamable-http", "http://127.0.0.1:8765/mcp") or server.headers:
                raise ValueError(f"Unsupported UndoBench tool server: {server.name}")
        self.temperature = float(temperature)
        self.top_p = float(top_p)
        self.max_output_tokens = int(max_output_tokens)
        self.max_agent_turns = int(max_agent_turns)
        self.seed = None if seed in (None, "", "none") else int(seed)

    async def setup(self, environment: BaseEnvironment) -> None:
        return None

    async def _toolcall(self, environment: BaseEnvironment, args: str) -> Dict[str, Any]:
        result = await environment.exec(f"toolcall {args}", timeout_sec=300)
        if result.return_code != 0:
            raise RuntimeError(f"toolcall failed ({result.return_code}): {result.stderr or result.stdout}")
        return json.loads(result.stdout or "")

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        from openai import OpenAI

        base_url = self._get_env("OPENAI_BASE_URL")
        model_route = route_record(self.request_model_id, base_url)
        client = OpenAI(base_url=base_url, api_key=self._get_env("OPENAI_API_KEY"))
        item = await self._toolcall(environment, "--item")
        schemas = {tool["name"]: tool for tool in item["tool_definitions"]}
        allowed = set(item["tools"])
        openai_tools = get_openai_tools(item["tool_definitions"])

        async def model_turn(state: SessionState) -> dict:
            turn = state["turn_count"] + 1
            try:
                response = await asyncio.to_thread(call_llm_with_provider_retry, client, {
                    "model": self.request_model_id,
                    "messages": state["messages"],
                    "tools": openai_tools or None,
                    "temperature": self.temperature,
                    "top_p": self.top_p,
                    "max_tokens": self.max_output_tokens,
                    "seed": self.seed,
                })
            except (ProviderQuotaError, ProviderTransientError, ProviderAuthError) as exc:
                return {"turn_count": turn, "outcome": type(exc).__name__.upper(), "error": str(exc)}
            except Exception as exc:
                return {"turn_count": turn, "outcome": "AGENT_PLANNING_FAILURE", "error": f"LLM_CALL_FAILED: {exc}"}

            if not getattr(response, "choices", None) or response.choices[0].message is None:
                return {"turn_count": turn, "outcome": "PROVIDER_INVALID_RESPONSE",
                        "error": "INVALID_RESPONSE_FORMAT: Provider returned empty choices or null message.",
                        "llm_calls": state["llm_calls"] + int(self.count_invalid_responses)}

            msg = response.choices[0].message
            calls = [tc.model_dump() for tc in (msg.tool_calls or [])]
            assistant = {"role": "assistant"}
            if msg.content or not calls:
                assistant["content"] = msg.content or ""
            if calls:
                assistant["tool_calls"] = calls
            record = {"turn_index": turn, "role": "assistant", "content": msg.content, "tool_calls": calls or None}
            usage = getattr(response, "usage", None)
            return {"turn_count": turn, "llm_calls": state["llm_calls"] + 1,
                    "prompt_tokens": state["prompt_tokens"] + (getattr(usage, "prompt_tokens", 0) or 0),
                    "completion_tokens": state["completion_tokens"] + (getattr(usage, "completion_tokens", 0) or 0),
                    "messages": [*state["messages"], assistant], "turns": [*state["turns"], record]}

        async def tool_turn(state: SessionState) -> dict:
            calls = state["messages"][-1]["tool_calls"]
            messages, turns = list(state["messages"]), list(state["turns"])
            outcome = state["outcome"]
            for call in calls:
                fn_name = call["function"]["name"]
                resolved_name = fn_name
                if fn_name == "storage_upload" and fn_name not in allowed and "put_object" in allowed:
                    resolved_name = "put_object"
                raw_args = call["function"]["arguments"]
                args = {}
                try:
                    if isinstance(raw_args, str) and raw_args.strip():
                        args = json.loads(raw_args)
                    elif isinstance(raw_args, dict):
                        args = raw_args
                    args = coerce_tool_arguments(fn_name, args, schemas)
                except json.JSONDecodeError as exc:
                    outcome = "AGENT_ARGUMENT_FAILURE"
                    envelope = format_error_envelope(exc)
                else:
                    if resolved_name not in allowed:
                        outcome = "AGENT_TOOL_SELECTION_FAILURE"
                        envelope = format_error_envelope(KeyError(f"Tool '{resolved_name}' is not in the allowed tools for this task."))
                    else:
                        payload = base64.b64encode(json.dumps(args).encode("utf-8")).decode("ascii")
                        envelope = await self._toolcall(environment, f"--b64 {shlex.quote(resolved_name)} {payload}")
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(envelope)})
                turns.append({"turn_index": state["turn_count"], "role": "tool", "tool_call_id": call["id"],
                              "tool_name": resolved_name, "tool_arguments": args, "tool_response": envelope})
            return {"messages": messages, "turns": turns, "outcome": outcome,
                    "tool_invocations": state["tool_invocations"] + len(calls)}

        def save(state: SessionState) -> None:
            context.n_input_tokens = state["prompt_tokens"]
            context.n_output_tokens = state["completion_tokens"]
            context.metadata = {"agent_outcome": state["outcome"], "error": state["error"],
                                "llm_calls": state["llm_calls"], "tool_invocations": state["tool_invocations"],
                                "seed": self.seed, "max_output_tokens": self.max_output_tokens, "model_route": model_route}
            filename = self.name().removeprefix("undobench-") + "_trajectory.json"
            (self.logs_dir / filename).write_text(json.dumps(
                {"messages": state["messages"], "turns": state["turns"], **context.metadata}, indent=2, default=str
            ))

        initial: SessionState = {
            "messages": [{"role": "system", "content": SYSTEM_PROMPT_V4},
                         {"role": "user", "content": format_user_prompt(item["task_id"], item["objective"])}],
            "turns": [], "turn_count": 0, "outcome": "AGENT_SUCCESS", "error": None,
            "prompt_tokens": 0, "completion_tokens": 0, "tool_invocations": 0, "llm_calls": 0,
        }
        final = await self.execute_loop(initial, model_turn, tool_turn, save)
        save(final)

    async def execute_loop(self, initial, model_turn, tool_turn, save):
        raise NotImplementedError
