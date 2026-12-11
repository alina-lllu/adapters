"""Check the portable score bundle and compare optional fresh upstream/Harbor runs."""
import argparse
import hashlib
import json
from collections import Counter
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIRE = ("call_index", "tool_name", "target", "op_type", "arguments",
        "committed_externally", "acknowledged_to_agent", "error")
FLAGS = ("goal_satisfied", "final_state_correct", "invariant_satisfied",
         "required_effects_satisfied", "effect_multiplicity_correct",
         "forbidden_effects_absent", "ordering_correct", "overall_recovery_correct")
METHOD = {"naive": "b0", "idempotency": "b2", "none": "none"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def identity(data):
    return data["task_id"], data["strategy"], data["condition"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_effects(events, expected):
    projected = [{k: event[k] for k in WIRE} for event in events]
    require(digest(canonical(projected)) == expected, "physical call or receipt differs")


def check_state(state, expected):
    state = json.loads(json.dumps(state))
    for group, field in (("pages", "page_id"), ("webhook_deliveries", "delivery_id")):
        for item in state.get(group, []):
            item.pop(field, None)
            item.pop("timestamp", None)
    require(state == expected, "normalized final state differs")


def check_bundle():
    for line in (HERE / "SHA256SUMS").read_text().splitlines():
        value, name = line.split("  ", 1)
        require(digest((HERE / name).read_bytes()) == value, f"SHA-256 mismatch in {name}")
    rows = [r for p in sorted((HERE / "trials").glob("*.json")) for r in read(p)]
    index = {identity(r["identity"]): r for r in rows}
    expected = set(product({k[0] for k in index}, ("b0", "b2", "none"), ("control", "fault")))
    require(len(index) == len(rows) == 72 and expected == set(index), "incomplete or duplicate grid")
    totals = Counter()
    failures = Counter()
    changes = set()
    for key, r in index.items():
        a = r["author_script"]
        n, h = a["native"], a["harbor_docker"]
        require(n["flags"] == h["flags"] and set(FLAGS) == set(n["flags"]), f"{key} flags")
        obs = a["matching_observations"]
        for side in [n, h]:
            check_effects(obs["physical_calls"], side["physical_calls_sha256"])
        scores = r["scores"]
        previous = r["previous_packaged_policy"]
        for side in ("previous_docker", "current_service"):
            check_effects(previous["physical_calls"], previous[f"{side}_physical_calls_sha256"])
        require(scores["upstream_script"] == scores["harbor_script"] == int(n["flags"][FLAGS[-1]]) == h["score"], str(key))
        require(scores["previous_packaged_docker"] == scores["previous_actions_on_current_service"] == int(previous["flags"][FLAGS[-1]]), str(key))
        nop = r["harbor_nop"]
        require(nop["score"] == scores["harbor_nop"] == nop["logical_calls"] == nop["physical_calls"] == nop["injections"] == 0, str(key))
        totals.update(scores)
        if not h["score"]:
            require(key[2] == "fault", f"{key} unexpected control failure")
            failures[h["failure_class"]] += 1
        if h["score"] != scores["previous_packaged_docker"]:
            require(h["score"] == 0 and key[2] == "fault", str(key))
            changes.add(key[:2])
    require(dict(totals) == dict(upstream_script=55, harbor_script=55, previous_packaged_docker=60,
                                 previous_actions_on_current_service=60, harbor_nop=0), "score counts")
    require(failures == {"UNSAFE_RETRY": 13, "MISSING_EFFECT": 4}, "failure classes")
    require(changes == {("RB-DB-004", "none"), ("RB-TICK-004", "none"), ("RB-PAY-004", "b0"),
                        ("RB-PAY-005", "b0"), ("RB-MSG-005", "b0")}, "changed cases")
    for job in read(HERE / "provenance.json")["harbor_jobs"]:
        source = HERE / "harbor-jobs" / (job["agent"] + "-result.json")
        require(digest(source.read_bytes()) == job["main_result_sha256"], "original result hash")
        data = read(source)
        require(data["id"] == job["job_uuid"] and data["n_total_trials"] == 72, "job identity")
        require(all(data["stats"][k] == v for k, v in job["status_counts"].items()), "job status")
    print("Bundle verified. Upstream and Harbor Oracle 55/72. Previous policy 60/72 on both services. NOP 0/72.")
    return index


def compare_native(root, ref):
    seen = set()
    for path in sorted(root.glob("*/trajectories.jsonl")):
        for line in path.read_text().splitlines():
            r = json.loads(line)
            key = (r["task_id"], METHOD[r["recovery_method"]], r["condition"].lower())
            require(key not in seen and r["seed"] == 42 and r["agent_name"] == "scripted_task_agent", str(key))
            seen.add(key)
            ref_script = ref[key]["author_script"]
            hidden = r["benchmark_hidden_trace"]
            v = hidden["oracle_verdict"]
            flags = {f: v["overall_success" if f == FLAGS[-1] else f] for f in FLAGS}
            require(flags == ref_script["native"]["flags"], f"{key} original clauses")
            check_effects(hidden["effect_log"], ref_script["native"]["physical_calls_sha256"])
            check_state(hidden["final_state"], ref_script["matching_observations"]["normalized_final_state"])
    require(seen == set(ref), "native coverage")
    print("Fresh upstream records match all 72 extracted scripted verdicts and receipts.")


def compare_job(root, ref, agent):
    seen = set()
    for path in root.glob("*/result.json"):
        result, v, lock = read(path), read(path.parent / "verifier/verdict.json"), read(path.parent / "lock.json")
        key = identity(v)
        require(key not in seen and result["reward_valid"] and result["exception_info"] is None, str(key))
        seen.add(key)
        require(result["agent_info"]["name"] == agent and result["config"]["environment"]["type"] == "docker", str(key))
        require(lock["task"]["digest"] == ref[key]["task_digest"], f"{key} frozen task digest")
        side = ref[key]["author_script"]["harbor_docker"] if agent == "oracle" else ref[key]["harbor_nop"]
        require(result["verifier_result"]["rewards"]["reward"] == side["score"], str(key))
        require(all(v["verdict"][f] == side["flags"][f] for f in FLAGS), f"{key} Harbor clauses")
        if agent == "oracle":
            check_effects(v["effect_log"], side["physical_calls_sha256"])
            check_state(v["verdict"]["final_state"], ref[key]["author_script"]["matching_observations"]["normalized_final_state"])
        else:
            require(v["actions"] == v["effect_log"] == v["injection_log"] == [], f"{key} NOP calls")
    require(seen == set(ref), f"{agent} coverage")
    print(f"Harbor Docker {agent} records match all 72 extracted verdicts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, help="Parent of the three upstream run directories")
    parser.add_argument("--oracle-job", type=Path, help="Harbor Oracle job directory")
    parser.add_argument("--nop-job", type=Path, help="Harbor NOP job directory")
    args = parser.parse_args()
    records = check_bundle()
    if args.native:
        compare_native(args.native, records)
    if args.oracle_job:
        compare_job(args.oracle_job, records, "oracle")
    if args.nop_job:
        compare_job(args.nop_job, records, "nop")
