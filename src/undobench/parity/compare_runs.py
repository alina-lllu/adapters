"""Compare paired original and Harbor runs for one framework across seeds."""

import argparse
import json
import math
from pathlib import Path
from statistics import mean, stdev

from provider_errors import check_harbor_provider_errors, check_native_provider_errors
from sqlite_sensitivity import paired_summary, sensitivity_seed
from undobench.metrics import METRICS, METHOD_LABELS, harbor_rows, original_rows
from undobench.model_routing import gateway_model_id

# TEST split from recoverbench/data/task_manifest.json at the pinned v1.0.1 commit.
# Comparisons may be run from archived results without an upstream checkout.
TEST_WORKFLOWS = frozenset({
    "RB-CLOUD-004", "RB-CRM-004", "RB-DB-004", "RB-DB-005", "RB-GIT-004",
    "RB-MSG-004", "RB-MSG-005", "RB-PAY-004", "RB-PAY-005", "RB-STOR-004",
    "RB-STOR-005", "RB-TICK-004",
})
PAPER_METHODS = ("b0", "b2")


def read_json(path):
    return json.loads(path.read_text())


def verify_model_route(original, trial, result_path):
    route = original.get("model_route") or {}
    endpoint = route.get("endpoint_sha256")
    observed = ((trial.get("agent_result") or {}).get("metadata") or {}).get("model_route")
    if (route.get("model_id") != gateway_model_id(original["model"]) or not isinstance(endpoint, str)
            or len(endpoint) != 64 or any(c not in "0123456789abcdef" for c in endpoint) or observed != route):
        raise ValueError(f"Missing or mismatched evidence for the requested model ID and endpoint at {result_path}")


def index_rows(rows, excluded, expected_count):
    by_pair = {(row["task_id"], row["recovery_method"]): row for row in rows}
    if excluded or len(by_pair) != len(rows) or len(rows) != expected_count:
        raise ValueError(f"Expected {expected_count} unique pairs, found {len(by_pair)}. Exclusions: {excluded}")
    return by_pair


def estimate_runs(runs, methods):
    estimates = {}
    for group in ["overall", *sorted(methods)]:
        estimates[group] = {}
        for side in ("original", "harbor"):
            summaries = [r[side] if group == "overall" else r[side]["by_method"][group] for r in runs]
            estimates[group][side] = {}
            for metric in METRICS:
                values = [row[metric] for row in summaries]
                estimates[group][side][metric] = {
                    "mean": mean(values), "sample_sem": stdev(values) / math.sqrt(len(values)) if len(values) > 1 else None
                }
    return estimates


