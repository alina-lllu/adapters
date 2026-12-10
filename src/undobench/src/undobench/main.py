"""Generate Harbor tasks for UndoBench.

Constructs the adapter defined in adapter.py and calls run() to write the tasks to
the output directory.
"""

import argparse
import sys
from pathlib import Path

from .adapter import RECOVERY_METHODS, UndoBenchAdapter

# Default output dir: <repo>/datasets/undobench
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[4] / "datasets" / "undobench"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write generated tasks",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Generate only the first N tasks",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing tasks",
    )
    parser.add_argument(
        "--task-ids",
        nargs="+",
        default=None,
        help="Only generate these tasks: generated names (rb-pay-004-b0-fault) or original IDs (RB-PAY-004)",
    )
    parser.add_argument(
        "--methods",
        nargs="+",
        choices=list(RECOVERY_METHODS),
        default=None,
        help="Recovery methods to generate (default: none b0 b2)",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Local checkout of the original at the pinned commit (default: download it)",
    )
    args = parser.parse_args()

    adapter = UndoBenchAdapter(
        args.output_dir,
        overwrite=args.overwrite,
        limit=args.limit,
        task_ids=args.task_ids,
        methods=args.methods,
        source_dir=args.source_dir,
    )

    try:
        adapter.run()
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
