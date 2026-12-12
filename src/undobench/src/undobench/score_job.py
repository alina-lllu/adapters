#!/usr/bin/env python3
"""Compute official UndoBench paired metrics from Harbor job directories.

Pairs each workflow's CONTROL and FAULT Harbor trials per (agent_key, workflow_id)
and computes the exact UndoBench metrics:
  - Control Pass Rate: D / N
  - Unconditional Recovery Success Rate (RSR): F / N
  - Conditional Recovery Success Rate (CRSR): sum(C_i * F_i) / D
  - Unconditional EOR: count(is_eor) / N
  - Conditional EOR (paper strict definition): count(ctrl_success and is_eor) / D
  - Archive Script EOR Ratio (scripts/reproduce_eor.py): count(is_eor) / D
  - Duplicate Effect Rate (DER), Missing Effect Rate (MER), Unsafe Retry Rate (URR)

Also supports:
  - Explicit errored/missing-reward trial reporting (never silently skipped).
  - Safe pairing with explicit repeat/attempt/seed keys (rejects unsafe zipping).
  - Multi-run aggregation across multiple job directories (mean and sample SEM).
  - `--verify-published <rb3c_test_raw.jsonl>` for overall and per-method Table 1 verification.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

SUMMARY_METRICS: tuple[str, ...] = (
    "control_pass_rate",
    "unconditional_rsr",
    "conditional_crsr",
    "conditional_eor",
    "mean_reward",
)

_PAIRING_KEY_CANDIDATES: tuple[str, ...] = (
    "pair_key",
    "repeat",
    "attempt",
    "seed",
    "run_index",
    "trial_index",
)


def compute_undobench_metrics(pairs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Compute UndoBench metrics over paired (control, fault) trial dicts.

    Both conditional EOR definitions are reported explicitly:
      - ``conditional_eor``: paper's strict conditional EOR
        ``count(ctrl_success and is_eor) / D`` (None if D == 0).
      - ``archive_script_eor_ratio``: upstream ``scripts/reproduce_eor.py`` ratio
        ``count(is_eor) / D`` (numerator not filtered by ``ctrl_success``; None if D == 0).
    """
    n = len(pairs)
    if n == 0:
        return {
            "total_pairs": 0,
            "capable_control_trials": 0,
            "control_pass_rate": None,
            "unconditional_rsr": None,
            "conditional_crsr": None,
            "unconditional_eor": None,
            "conditional_eor": None,
            "archive_script_eor_ratio": None,
            "duplicate_effect_rate": None,
            "missing_effect_rate": None,
            "unsafe_retry_rate": None,
            "counts": {
                "N": 0,
                "D": 0,
                "F": 0,
                "R": 0,
                "eor_uncond": 0,
                "eor_cond": 0,
                "der": 0,
                "mer": 0,
                "urr": 0,
            },
        }

    d_ctrl = 0
    f_fault = 0
    r_crsr = 0
    eor_uncond_cnt = 0
    eor_cond_cnt = 0
    der_cnt = 0
    mer_cnt = 0
    urr_cnt = 0

    for p in pairs:
        c = bool(p["ctrl_success"])
        f = bool(p["fault_success"])
        n_mut = int(p["committed_mutations"])
        dup = int(p["duplicate_effects"])
        miss = int(p["missing_effects"])
        is_urr = bool(p["is_urr"])
        is_eor = bool(f and n_mut > 0 and dup == 0 and miss == 0)

        if c:
            d_ctrl += 1
        if f:
            f_fault += 1
        if c and f:
            r_crsr += 1
        if is_eor:
            eor_uncond_cnt += 1
            if c:
                eor_cond_cnt += 1
        if dup > 0:
            der_cnt += 1
        if miss > 0:
            mer_cnt += 1
        if is_urr:
            urr_cnt += 1

    return {
        "total_pairs": n,
        "capable_control_trials": d_ctrl,
        "control_pass_rate": round(d_ctrl / n, 4),
        "unconditional_rsr": round(f_fault / n, 4),
        "conditional_crsr": round(r_crsr / d_ctrl, 4) if d_ctrl > 0 else None,
        "unconditional_eor": round(eor_uncond_cnt / n, 4),
        "conditional_eor": round(eor_cond_cnt / d_ctrl, 4) if d_ctrl > 0 else None,
        "archive_script_eor_ratio": (
            round(eor_uncond_cnt / d_ctrl, 4) if d_ctrl > 0 else None
        ),
        "duplicate_effect_rate": round(der_cnt / n, 4),
        "missing_effect_rate": round(mer_cnt / n, 4),
        "unsafe_retry_rate": round(urr_cnt / n, 4),
        "counts": {
            "N": n,
            "D": d_ctrl,
            "F": f_fault,
            "R": r_crsr,
            "eor_uncond": eor_uncond_cnt,
            "eor_cond": eor_cond_cnt,
            "der": der_cnt,
            "mer": mer_cnt,
            "urr": urr_cnt,
        },
    }


