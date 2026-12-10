"""Run the generated solve.py and plan.json against the frozen native engine, without a model."""
import argparse
import contextlib
import io
import json
import runpy
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from compare_reference_trials import CLI_METHOD, check_upstream, digest, grid


class PackagedMain:
    name = "packaged_solve_main"

    def __init__(self, directory):
        self.directory = directory

    def run(self, task, tools, context):
        from recoverbench.agents.adapter import AgentResponse, AgentTurn
        from recoverbench.harness.canonical import format_return_envelope

        turns = []

        def transport(request, timeout):
            if request.full_url != "http://127.0.0.1:8765/call" or request.get_method() != "POST":
                raise ValueError("Unexpected packaged request")
            payload = json.loads(request.data)
            name, arguments = payload["tool"], payload["arguments"]
            fn = tools[name]
            try:
                result = format_return_envelope(result=fn(**arguments))
            except Exception as exc:
                result = format_return_envelope(error=exc)
            idx = len(turns) + 1
            turns.append(AgentTurn(turn_index=idx, role="assistant",
                tool_calls=[{"id": f"call_{idx}", "function": {"name": name, "arguments": arguments}}],
                tool_results=[{"tool_call_id": f"call_{idx}", "envelope": result}]))
            return io.BytesIO(json.dumps(result).encode())

        solve = runpy.run_path(str(self.directory / "solution/solve.py"))["main"]
        with patch("urllib.request.urlopen", transport), contextlib.redirect_stdout(io.StringIO()):
            solve(self.directory / "solution/plan.json")
        return AgentResponse(status="SUCCESS", turns=turns, tool_invocations_count=len(turns))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    check_upstream(args.upstream)
    from recoverbench.engine import BenchmarkEngine, RunConfig

    cells = grid(args.dataset)
    with tempfile.TemporaryDirectory() as tmp, args.output.open("x") as out:
        for name, (task, method, condition) in sorted(cells.items()):
            directory = args.dataset / name
            native_method = CLI_METHOD[method]
            engine = BenchmarkEngine(RunConfig(run_id=name, output_dir=tmp, suite="test",
                recovery=native_method, seeds=[42], allow_frozen_test_execution=True))
            trace = engine.execute_single_condition(task_id=task, condition=condition.upper(), seed=42,
                pair_id=f"{task}-{method}", agent=PackagedMain(directory), recovery_method_name=native_method)
            row = {"task_key": name, "mode": "packaged_main",
                   "plan_sha256": digest(directory / "solution/plan.json"),
                   "solve_sha256": digest(directory / "solution/solve.py"), "trajectory": trace.to_dict()}
            out.write(json.dumps(row) + "\n")
    print(f"Wrote {len(cells)} native packaged trials to {args.output}")


if __name__ == "__main__":
    main()
