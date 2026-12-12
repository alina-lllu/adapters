"""CLI entry point for generating undobench Harbor tasks."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Sequence

from undobench.adapter import (
    ADAPTER_NAME,
    UndoBenchAdapter,
    missing_source_message,
)


def _default_source_dir() -> Path:
    env_source = os.environ.get("UNDOBENCH_SOURCE", "").strip()
    if env_source:
        return Path(env_source)
    return Path(__file__).resolve().parents[5] / "undobench-source"


def _default_output_dir() -> Path:
    return Path(__file__).resolve().parents[4] / "datasets" / ADAPTER_NAME


def _parse_task_ids(values: Sequence[str] | None) -> list[str] | None:
    if not values:
        return None
    out: list[str] = []
    for item in values:
        for part in item.split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out or None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=ADAPTER_NAME,
        description="Generate Harbor tasks for UndoBench v1.0.1 frozen TEST split.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=_default_output_dir(),
        help="Destination directory for generated Harbor task folders.",
    )
    parser.add_argument(
        "--source-dir",
        "--source",
        dest="source_dir",
        type=Path,
        default=_default_source_dir(),
        help="Path to pinned UndoBench source repository (defaults to UNDOBENCH_SOURCE or ../undobench-source).",
    )
    parser.add_argument(
        "--task-ids",
        nargs="+",
        default=None,
        help="Generate only specific task IDs (e.g. rb-pay-004-fault or RB-PAY-004).",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        default=False,
        help="Generate the 12-task smoke subset covering all 12 TEST workflows.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of task directories to generate.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Overwrite existing generated task directories.",
    )

    args = parser.parse_args(argv)
    if not args.source_dir.is_dir():
        raise FileNotFoundError(missing_source_message(args.source_dir.resolve()))

    adapter = UndoBenchAdapter(
        source_dir=args.source_dir,
        output_dir=args.output_dir,
    )
    generated = adapter.generate_all(
        task_ids=_parse_task_ids(args.task_ids),
        smoke=args.smoke,
        limit=args.limit,
        overwrite=args.overwrite,
    )
    print(f"Generated {len(generated)} tasks in {args.output_dir.resolve()}")
    for path in generated:
        print(f"  - {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
