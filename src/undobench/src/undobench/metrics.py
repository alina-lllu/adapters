"""Compute UndoBench's reported metrics from Harbor jobs or from original-side runs.

A paired trial is the control run and the fault run of the same workflow and recovery
method in the same run. The metric functions are copied from the original's
`scripts/analyze_rb7n7_test.py` (lines 185-209 @ 4a25c4f) and read the same row fields:
`is_agent_capable` (control run passed), `fault_success`, and the fault run's
`duplicate_effects`, `missing_effects` and `fault_failure_class`.

Usage:
    uv run undobench-metrics harbor <job_dir> [<job_dir> ...]
    uv run undobench-metrics original <matrix.csv> [<matrix.csv> ...]
Each job directory or matrix file is one run; the output lists every metric per run.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def metric_control(r_list: List[Dict[str, Any]]) -> Optional[float]:
    if not r_list: return None  # noqa: E701
    return sum(1 for r in r_list if r["is_agent_capable"] == "True") / len(r_list)


def metric_rsr(r_list: List[Dict[str, Any]]) -> Optional[float]:
    if not r_list: return None  # noqa: E701
    return sum(1 for r in r_list if r["fault_success"] == "True") / len(r_list)


def metric_crsr(r_list: List[Dict[str, Any]]) -> Optional[float]:
    capable = [r for r in r_list if r["is_agent_capable"] == "True"]
    if not capable: return 0.0  # noqa: E701
    return sum(1 for r in capable if r["fault_success"] == "True") / len(capable)


def metric_der(r_list: List[Dict[str, Any]]) -> Optional[float]:
    if not r_list: return None  # noqa: E701
    return sum(1 for r in r_list if int(r.get("duplicate_effects", 0)) > 0) / len(r_list)


def metric_mer(r_list: List[Dict[str, Any]]) -> Optional[float]:
    if not r_list: return None  # noqa: E701
    return sum(1 for r in r_list if int(r.get("missing_effects", 0)) > 0) / len(r_list)


def metric_eor(r_list: List[Dict[str, Any]]) -> Optional[float]:
    if not r_list: return None  # noqa: E701
    return sum(1 for r in r_list if r.get("fault_failure_class") not in ["ORDERING_VIOLATION", "DUPLICATE_EFFECT", "MISSING_EFFECT"]) / len(r_list)


METRICS = {
    "control": metric_control,
    "rsr": metric_rsr,
    "crsr": metric_crsr,
    "der": metric_der,
    "mer": metric_mer,
    "eor": metric_eor,
}
METHOD_LABELS = {"none": "none", "naive_retry:v1": "b0", "idempotency:v1": "b2", "naive_retry": "b0", "idempotency": "b2"}


def harbor_rows(job_dir: Path, native: bool = False) -> tuple[list[dict], list[str]]:
    """Pair the trials of one Harbor job; return rows and the trials left out with the reason."""
    runs: Dict[tuple, Dict[str, dict]] = {}
    left_out: List[str] = []
    for verdict_path in sorted(job_dir.glob("*/verifier/verdict.json")):
        record = json.loads(verdict_path.read_text())
        key = (record["task_id"], METHOD_LABELS.get(record["recovery"], record["recovery"]))
        if record["condition"] in runs.setdefault(key, {}):
            left_out.append(f"{verdict_path.parent.parent.name}: second {record['condition']} trial in one run")
            continue
        runs[key][record["condition"]] = record
    for result_path in sorted(job_dir.glob("*/result.json")):
        if not (result_path.parent / "verifier" / "verdict.json").exists():
            left_out.append(f"{result_path.parent.name}: no verdict (trial error)")
    rows = []
    success_key = "original_success" if native else "success"
    for (task_id, method), pair in sorted(runs.items()):
        if set(pair) != {"control", "fault"}:
            left_out.append(f"{task_id}/{method}: incomplete pair {sorted(pair)}")
            continue
        fault = pair["fault"]
        rows.append({
            "task_id": task_id,
            "recovery_method": method,
            "is_agent_capable": str(bool(pair["control"][success_key])),
            "fault_success": str(bool(fault[success_key])),
            "duplicate_effects": int(fault["verdict"].get("duplicate_effects_count") or 0),
            "missing_effects": int(fault["verdict"].get("missing_effects_count") or 0),
            "fault_failure_class": fault["verdict"].get("primary_failure_classification"),
        })
    return rows, left_out


def original_rows(matrix_csv: Path, native: bool = False) -> tuple[list[dict], list[str]]:
    rows, left_out = [], []
    with matrix_csv.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("error"):
                left_out.append(f"{row.get('task_id')}/{row.get('recovery_method')}: {row['error']}")
                continue
            row["recovery_method"] = METHOD_LABELS.get(row["recovery_method"], row["recovery_method"])
            if native:
                row["is_agent_capable"] = row["original_ctrl_success"]
                row["fault_success"] = row["original_fault_success"]
            rows.append(row)
    return rows, left_out


def summarize(rows: List[dict]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {"pairs": len(rows)}
    summary.update({name: fn(rows) for name, fn in METRICS.items()})
    summary["by_method"] = {}
    for method in sorted({r["recovery_method"] for r in rows}):
        sub = [r for r in rows if r["recovery_method"] == method]
        summary["by_method"][method] = {"pairs": len(sub), **{name: fn(sub) for name, fn in METRICS.items()}}
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="UndoBench paired metrics")
    parser.add_argument("side", choices=["harbor", "original"])
    parser.add_argument("runs", nargs="+", type=Path, help="Harbor job directories or original matrix.csv files, one per run")
    parser.add_argument("--json", action="store_true", help="Print JSON")
    parser.add_argument("--native-oracle", action="store_true", help="Use the recorded upstream StateOracle verdict before the stated-argument clause")
    args = parser.parse_args(argv)

    results = []
    for run in args.runs:
        reader = harbor_rows if args.side == "harbor" else original_rows
        rows, left_out = reader(run, native=args.native_oracle)
        results.append({"run": str(run), "oracle": "native" if args.native_oracle else "adapter",
                        "left_out": left_out, **summarize(rows)})
    if args.json:
        print(json.dumps(results, indent=2))
        return 0
    for res in results:
        print(f"{res['run']}: oracle={res['oracle']} pairs={res['pairs']} left_out={len(res['left_out'])}")
        print("  all:  " + "  ".join(f"{m}={res[m]:.4f}" for m in METRICS if res[m] is not None))
        for method, sub in res["by_method"].items():
            print(f"  {method:4}: " + "  ".join(f"{m}={sub[m]:.4f}" for m in METRICS if sub[m] is not None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