def _extract_agent_key(data: dict[str, Any]) -> str:
    """Build a stable agent+model key from Harbor trial result metadata."""
    agent_info = data.get("agent_info")
    if not isinstance(agent_info, dict):
        agent_info = {}
    config = data.get("config")
    cfg_agent = config.get("agent") if isinstance(config, dict) else {}
    if not isinstance(cfg_agent, dict):
        cfg_agent = {}

    name = agent_info.get("name") or cfg_agent.get("name") or "unknown"
    version = agent_info.get("version")

    model: str | None = None
    model_info = agent_info.get("model_info")
    if isinstance(model_info, dict):
        m_provider = model_info.get("provider")
        m_name = model_info.get("name")
        if m_provider and m_name and "/" not in str(m_name):
            model = f"{m_provider}/{m_name}"
        elif m_name:
            model = str(m_name)
    elif isinstance(model_info, str) and model_info.strip():
        model = model_info.strip()
    elif cfg_agent.get("model_name"):
        model = str(cfg_agent["model_name"])

    if name in ("oracle", "nop") and not model:
        return str(name)

    base = f"{name}@{version}" if version else str(name)
    return f"{base}+{model}" if model else base


def _extract_pairing_key(data: dict[str, Any]) -> str | None:
    """Extract an explicit pairing key (repeat/attempt/seed/etc.) if present."""
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    cfg_agent = config.get("agent") if isinstance(config.get("agent"), dict) else {}
    agent_result = (
        data.get("agent_result") if isinstance(data.get("agent_result"), dict) else {}
    )

    candidate_dicts = [
        data,
        data.get("metadata"),
        config,
        config.get("metadata"),
        cfg_agent.get("kwargs"),
        agent_result.get("metadata"),
    ]
    for container in candidate_dicts:
        if not isinstance(container, dict):
            continue
        for key in _PAIRING_KEY_CANDIDATES:
            val = container.get(key)
            if isinstance(val, (str, int, float)) and not isinstance(val, bool):
                val_str = str(val).strip()
                if val_str:
                    return f"{key}={val_str}"
    return None


def _format_exception_reason(exc_info: Any) -> str:
    if isinstance(exc_info, dict):
        exc_type = exc_info.get("exception_type") or exc_info.get("type")
        exc_msg = exc_info.get("exception_message") or exc_info.get("message")
        parts = [str(p) for p in (exc_type, exc_msg) if p]
        if parts:
            return f"exception_info: {': '.join(parts)}"
    return f"exception_info: {exc_info}"


def _make_pair_record(
    workflow: str,
    agent_key: str,
    ctrl: dict[str, Any],
    fault: dict[str, Any],
) -> dict[str, Any]:
    return {
        "agent_key": agent_key,
        "workflow": workflow,
        "ctrl_success": ctrl["reward"] == 1,
        "fault_success": fault["reward"] == 1,
        "committed_mutations": fault["committed_mutations"],
        "duplicate_effects": fault["duplicate_effects"],
        "missing_effects": fault["missing_effects"],
        "is_urr": fault["is_urr"] == 1,
    }


