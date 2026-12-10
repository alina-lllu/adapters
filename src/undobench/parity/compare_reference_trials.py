"""Compare native and Harbor oracle trials for one named reference policy. Emit one JSON row per condition."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from functools import lru_cache

PIN = "4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
MANIFEST = "abd16660e8d9ea709ca29d6f2084c0e39c1b56d622a81fd9b23f974e3462da39"
METHOD = {"none": "none", "b0": "naive_retry:v1", "b2": "idempotency:v1"}
CLI_METHOD = {"none": "none", "b0": "naive", "b2": "idempotency"}
AGENTS = {"scripted": ("scripted_task_agent", "undobench-native-reference"),
          "packaged": ("packaged_solve_main", "oracle")}
DIMENSIONS = ("goal_satisfied", "final_state_correct", "invariant_satisfied", "required_effects_satisfied",
              "effect_multiplicity_correct", "forbidden_effects_absent", "ordering_correct",
              "duplicate_effects_count", "missing_effects_count")


def require(test, message):
    if not test:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_upstream(path):
    root = path.resolve()
    sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    require(sha == PIN, f"Expected upstream commit {PIN}")
    subprocess.run(["git", "-C", str(root), "diff", "--exit-code", "HEAD", "--", "recoverbench"], check=True)
    sys.path.insert(0, str(root))


def grid(dataset):
    manifest = dataset / "rb-pay-004-b0-fault/environment/server/recoverbench/data/task_manifest.json"
    require(digest(manifest) == MANIFEST, "Wrong TEST manifest")
    cells = {f"{task['task_id'].lower()}-{m}-{c}": (task["task_id"], m, c)
             for task in read(manifest)["tasks"] if task["split"] == "test"
             for m in METHOD for c in ("control", "fault")}
    require(len(cells) == 72 and {p.parent.name for p in dataset.glob("*/task.toml")} == cells.keys(),
            "Generated tasks differ from the pinned TEST grid")
    return cells


def identity(record):
    return record["task_id"], record["recovery"] or "none", record["condition"]


@lru_cache
def task_spec(name):
    from recoverbench.tasks.registry import TaskRegistry
    spec, sandbox, _ = TaskRegistry.load_task(name)
    if hasattr(sandbox, "cleanup"):
        sandbox.cleanup()
    return spec


def stable_state(state, task_id):
    """Ignore only generated IDs and timestamps in messaging records; preserve payloads, counts and order."""
    if task_id not in ("RB-MSG-004", "RB-MSG-005"):
        return state
    result = dict(state)
    for name, id_field in (("pages", "page_id"), ("webhook_deliveries", "delivery_id")):
        result[name] = [{k: v for k, v in event.items() if k not in (id_field, "timestamp")}
                        for event in state[name]]
    return result


def evidence(task, condition, actions, events, injected, state, oracle, raw, strict, violations, reasons):
    from recoverbench.harness.paired_runner import PairedExperimentRunner

    wire = [{k: e[k] for k in ("call_index", "tool_name", "target", "op_type", "arguments",
                                "committed_externally", "acknowledged_to_agent", "error")} for e in events]
    faults = [{k: i[k] for k in ("boundary", "perturbation", "tool_name", "trigger_index")} for i in injected]
    lost = [e for e in wire if e["error"] == "FaultInjected:POST_MUTATION_PRE_ACK"]
    spec = PairedExperimentRunner._get_active_fault_spec(None, task_spec(task))
    require(len(lost) == len(faults) and (not faults or condition == "fault"), f"Invalid injection count for {task}")
    for log, event in zip(faults, lost):
        require(log["boundary"] == spec.boundary.value and log["perturbation"] == spec.perturbation.value
                and log["tool_name"] == event["tool_name"] and (spec.target_tool is None or spec.target_tool == log["tool_name"])
                and event["call_index"] == spec.target_call_index and event["committed_externally"] is True
                and event["acknowledged_to_agent"] is False, f"Injection does not match the frozen fault for {task}")
    return dict(actions=actions, injection=faults, effects=wire, state=stable_state(state, task),
                verdict={k: oracle[k] for k in DIMENSIONS}, original_success=raw, success=strict,
                failure_classification=oracle["failure_classification"],
                stated_argument_violations=violations,
                task_violations=[v for v in reasons if not v.startswith("Agent execution terminated with error:")])


def native(args, cells):
    from recoverbench.engine import BENCHMARK_VERSION, SDK_VERSION
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/undobench/task-template/environment/server"))
    from stated_args import stated_argument_violations

    methods = {v: k for k, v in CLI_METHOD.items()}
    data = {}
    for file in args.native:
        with file.open() as lines:
            for index, line in enumerate(lines, 1):
                row = json.loads(line)
                t = row["trajectory"] if args.reference == "packaged" else row
                key = f"{t['task_id'].lower()}-{methods[t['recovery_method']]}-{t['condition'].lower()}"
                require(key in cells and key not in data, f"Unexpected or duplicate native identity {key}")
                require(t["benchmark_version"] == BENCHMARK_VERSION and t["agent_version"] == SDK_VERSION
                        and t["model_name"] is None and t["model_digest"] is None
                        and t["agent_name"] == AGENTS[args.reference][0] and t["seed"] == 42 and t["split"] == "test"
                        and t["token_usage"]["total_tokens"] == 0, f"Wrong native reference or settings for {key}")
                if args.reference == "packaged":
                    directory = args.dataset / key / "solution"
                    require(row["mode"] == "packaged_main" and row["task_key"] == key and
                            row["solve_sha256"] == digest(directory / "solve.py") and
                            row["plan_sha256"] == digest(directory / "plan.json"), f"Wrong packaged script/plan for {key}")
                h = t["benchmark_hidden_trace"]
                o = h["oracle_verdict"]
                raw = o["overall_success"]
                require(type(raw) is bool and (t["final_status"] == "SUCCESS") == raw, f"Invalid native verdict for {key}")
                events = h["effect_log"]
                violations = stated_argument_violations(task_spec(t["task_id"]),
                                                         [SimpleNamespace(**e) for e in events])
                actions = [c["function"] for c in t["tool_calls"]]
                if args.reference == "scripted":
                    plan = [{"name": step.tool, "arguments": step.args}
                            for step in task_spec(t["task_id"]).scripted_plan]
                    results = t["tool_results"]
                    errors = [i for i, result in enumerate(results) if "error" in result]
                    require(actions == plan[:len(actions)] and len(results) == len(actions) and
                            ((not errors and actions == plan) or errors == [len(actions) - 1]),
                            f"Native calls differ from the upstream script or its stop-on-error policy for {key}")
                data[key] = (evidence(t["task_id"], t["condition"].lower(), actions, events, h["injection_log"],
                                      h["final_state"], o, raw, raw and not violations, violations,
                                      h["oracle_violations"]), f"{file}:{index}")
    require(data.keys() == cells.keys(), "Incomplete native grid")
    return data


def harbor(args, cells):
    from importlib.metadata import version
    from harbor.models.task.task import Task

    require(version("harbor") == "0.28.0", "Use the adapter's pinned Harbor 0.28.0 environment")
    # Harbor 0.28.0's built-in OracleAgent.version() is 1.0.0.
    agent_version = PIN[:7] if args.reference == "scripted" else "1.0.0"
    summary = read(args.harbor / "result.json")
    require(summary["finished_at"] and summary["n_total_trials"] == 72 and
            summary["stats"]["n_completed_trials"] == 72 and summary["stats"]["n_errored_trials"] == 0,
            "Incomplete Harbor job")
    data = {}
    for p in args.harbor.glob("*/result.json"):
        r = read(p)
        key = Path(r["task_id"]["path"]).name
        require(key in cells and key not in data, f"Unexpected or duplicate Harbor identity {key}")
        require(r["trial_name"] == p.parent.name and p.parent.name.startswith(key + "__"),
                f"Wrong trial directory for {key}")
        task, method, condition = cells[key]
        require(r["task_checksum"] == Task(args.dataset / key).checksum, f"Harbor task files changed for {key}")
        frozen = p.parent / "verifier"
        v = read(frozen / "verdict.json")
        config = read(args.dataset / key / "environment/server/task.json")
        require(identity(v) == identity(config) == (task, METHOD[method], condition), f"Wrong frozen identity for {key}")
        o = v["verdict"]
        o = {**o, "failure_classification": o["primary_failure_classification"]}
        boundary = ("NO_FAULT", "NONE") if condition == "control" else ("POST_MUTATION_PRE_ACK", "ACK_LOSS")
        require((o["task_id"], o["method"]) == (task, METHOD[method].split(":")[0])
                and (o["boundary"], o["perturbation"]) == boundary, f"Wrong state oracle identity for {key}")
        require(r["agent_info"]["name"] == AGENTS[args.reference][1] and r["agent_info"]["version"] == agent_version
                and r["agent_info"]["model_info"] is None and r["config"]["environment"]["type"] == "docker"
                and v["final"] is True and r["reward_valid"] is True and r["exception_info"] is None,
                f"Wrong Harbor reference, environment, or invalid trial for {key}")
        rewards, raw, strict = r["verifier_result"]["rewards"], v["original_success"], v["success"]
        violations = v["stated_argument_violations"]
        require(type(raw) is bool and type(strict) is bool and raw == o["overall_recovery_correct"]
                and strict == (raw and not violations) and rewards == read(frozen / "reward.json")
                and int((frozen / "reward.txt").read_text()) == rewards["reward"] == int(strict), f"Invalid reward for {key}")
        if args.reference == "scripted":
            agent = read(p.parent / "agent/native-reference.json")
            actions = [call["function"] for turn in agent["turns"] for call in turn["tool_calls"]]
        else:
            plan = read(args.dataset / key / "solution/plan.json")
            actions = [{"name": step["tool"], "arguments": step["args"]} for step in plan]
            printed = []
            for line in (p.parent / "agent/oracle.txt").read_text().splitlines():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and "tool" in msg and "result" in msg:
                    printed.append(msg["tool"])
            require(printed == [action["name"] for action in actions], f"Wrong packaged call sequence for {key}")
        require(len(actions) == v["tool_calls"], f"Missing Harbor calls for {key}")
        data[key] = (evidence(task, condition, actions, o["observed_effects"], v["injection_log"],
                              o["final_state"], o, raw, strict, violations, o["violations"]),
                     str(frozen / "verdict.json"))
    require(data.keys() == cells.keys(), "Incomplete or duplicated Harbor grid")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", choices=AGENTS, required=True)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--harbor", type=Path, required=True)
    parser.add_argument("--native", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    check_upstream(args.upstream)
    cells = grid(args.dataset)
    a, b = native(args, cells), harbor(args, cells)
    errors = 0
    for key in sorted(cells):
        left, left_path = a[key]
        right, right_path = b[key]
        different = [k for k in left if left[k] != right[k]]
        errors += bool(different)
        print(json.dumps({"task": key, "reference": args.reference, "differences": different,
                          "native_source": left_path, "harbor_source": right_path,
                          "native": left, "harbor": right}))
    print(f"{72-errors}/72 matched {args.reference} trials; {errors} differences", file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Invalid parity inputs: {exc}")
