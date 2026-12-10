"""Paired sensitivity analysis and database observations for validated native/Harbor runs."""

import json

from undobench.metrics import METHOD_LABELS, summarize


SQLITE_PAIRS = frozenset({("RB-DB-004", "b0"), ("RB-DB-004", "b2")})
CONDITIONS = {"control": "is_agent_capable", "fault": "fault_success"}


def paired_summary(a, b, seed):
    if a.keys() != b.keys():
        raise ValueError(f"Native and Harbor pair identities differ for seed {seed}")
    differences = []
    for (workflow, method), row in sorted(a.items()):
        other = b[workflow, method]
        for condition, field in CONDITIONS.items():
            if row[field] != other[field]:
                differences.append({"workflow": workflow, "method": method, "condition": condition,
                                    "original": row[field] == "True", "harbor": other[field] == "True"})
    return {"seed": seed, "pairs": len(a), "outcome_differences": differences,
            "original": summarize(list(a.values())), "harbor": summarize(list(b.values()))}


def database_observation(state, effects):
    migrations, audit_count = state["migrations"], state["audit_count"]
    if (not isinstance(migrations, list) or not all(type(v) is int for v in migrations)
            or type(audit_count) is not int or audit_count < 0 or not isinstance(effects, list)):
        raise ValueError("Incomplete SQLite snapshot or effect history")
    # Each upstream call_index is per tool. A lack of recorded errors does not prove the lock was free.
    locks = [{"tool_name": e["tool_name"], "call_index": e["call_index"]}
             for e in effects if e["error"] == "database is locked"]
    return {"migrations": migrations, "audit_count": audit_count, "lock_errors": locks}


def database_trials(original_dir, harbor_dir, a, b, seed, framework, model, native):
    """Read both states for every database pair, including the pairs removed from the sensitivity table."""
    expected = {(key, condition) for key in a if key[0].startswith("RB-DB-") for condition in CONDITIONS}
    observations = {"original": {}, "harbor": {}}

    def add(side, key, condition, state, effects):
        identity = (key, condition)
        if identity not in expected or identity in observations[side]:
            raise ValueError(f"Unexpected or repeated {side} database trial {identity}")
        pair = (a if side == "original" else b)[key]
        observations[side][identity] = {
            "engine": side, "workflow": key[0], "method": key[1], "condition": condition,
            "passed": pair[CONDITIONS[condition]] == "True", **database_observation(state, effects),
        }

    with (original_dir / "trajectories.jsonl").open() as file:
        for line in file:
            trace = json.loads(line)
            verdict = trace["verdict"]
            if not verdict["task_id"].startswith("RB-DB-"):
                continue
            key = verdict["task_id"], METHOD_LABELS[verdict["recovery_method"]]
            if (key not in a or verdict["trial_index"] != seed or verdict["framework_code"] != framework
                    or verdict["model_id"] != model or trace["pair_id"] != verdict["pair_id"]
                    or trace["pair_id"] != a[key]["pair_id"]):
                raise ValueError(f"Original trajectory does not match its matrix identity for {key}")
            for condition, prefix in (("control", "ctrl"), ("fault", "fault")):
                hidden = trace[f"{prefix}_benchmark_hidden"]
                recorded = verdict[f"{prefix}_success"]
                if hidden["oracle_verdict"]["success"] is not recorded or type(recorded) is not bool:
                    raise ValueError(f"Original trajectory and hidden verdict differ for {key}/{condition}")
                # The trajectory stores the adapter verdict. In native-oracle mode original_rows()
                # replaces the matrix's fault_success with the pre-clause success.
                if (prefix == "ctrl" or not native) and str(recorded) != a[key][f"{prefix}_success"]:
                    raise ValueError(f"Original trajectory and matrix verdict differ for {key}/{condition}")
                add("original", key, condition, hidden["final_state"], hidden["effect_log"])

    for path in harbor_dir.glob("*/verifier/verdict.json"):
        record = json.loads(path.read_text())
        if not record["task_id"].startswith("RB-DB-"):
            continue
        key = record["task_id"], METHOD_LABELS[record["recovery"]]
        condition = record["condition"]
        if (key not in b or condition not in CONDITIONS or record["final"] is not True
                or str(record["original_success" if native else "success"]) != b[key][CONDITIONS[condition]]):
            raise ValueError(f"Harbor frozen verdict differs from the comparison for {key}/{condition}")
        final = record["verdict"]
        add("harbor", key, condition, final["final_state"], final["observed_effects"])

    if any(seen.keys() != expected for seen in observations.values()):
        raise ValueError(f"Incomplete database diagnostics for seed {seed}")
    return [observations[side][entry] for entry in sorted(expected) for side in observations]


def sensitivity_seed(original_dir, harbor_dir, a, b, seed, framework, model, native=False):
    """Remove both frozen SQLite control/fault pairs after validating the complete primary grid."""
    if a.keys() != b.keys() or not SQLITE_PAIRS.issubset(a):
        raise ValueError(f"Both SQLite pairs must be present on both engines for seed {seed}")
    remaining = a.keys() - SQLITE_PAIRS
    report = paired_summary({k: a[k] for k in sorted(remaining)}, {k: b[k] for k in sorted(remaining)}, seed)
    report["database_trials"] = database_trials(original_dir, harbor_dir, a, b, seed, framework, model, native)
    return report