def compare(run_dirs, expected_count=None, native=False, methods=PAPER_METHODS, sqlite_sensitivity=False):
    selected = set(methods)
    if not selected or len(methods) != len(selected) or not selected <= {"b0", "b2", "none"}:
        raise ValueError("Select unique recovery methods from b0, b2 and none.")
    count = len(TEST_WORKFLOWS) * len(selected) if expected_count is None else expected_count
    scope = "custom"
    if count == len(TEST_WORKFLOWS) * len(selected):
        if selected == set(PAPER_METHODS):
            scope = "paper_overlap"
        elif selected == {"none"}:
            scope = "unwrapped_baseline"
    if sqlite_sensitivity and (selected != set(PAPER_METHODS) or count != len(TEST_WORKFLOWS) * len(PAPER_METHODS)):
        raise ValueError("--sqlite-sensitivity requires the full 24 B0/B2 TEST pairs.")
    seeds = []
    framework = model = token_cap = None
    shared_route = None
    expected_keys = None
    results = []
    sensitivity_runs = []
    for original_dir, harbor_dir in run_dirs:
        original = read_json(original_dir / "run_config.json")
        if shared_route is not None and shared_route != original.get("model_route"):
            raise ValueError("Use the same model ID and endpoint across all matched seeds.")
        shared_route = original.get("model_route")
        [agent] = read_json(harbor_dir / "config.json")["agents"]
        code = original["framework"]
        seed = original["seed"]
        workflows = original.get("task_ids") or TEST_WORKFLOWS
        configured_methods = original["methods"]
        if (set(configured_methods) != selected or len(configured_methods) != len(selected)
                or not set(workflows) <= TEST_WORKFLOWS or len(set(workflows)) != len(workflows)):
            raise ValueError(f"Workflow or method selection differs from the requested TEST scope at {original_dir}")
        keys = {(tid, method) for tid in workflows for method in selected}
        if len(keys) != count:
            raise ValueError(f"Expected {count} pairs, run configuration selects {len(keys)} at {original_dir}")
        expected_agent = f"undobench.{code.lower()}_agent:UndoBench{code}Agent"
        if (agent["import_path"] != expected_agent or agent["model_name"] != original["model"]
                or int(agent["kwargs"]["seed"]) != seed
                or int(agent["kwargs"].get("max_output_tokens", 512)) != original["max_output_tokens"]
                or int(agent["kwargs"].get("max_agent_turns", 6)) != 6
                or float(agent["kwargs"].get("temperature", 0.2)) != 0.2
                or float(agent["kwargs"].get("top_p", 1.0)) != 1.0):
            raise ValueError(f"Framework, model or generation settings differ for {original_dir} and {harbor_dir}")
        if seeds and (framework, model, token_cap) != (code, original["model"], original["max_output_tokens"]):
            raise ValueError("Use one framework, model and output cap per comparison.")
        if seed in seeds:
            raise ValueError(f"Repeated seed {seed}")
        framework, model, token_cap = code, original["model"], original["max_output_tokens"]
        seeds.append(seed)

        task_names = set()
        for result_path in harbor_dir.glob("*/result.json"):
            trial = read_json(result_path)
            verify_model_route(original, trial, result_path)
            if trial.get("exception_info") or not trial.get("reward_valid"):
                raise ValueError(f"Invalid Harbor trial: {result_path}")
            check_harbor_provider_errors(trial, result_path)
            verdict = read_json(result_path.parent / "verifier/verdict.json")
            name = "-".join((verdict["task_id"].lower(), METHOD_LABELS[verdict["recovery"]], verdict["condition"]))
            if (Path(trial["task_id"]["path"]).name != name or not verdict["final"] or name in task_names
                    or trial["agent_info"]["name"] != f"undobench-{code.lower()}"
                    or trial["verifier_result"]["rewards"]["reward"] != int(verdict["success"])):
                raise ValueError(f"Task identity or final verdict mismatch for {result_path}")
            task_names.add(name)
        if len(task_names) != 2 * count:
            raise ValueError(f"Incomplete Harbor results at {harbor_dir}")

        a = index_rows(*original_rows(original_dir / "matrix.csv", native), count)
        b = index_rows(*harbor_rows(harbor_dir, native), count)
        if a.keys() != keys or b.keys() != keys or (expected_keys is not None and expected_keys != keys):
            raise ValueError(f"Workflow/method identities differ from the selected TEST grid for seed {seed}.")
        pair_ids = {row["pair_id"] for row in a.values()}
        if len(pair_ids) != count or not all(pair_ids):
            raise ValueError(f"Repeated or missing native pair IDs at {original_dir}")
        check_native_provider_errors(original_dir, pair_ids)
        if any(row["framework_code"] != code or int(row["trial_index"]) != seed or row["model_id"] != model
               for row in a.values()):
            raise ValueError(f"Original matrix does not match its run configuration at {original_dir}")
        expected_keys = set(a)
        results.append(paired_summary(a, b, seed))
        if sqlite_sensitivity:
            sensitivity_runs.append(sensitivity_seed(original_dir, harbor_dir, a, b, seed, framework, model, native=native))

    result = {"framework": framework, "model": model, "seeds": seeds, "max_output_tokens": token_cap,
              "scope": scope, "methods": sorted(selected), "oracle": "native" if native else "adapter", "runs": results,
              "metric_definitions": {"eor": "Legacy failure-class proxy from analyze_rb7n7_test.py. "
                                     "Published exactly-once semantic effect rates use reproduce_eor.py."},
              "estimates": estimate_runs(results, selected)}
    if sqlite_sensitivity:
        result["sqlite_sensitivity"] = {"excluded_pairs": [["RB-DB-004", "b0"], ["RB-DB-004", "b2"]],
                                        "runs": sensitivity_runs, "estimates": estimate_runs(sensitivity_runs, selected)}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, nargs=2, action="append", required=True,
                        metavar=("ORIGINAL_DIR", "HARBOR_JOB"))
    parser.add_argument("--native-oracle", action="store_true")
    parser.add_argument("--methods", nargs="+", choices=["b0", "b2", "none"], default=list(PAPER_METHODS),
                        help="Default: b0 b2 (24 pairs). Use none alone for the 12-pair baseline.")
    parser.add_argument("--expected-pairs", type=int, help="Override count for an explicitly selected workflow subset.")
    parser.add_argument("--sqlite-sensitivity", action="store_true",
                        help="Also report B0/B2 after excluding both RB-DB-004 pairs, and show their trial evidence.")
    args = parser.parse_args()
    print(json.dumps(compare(args.run, args.expected_pairs, args.native_oracle, args.methods, args.sqlite_sensitivity), indent=2))
