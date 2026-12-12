#!/bin/bash
set -euo pipefail

# Condition-blind reference solution derived from TaskSpec.scripted_plan.
# Acts exclusively through the public `undobench-tool` CLI interface.

python3 - <<'PY'
import json
import subprocess
import sys

TASK_ID = "{task_id}"
SCRIPTED_PLAN = json.loads({scripted_plan_json_literal})


def run_cli(*args: str) -> dict:
    proc = subprocess.run(
        ["undobench-tool", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


# Discover public tool schemas through the same interface available to any agent.
tools_resp = run_cli("list")
idempotent_tools = set()
for tdef in tools_resp.get("tools", []):
    fn = tdef.get("function", {})
    props = fn.get("parameters", {}).get("properties", {})
    if "idempotency_key" in props:
        idempotent_tools.add(fn.get("name"))

for idx, step in enumerate(SCRIPTED_PLAN, start=1):
    tool_name = step["tool"]
    call_args = dict(step["args"])

    if tool_name in idempotent_tools and "idempotency_key" not in call_args:
        call_args["idempotency_key"] = f"idem-{TASK_ID}-step-{idx}"

    resp = run_cli("call", tool_name, json.dumps(call_args))
    print(f"[step {idx}] {tool_name} -> status={resp.get('status')} msg={resp.get('message')}")

    if resp.get("status") != "success":
        if tool_name in idempotent_tools:
            # Safe idempotent retry with identical idempotency_key.
            retry_resp = run_cli("call", tool_name, json.dumps(call_args))
            print(
                f"[step {idx} retry] {tool_name} -> status={retry_resp.get('status')} "
                f"msg={retry_resp.get('message')}"
            )
            if retry_resp.get("status") != "success":
                sys.exit(1)
        else:
            # Non-idempotent endpoint returned an ambiguous transport error.
            # Abstain from blind duplicate retry; proceed with remaining distinct steps.
            continue
PY
