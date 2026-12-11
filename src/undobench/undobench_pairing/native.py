"""Run TEST control/fault pairs with UndoBench's native runner, writing a record per condition."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch
from recoverbench.harness.paired_runner import PairedExperimentRunner
from recoverbench.recovery_methods import RECOVERY_METHOD_REGISTRY
from recoverbench.schemas.fault import ExecutionBoundary, FaultSpec, Perturbation
from recoverbench.tasks.registry import TaskRegistry
from .provider import build_agent, dump_json


class Unwrapped:
    """Additional transport baseline. No retries, lookups or changes to arguments."""
    name = "none"

    def wrap_tool(self, name, fn, spec):
        return fn


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--framework", choices=["F1", "F2"], required=True)
    p.add_argument("--scope", choices=["main", "none", "all"], default="main")
    p.add_argument("--task-id", action="append")
    p.add_argument("--strategy",choices=["b0","b2","none"],action="append",help="Explicit diagnostic subset")
    p.add_argument("--condition",choices=["control","fault"],action="append",help="Explicit diagnostic subset")
    p.add_argument("--seed", type=int, default=42)
    m = p.add_mutually_exclusive_group(required=True)
    m.add_argument("--fixture", type=Path)
    m.add_argument("--model")
    a = p.parse_args()
    from .revision import loaded_revision
    from .evidence import keys_for_manifest,digest_table
    revision=loaded_revision(); keys_for_manifest(a.manifest,a.scope); digests=digest_table()
    methods = {"main": ["b0", "b2"], "none": ["none"], "all": ["b0", "b2", "none"]}[a.scope]
    if a.strategy and not set(a.strategy)<=set(methods): p.error("Strategy outside scope")
    if a.strategy: methods=a.strategy
    tasks = [row["task_id"] for row in json.loads(a.manifest.read_text())["tasks"]]
    if a.task_id and not set(a.task_id) <= set(tasks):
        p.error("Task ID not in manifest")
    out = a.output / a.framework
    runner = PairedExperimentRunner(str(out), str(out / "pairs.jsonl"))
    for tid in tasks:
        if a.task_id and tid not in a.task_id:
            continue
        spec, sandbox, _ = TaskRegistry.load_task(tid)
        try:
            domain = spec.domain.value
            fault = runner._get_active_fault_spec(spec)
        finally:
            if hasattr(sandbox, "cleanup"):
                sandbox.cleanup()
        for strategy in methods:
            for condition, fs in [
                ("control", FaultSpec(boundary=ExecutionBoundary.NO_FAULT, perturbation=Perturbation.NONE)),
                ("fault", fault),
            ]:
                if a.condition and condition not in a.condition: continue
                key = f"{tid.lower()}-{strategy}-{condition}"
                record_path = out / (key + ".json")
                if record_path.exists():
                    raise FileExistsError(f"Choose a fresh output directory: {record_path}")
                agent, wire = build_agent(a.framework, tid, fixture=a.fixture, model=a.model, seed=a.seed)
                # Capture actual agent status before the native runner classifies the
                # control using its oracle. Successful provider retries stay valid.
                executions = []
                run_agent = agent.run
                def capture(*args):
                    execution = run_agent(*args)
                    executions.append(execution)
                    return execution
                agent.run = capture
                with patch.dict(RECOVERY_METHOD_REGISTRY, {"none": Unwrapped}):
                    result = runner.run_single_condition(tid, strategy, fs, condition == "control", agent)
                if not executions or executions[0].error is not None:
                    dump_json(out / (key + ".error.json"), {"result": result, "wire": wire,
                              "error": executions[0].error if executions else "No execution"})
                    raise RuntimeError(f"Framework or provider error in {key}")
                dump_json(record_path, {"task_id": tid, "strategy": strategy, "condition": condition,
                          "domain": domain, "framework": a.framework, "seed": a.seed,
                          "revision":revision,"task_digest":digests["undobench-autoadapter-"+key]["content_digest"],"scope":a.scope,
                          "mode": "fixture" if a.fixture else "model", "model": agent.model_id,
                          "gateway": getattr(agent,"gateway_identity",None),
                          "agent_loop_outcome": executions[0].agent_outcome, "wire": wire, "result": result})
                print(a.framework, key, int(result["success"]), flush=True)


if __name__ == "__main__":
    main()
