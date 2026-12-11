"""Construct the same upstream agent on both sides. Fixture mode has no network transport."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import os
from urllib.parse import urlsplit
from hashlib import sha256
from unittest.mock import patch
from functools import partial
from openai.types.chat import ChatCompletion

FIXTURE_MODEL = "fixed-replies-v1"
FRAMEWORK_IDS = {"F1": "direct_tool_calling:v4", "F2": "langgraph_agent:v4"}


def gateway_settings():
    url=os.environ.get("OPENAI_BASE_URL","").rstrip("/")
    key=os.environ.get("OPENAI_API_KEY","")
    parsed=urlsplit(url)
    if not key or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Set OPENAI_BASE_URL to the approved gateway and OPENAI_API_KEY to its credential")
    if parsed.scheme!="https" and not (parsed.scheme=="http" and parsed.hostname in ("localhost","127.0.0.1","::1")):
        raise ValueError("Gateway must use HTTPS, or HTTP on loopback")
    identity={"origin":f"{parsed.scheme}://{parsed.netloc}", "route_sha256":sha256(url.encode()).hexdigest()}
    return url,key,identity

def safe_json(data,**kwargs):
    raw=json.dumps(data,**kwargs)
    key=os.environ.get("OPENAI_API_KEY","")
    return raw.replace(key,"[REDACTED]") if key else raw

def build_agent(framework, task_id, *, fixture=None, model=None, seed=42):
    from recoverbench.harness.direct_agent import DirectToolCallingAgent
    from recoverbench.harness.langgraph_agent import LangGraphRuntimeAgent

    if (fixture is None) == (model is None):
        raise ValueError("Choose exactly one of fixture or model.")
    cls = {"F1": DirectToolCallingAgent, "F2": LangGraphRuntimeAgent}[framework]
    options = dict(temperature=0.2, top_p=1.0, max_output_tokens=512, max_agent_turns=6,
                   seed=seed, framework_id=FRAMEWORK_IDS[framework])
    wire = []
    if fixture is not None:
        replies = json.loads(Path(fixture).read_text())["tasks"][task_id]
        # The constructor creates an SDK client but never uses its transport.
        agent = cls(model_id=FIXTURE_MODEL, api_base="http://127.0.0.1:1/v1",
                    api_key="unused-offline-fixture", **options)
        agent.client.close()

        def complete(**request):
            wire.append({"request": deepcopy(request)})
            index = len(wire) - 1
            if index >= len(replies):
                raise ValueError("Fixed response tape exhausted")
            payload = {"id": f"fixture-{index}", "object": "chat.completion", "created": 0,
                       "model": FIXTURE_MODEL,
                       "choices": [{"index": 0, "message": replies[index],
                                    "finish_reason": "tool_calls" if replies[index].get("tool_calls") else "stop"}]}
            wire[-1]["response"] = payload
            return ChatCompletion.model_validate(payload)
    else:
        # A common approved gateway must handle the requested model literally.
        # Upstream's provider-name resolver can rewrite the endpoint/model and
        # its auth retry can look up Vertex ADC. Override only these connection
        # decisions, leaving the F1/F2 loop and provider retry policy in place.
        import importlib
        from openai import DefaultHttpxClient
        impl=importlib.import_module(cls.__module__)
        url,key,identity=gateway_settings()
        with patch.object(impl,"resolve_llm_client_params",return_value=(model,url,key)), \
             patch.object(impl,"OpenAI",partial(impl.OpenAI,http_client=DefaultHttpxClient(follow_redirects=False))):
            agent=cls(model_id=model,api_base=url,api_key=key,**options)
        agent.gateway_identity=identity
        run_upstream=agent.run
        def run_without_adc(*args,**kwargs):
            with patch("recoverbench.harness.canonical.get_vertex_adc_token",return_value=None):
                return run_upstream(*args,**kwargs)
        agent.run=run_without_adc
        send = agent.client.chat.completions.create

        def complete(**request):
            entry = {"request": deepcopy(request)}
            wire.append(entry)
            response = send(**request)
            entry["response"] = response.model_dump(mode="json")
            return response
    if fixture is not None:
        agent.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
    else:
        agent.client.chat.completions.create = complete
    return agent, wire


def dump_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(safe_json(data, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)