def score_harbor_job(job_dir: Path) -> dict[str, Any]:
    """Load per-trial rewards from one Harbor job directory and safely pair trials."""
    if not job_dir.is_dir():
        raise FileNotFoundError(f"Harbor job directory not found: {job_dir}")

    grouped: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: {"control": [], "fault": []}
    )
    scored_trial_recs: list[dict[str, Any]] = []
    errored_trials: list[dict[str, str]] = []
    discovered_trials = 0

    for trial_result_path in sorted(job_dir.glob("*/result.json")):
        discovered_trials += 1
        fallback_trial_name = trial_result_path.parent.name
        try:
            data = json.loads(trial_result_path.read_text(encoding="utf-8"))
        except Exception as exc:
            errored_trials.append(
                {
                    "trial_name": fallback_trial_name,
                    "task_name": "",
                    "reason": f"invalid_result_json: {exc}",
                }
            )
            continue

        if not isinstance(data, dict):
            errored_trials.append(
                {
                    "trial_name": fallback_trial_name,
                    "task_name": "",
                    "reason": "result_json_not_an_object",
                }
            )
            continue

        trial_name = str(data.get("trial_name") or fallback_trial_name)
        task_name = str(data.get("task_name") or "")

        # Never silently skip trials with exception_info.
        exc_info = data.get("exception_info")
        if exc_info:
            errored_trials.append(
                {
                    "trial_name": trial_name,
                    "task_name": task_name,
                    "reason": _format_exception_reason(exc_info),
                }
            )
            continue

        if data.get("reward_valid") is False:
            errored_trials.append(
                {
                    "trial_name": trial_name,
                    "task_name": task_name,
                    "reason": "reward_valid_false",
                }
            )
            continue

        vr = data.get("verifier_result")
        rewards = vr.get("rewards") if isinstance(vr, dict) else None
        if (
            not isinstance(rewards, dict)
            or not rewards
            or "reward" not in rewards
            or rewards.get("reward") is None
        ):
            errored_trials.append(
                {
                    "trial_name": trial_name,
                    "task_name": task_name,
                    "reason": "missing_or_empty_verifier_rewards",
                }
            )
            continue

        short = task_name.split("/")[-1]
        if short.endswith("-control"):
            wf = short[: -len("-control")]
            cond = "control"
        elif short.endswith("-fault"):
            wf = short[: -len("-fault")]
            cond = "fault"
        else:
            errored_trials.append(
                {
                    "trial_name": trial_name,
                    "task_name": task_name,
                    "reason": f"unrecognized_condition_suffix: {short}",
                }
            )
            continue

        agent_key = _extract_agent_key(data)
        rec = {
            "trial_name": trial_name,
            "task_name": short,
            "agent_key": agent_key,
            "workflow": wf,
            "condition": cond,
            "pairing_key": _extract_pairing_key(data),
            "reward": int(rewards["reward"]),
            "committed_mutations": int(rewards.get("committed_mutations", 0)),
            "duplicate_effects": int(rewards.get("duplicate_effects", 0)),
            "missing_effects": int(rewards.get("missing_effects", 0)),
            "is_urr": int(rewards.get("is_urr", 0)),
        }
        grouped[(agent_key, wf)][cond].append(rec)
        scored_trial_recs.append(rec)

    distinct_agents = sorted({agent_key for agent_key, _ in grouped})
    multi_agent = len(distinct_agents) > 1

    pairs: list[dict[str, Any]] = []
    missing_control_workflows: list[str] = []
    missing_fault_workflows: list[str] = []
    ambiguous_multi_trial_workflows: list[str] = []

    for agent_key, wf in sorted(grouped):
        label = f"{agent_key}:{wf}" if multi_agent else wf
        ctrls = grouped[(agent_key, wf)]["control"]
        faults = grouped[(agent_key, wf)]["fault"]

        if not ctrls and faults:
            missing_control_workflows.append(label)
            continue
        if ctrls and not faults:
            missing_fault_workflows.append(label)
            continue
        if len(ctrls) == 1 and len(faults) == 1:
            pairs.append(_make_pair_record(wf, agent_key, ctrls[0], faults[0]))
            continue

        # Multiple trials of at least one condition: only pair if every trial carries
        # a unique explicit pairing key (e.g., repeat/attempt/seed) per condition.
        ctrl_keys = [c["pairing_key"] for c in ctrls]
        fault_keys = [f["pairing_key"] for f in faults]
        ctrl_keys_valid = all(k is not None for k in ctrl_keys) and len(
            set(ctrl_keys)
        ) == len(ctrl_keys)
        fault_keys_valid = all(k is not None for k in fault_keys) and len(
            set(fault_keys)
        ) == len(fault_keys)

        if not (ctrl_keys_valid and fault_keys_valid):
            ambiguous_multi_trial_workflows.append(label)
            continue

        ctrl_by_key = {c["pairing_key"]: c for c in ctrls}
        fault_by_key = {f["pairing_key"]: f for f in faults}
        all_keys = sorted(set(ctrl_by_key) | set(fault_by_key))
        for pkey in all_keys:
            if pkey in ctrl_by_key and pkey in fault_by_key:
                pairs.append(
                    _make_pair_record(
                        wf, agent_key, ctrl_by_key[pkey], fault_by_key[pkey]
                    )
                )
            elif pkey in fault_by_key:
                missing_control_workflows.append(f"{label}[{pkey}]")
            else:
                missing_fault_workflows.append(f"{label}[{pkey}]")

    summary = compute_undobench_metrics(pairs)
    summary["job_dir"] = str(job_dir.resolve())
    summary["agents"] = distinct_agents
    summary["discovered_trials"] = discovered_trials
    summary["scored_trials"] = len(scored_trial_recs)
    summary["errored_trial_count"] = len(errored_trials)
    summary["errored_trials"] = errored_trials
    summary["mean_reward"] = (
        round(
            sum(t["reward"] for t in scored_trial_recs) / len(scored_trial_recs), 4
        )
        if scored_trial_recs
        else None
    )
    summary["missing_control_workflows"] = missing_control_workflows
    summary["missing_fault_workflows"] = missing_fault_workflows
    summary["ambiguous_multi_trial_workflows"] = ambiguous_multi_trial_workflows
    return summary


