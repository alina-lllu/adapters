"""Per-Harbor-trial adapter for the unmodified upstream decision loop.

The parent supplies only public task information and authenticated broker responses.
Protocol goes over stdout/stdin so the model and its SDK stay outside the container.
"""
from dataclasses import asdict
from types import SimpleNamespace
import json
import sys
from .provider import build_agent, safe_json


def send(msg):
    print(safe_json(msg), flush=True)


def receive():
    line = sys.stdin.readline()
    if not line:
        raise EOFError("Harbor transport closed")
    return json.loads(line)


class BrokerEnvelope(dict):
    """Tag a public response already normalized by the task's own V4 broker."""


def main():
    conf = receive()
    from .revision import loaded_revision
    revision=loaded_revision()
    from .attestation import worker_build
    build=worker_build()
    public = conf["public"]
    task = SimpleNamespace(task_id=public["task_id"], objective=public["objective"],
                           allowed_tools=public["allowed_tools"])
    import recoverbench.harness.direct_agent as f1
    import recoverbench.harness.langgraph_agent as f2
    impl = {"F1": f1, "F2": f2}[conf["framework"]]
    if (impl.load_canonical_system_prompt() != public["system_prompt"]
            or impl.format_user_prompt(task) != public["user_prompt"]
            or impl.get_openai_tools(task.allowed_tools) != public["tools"]):
        raise ValueError("Public V4 protocol differs from the pinned framework")
    # The broker already performed normalization and fault masking. Preserve exactly
    # that object. Harness-local parsing and selection errors still use the upstream formatter.
    upstream_format = impl.format_return_envelope
    def transport_format(result=None, error=None):
        if isinstance(result, BrokerEnvelope) and error is None:
            return dict(result)
        return upstream_format(result=result, error=error)
    impl.format_return_envelope = transport_format

    counter = 0
    def callback(name):
        def invoke(**args):
            nonlocal counter
            counter += 1
            send({"kind": "call", "name": name, "args": args, "request_id": f"agent-call-{counter}"})
            envelope = receive()["envelope"]
            return BrokerEnvelope(envelope)
        return invoke
    agent, wire = build_agent(conf["framework"], task.task_id, model=conf.get("model"),
                              fixture=conf.get("fixture"), seed=conf["seed"])
    result = agent.run(task, {name: callback(name) for name in task.allowed_tools})
    send({"kind": "done", "revision":revision, "model_worker":build, "execution": asdict(result), "gateway": getattr(agent,"gateway_identity",None), "wire": wire})


if __name__ == "__main__":
    main()
