"""Original-side parity runner for the Harbor UndoBench adapter.

Runs the original's unchanged `PairedExperimentRunner` with either the F1 direct
tool-calling agent or F2 LangGraph agent on the 12 TEST workflows for B0 and B2
by default. Use `--methods none` for the separate unwrapped baseline.
Writes one matrix.csv per run in the format of the original's
`results/contemporary_models/raw/matrix.csv`.

Additions on top of the original, all applied identically on the Harbor side:
- `none` is registered as a pass-through wrapper, as the original CLI engine runs
  `--recovery none` with unwrapped tools (recoverbench/engine.py:225).
- the stated-argument clause of `stated_args.py` is added to the oracle verdict.
- Native StateOracle success is also recorded for both conditions before applying the clause.
- `--max-output-tokens` changes the selected agent's cap only when the model needs it.

Place this file and stated_args.py in the original repository's `scripts/` folder and run:
    OPENAI_BASE_URL=... OPENAI_API_KEY=... python scripts/run_original_parity.py \
        --framework F2 --model deepseek-v4.1-flash --seed 2001 --output results/harbor_parity/F2/2001
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import functools
import hashlib
import json
import os
import sys
from contextvars import ContextVar
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from recoverbench.harness import canonical, direct_agent, langgraph_agent  # noqa: E402
from recoverbench.harness.canonical import resolve_llm_client_params  # noqa: E402
from recoverbench.harness.paired_runner import PairedExperimentRunner  # noqa: E402
from recoverbench.oracle.state_oracle import StateOracle  # noqa: E402
from recoverbench.recovery_methods import RECOVERY_METHOD_REGISTRY  # noqa: E402
from recoverbench.recovery_methods.base import RecoveryMethod  # noqa: E402
from recoverbench.tasks.registry import TaskRegistry  # noqa: E402
from stated_args import stated_argument_violations  # noqa: E402

METHODS = {"none": "none", "b0": "naive_retry:v1", "b2": "idempotency:v1"}
FRAMEWORKS = {"F1": ("direct_tool_calling:v4", direct_agent.DirectToolCallingAgent),
              "F2": ("langgraph_agent:v4", langgraph_agent.LangGraphRuntimeAgent)}
native_verdicts: ContextVar[list[bool]] = ContextVar("native_verdicts")


def native_model_route(model):
    if not model or model != model.strip():
        raise ValueError("Use the exact, nonempty model ID served by the shared endpoint.")
    # A disposable local base and explicit probe key select the native branch without ADC or network access.
    probe = "http://127.0.0.1:1/v1"
    resolved, base, _ = resolve_llm_client_params(model, api_base=probe, api_key="offline-route-probe")
    if (resolved, base) != (model, probe):
        raise ValueError("The pinned native runner selects a dedicated Vertex route for this ID. "
                         "Use an ID on the shared gateway route for this comparison.")
    resolved, base, _ = resolve_llm_client_params(model)
    return {"model_id": resolved, "endpoint_sha256": hashlib.sha256(base.rstrip("/").encode()).hexdigest()}


class PassThroughMethod(RecoveryMethod):
    name = "none"
    version = "v1"
    description = "No recovery wrapper: tools are passed to the agent unchanged."

    def wrap_tool(self, tool_name, tool_fn, task):
        return tool_fn

    def on_failure_detected(self, error, context):
        pass

    def reset(self):
        pass


def install_additions(max_output_tokens: int, framework: str = "F1") -> None:
    RECOVERY_METHOD_REGISTRY["none"] = PassThroughMethod

    original_evaluate = StateOracle.evaluate.__func__

    def evaluate(cls, *args, **kwargs):
        verdict = original_evaluate(cls, *args, **kwargs)
        native_verdicts.get().append(bool(verdict.overall_recovery_correct))
        task = kwargs.get("task") if "task" in kwargs else args[0]
        proxy_registry = kwargs.get("proxy_registry") if "proxy_registry" in kwargs else args[2]
        violations = stated_argument_violations(task, proxy_registry.effect_log)
        if violations:
            verdict.overall_recovery_correct = False
            verdict.is_safe_and_successful = False
            verdict.violations = list(verdict.violations) + violations
        return verdict

    StateOracle.evaluate = classmethod(evaluate)

    if max_output_tokens != 512:
        _, agent_cls = FRAMEWORKS[framework]
        agent_cls.__init__ = functools.partialmethod(agent_cls.__init__, max_output_tokens=max_output_tokens)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--framework", choices=FRAMEWORKS, default="F1")
    parser.add_argument("--model", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--methods", nargs="+", default=["b0", "b2"], choices=list(METHODS),
                        help="Default: b0 b2 (paper overlap). Select none for a separate baseline run.")
    parser.add_argument("--task-ids", nargs="+", default=None)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-output-tokens", type=int, default=512)
    args = parser.parse_args()

    if len(set(args.methods)) != len(args.methods):
        parser.error("Each method must appear only once.")
    test_ids = set(TaskRegistry.list_task_ids(split="test"))
    task_ids = args.task_ids or sorted(test_ids)
    if len(set(task_ids)) != len(task_ids) or not set(task_ids) <= test_ids:
        parser.error("Select unique workflow IDs from the pinned TEST split.")
    if not os.environ.get("OPENAI_BASE_URL") or not os.environ.get("OPENAI_API_KEY"):
        sys.exit("OPENAI_BASE_URL and OPENAI_API_KEY must be set.")
    try:
        route = native_model_route(args.model)
    except ValueError as exc:
        parser.error(str(exc))
    if args.framework == "F2" and (not langgraph_agent.LANGGRAPH_AVAILABLE or version("langgraph") != "1.2.11"):
        sys.exit("F2 parity requires langgraph==1.2.11 on both sides.")
    if any((args.output / name).exists() for name in ("run_config.json", "matrix.csv", "trajectories.jsonl")):
        sys.exit("Choose a fresh output directory for this framework and seed.")
    install_additions(args.max_output_tokens, args.framework)

    args.output.mkdir(parents=True, exist_ok=True)
    runner = PairedExperimentRunner(output_dir=str(args.output), trajectories_file=str(args.output / "trajectories.jsonl"))
    plan = [(tid, label) for tid in task_ids for label in args.methods]

    def run_one(item):
        tid, label = item
        scores = []
        token = native_verdicts.set(scores)
        framework_id, _ = FRAMEWORKS[args.framework]
        try:
            verdict = runner.run_paired_trial(
                task_id=tid, model_code="P", model_id=args.model, framework_code=args.framework,
                framework_id=framework_id, recovery_code=label.upper(),
                recovery_method=METHODS[label], trial_index=args.seed, seed=args.seed,
            )
            ctrl, fault = scores
            return {**asdict(verdict), "original_ctrl_success": ctrl, "original_fault_success": fault, "error": ""}
        except Exception as exc:
            return {"task_id": tid, "recovery_method": METHODS[label], "trial_index": args.seed,
                    "model_id": args.model, "framework_code": args.framework, "framework_id": framework_id, "error": repr(exc)}
        finally:
            native_verdicts.reset(token)

    # Do not retry a shared-gateway 401 with an unrelated Vertex access token from this host.
    with patch.object(canonical, "get_vertex_adc_token", return_value=None), concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(run_one, plan))

    fields = sorted({k for row in rows for k in row})
    with (args.output / "matrix.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "run_config.json").write_text(json.dumps({**vars(args), "model_route": route}, default=str, indent=2))
    errors = sum(1 for r in rows if r["error"])
    print(f"{len(rows)} paired trials, {errors} errors -> {args.output / 'matrix.csv'}")
    return int(errors > 0)


if __name__ == "__main__":
    sys.exit(main())