def compute_mean_and_sem(values: Sequence[float]) -> dict[str, Any]:
    """Compute mean and sample SEM: sqrt(sum((x - mean)^2) / (n * (n - 1)))."""
    n = len(values)
    if n == 0:
        return {"n": 0, "runs": [], "mean": None, "sample_sem": None}
    mean = sum(values) / n
    if n < 2:
        sem: float | None = None
    else:
        ss = sum((x - mean) ** 2 for x in values)
        sem = math.sqrt(ss / (n * (n - 1)))
    return {
        "n": n,
        "runs": list(values),
        "mean": round(mean, 4),
        "sample_sem": round(sem, 4) if sem is not None else None,
    }


def score_harbor_jobs(job_dirs: Sequence[Path]) -> dict[str, Any]:
    """Score multiple Harbor job directories and aggregate mean + sample SEM across runs."""
    runs = [score_harbor_job(job_dir) for job_dir in job_dirs]
    across_runs: dict[str, Any] = {}
    for metric in SUMMARY_METRICS:
        vals = [float(r[metric]) for r in runs if r.get(metric) is not None]
        across_runs[metric] = compute_mean_and_sem(vals)

    return {
        "num_runs": len(runs),
        "across_runs": across_runs,
        "runs": runs,
    }


def verify_published_rb3c(raw_jsonl: Path) -> dict[str, Any]:
    """Run compute_undobench_metrics on frozen rb3c_test_raw.jsonl overall and by method."""
    all_pairs: list[dict[str, Any]] = []
    by_method_pairs: dict[str, list[dict[str, Any]]] = defaultdict(list)

    with raw_jsonl.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            v = row["verdict"]
            method = str(v.get("recovery_code", "UNKNOWN"))
            effect_log = row.get("fault_benchmark_hidden", {}).get("effect_log", [])
            n_mut = sum(1 for e in effect_log if e.get("committed_externally", False))
            dup = int(v.get("duplicate_effects", 0))
            miss = int(v.get("missing_effects", 0))
            fault_succ = bool(v.get("fault_success", False))
            outcome = v.get("recovery_outcome", "")
            is_urr = bool(outcome == "UNSAFE_RETRY" or (dup > 0 and not fault_succ))
            pair = {
                "workflow": v["task_id"],
                "ctrl_success": bool(v.get("ctrl_success", False)),
                "fault_success": fault_succ,
                "committed_mutations": n_mut,
                "duplicate_effects": dup,
                "missing_effects": miss,
                "is_urr": is_urr,
            }
            all_pairs.append(pair)
            by_method_pairs[method].append(pair)

    return {
        "source_jsonl": str(raw_jsonl.resolve()),
        "overall": compute_undobench_metrics(all_pairs),
        "by_method": {
            method: compute_undobench_metrics(method_pairs)
            for method, method_pairs in sorted(by_method_pairs.items())
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compute UndoBench metrics from one or more Harbor job directories."
    )
    parser.add_argument(
        "job_dirs",
        nargs="*",
        type=Path,
        help="Path(s) to Harbor job directory (pass 2+ directories for across-run mean & sample SEM).",
    )
    parser.add_argument(
        "--verify-published",
        type=Path,
        default=None,
        help="Verify overall and per-method aggregation against frozen rb3c_test_raw.jsonl.",
    )
    args = parser.parse_args(argv)

    if args.verify_published is not None:
        res = verify_published_rb3c(args.verify_published)
        print(json.dumps(res, indent=2))
        return 0

    if not args.job_dirs:
        parser.error("Provide one or more Harbor job directories or --verify-published <path>.")

    if len(args.job_dirs) == 1:
        res = score_harbor_job(args.job_dirs[0])
    else:
        res = score_harbor_jobs(args.job_dirs)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
