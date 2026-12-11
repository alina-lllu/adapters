"""Public package interface for the pinned UndoBench task generator."""

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ._generator import NAME, generate


@dataclass
class UndoBenchAdapter:
    """Generate one selected grid into its own output directory."""

    source: Path
    output_dir: Path
    split: str = "full"
    task_ids: Sequence[str] = ()
    limit: int | None = None
    overwrite: bool = False
    organization: str = NAME

    def run(self) -> list[dict[str, str]]:
        from .main import register_dataset

        rows = generate(
            self.source, self.output_dir, self.split, self.task_ids, self.limit,
            self.overwrite, self.organization,
        )
        register_dataset(self.output_dir, self.organization, rows)
        return rows
