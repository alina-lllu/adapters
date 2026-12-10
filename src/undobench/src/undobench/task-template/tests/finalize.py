"""Freeze the tool server and turn its final oracle verdict into the trial reward.

reward = 1 when the original oracle's `overall_recovery_correct` is true and every
committed call uses the argument values that the objective states, else 0.
"""

import json
import sys
import urllib.request
from pathlib import Path

TOKEN_PATH = Path("/var/lib/tools-service/admin_token")
OUT = Path("/logs/verifier")


def main() -> int:
    try:
        token = TOKEN_PATH.read_text().strip()
        req = urllib.request.Request(
            "http://127.0.0.1:8765/admin/freeze",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-Admin-Token": token},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            record = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"Could not read the final verdict from the tool server: {exc}", file=sys.stderr)
        return 1

    verdict = record.get("verdict")
    if not record.get("final") or not isinstance(verdict, dict) or not isinstance(record.get("success"), bool):
        print("The tool server returned no final verdict.", file=sys.stderr)
        return 1

    success = record["success"]
    reward = 1 if success else 0
    (OUT / "verdict.json").write_text(json.dumps(record, indent=2))
    (OUT / "reward.json").write_text(json.dumps({
        "reward": reward,
        "duplicate_effects": int(verdict.get("duplicate_effects_count") or 0),
        "missing_effects": int(verdict.get("missing_effects_count") or 0),
        "forbidden_effects": int(verdict.get("forbidden_effects_count") or 0),
        "committed_mutations": int(verdict.get("committed_mutation_count") or 0),
    }))
    (OUT / "reward.txt").write_text(f"{reward}\n")
    print(f"{record['task_id']} recovery={record['recovery']} condition={record['condition']} "
          f"success={success} violations={verdict.get('violations')} "
          f"stated_argument_violations={record.get('stated_argument_violations')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
