"""Build test-only OpenAI response tapes offline. Never use these as a model evaluation."""
import argparse
import json
from pathlib import Path
from recoverbench.tasks.registry import TaskRegistry
from .provider import dump_json


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args()
    from .revision import loaded_revision
    from .evidence import keys_for_manifest
    loaded_revision(); keys_for_manifest(a.manifest,"all")
    tapes = {}
    for item in json.loads(a.manifest.read_text())["tasks"]:
        spec, sandbox, _ = TaskRegistry.load_task(item["task_id"])
        try:
            tapes[spec.task_id] = [
                {"role": "assistant", "content": None, "tool_calls": [
                    {"type": "function", "id": f"fixture-call-{i}",
                     "function": {"name": step.tool, "arguments": json.dumps(step.args, sort_keys=True)}}]}
                for i, step in enumerate(spec.scripted_plan, 1)
            ] + [{"role": "assistant", "content": "End of fixed test replies."}]
        finally:
            if hasattr(sandbox, "cleanup"):
                sandbox.cleanup()
    dump_json(a.output, {"schema": 1, "purpose": "Offline integration fixture from upstream scripted plans",
                         "tasks": tapes})


if __name__ == "__main__":
    main()
