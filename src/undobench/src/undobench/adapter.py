"""Core Harbor task generator for UndoBench v1.0.1 held-out TEST split."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

ADAPTER_NAME = "undobench"
UPSTREAM_REPO_URL = "https://github.com/tradertanmay/undobench.git"
EXPECTED_UPSTREAM_COMMIT = "4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
MANIFEST_REL_PATH = Path("benchmark/manifests/TEST_MANIFEST_V1_0_1.json")
EXPECTED_MANIFEST_SHA256 = (
    "77601dbe3035ce1eec46097044c9785e258a28f58d24e28825fa6e490bd97a94"
)
EXPECTED_RECOVERBENCH_FILE_COUNT = 102
EXPECTED_RECOVERBENCH_TREE_SHA256 = (
    "40ebdc3fce268ba5df495e4d14b7b3d5f4e0efa6df3ae5ffc89d4e4566cbe35c"
)
CONDITIONS: tuple[str, str] = ("control", "fault")

# 12-task smoke subset covering all 12 frozen TEST workflows (6 control + 6 fault),
# spanning all 8 domains, single- & multi-step plans, keyed & unkeyed tools, and
# both target_call_index=1 and target_call_index=2.
SMOKE_TASK_IDS: tuple[str, ...] = (
    "rb-cloud-004-control",
    "rb-crm-004-control",
    "rb-db-004-fault",
    "rb-db-005-control",
    "rb-git-004-fault",
    "rb-msg-004-control",
    "rb-msg-005-fault",
    "rb-pay-004-control",
    "rb-pay-005-fault",
    "rb-stor-004-fault",
    "rb-stor-005-control",
    "rb-tick-004-fault",
)

_COMPLEXITY_TO_DIFFICULTY = {
    "C1": "easy",
    "C2": "medium",
    "C3": "hard",
    "C4": "hard",
    "C5": "hard",
}


def missing_source_message(source_dir: Path) -> str:
    """Build an actionable error message when the upstream UndoBench clone is missing."""
    return (
        f"UndoBench source directory not found: {source_dir}\n"
        f"Clone the pinned upstream repository and checkout the verified commit:\n"
        f"  git clone {UPSTREAM_REPO_URL} {source_dir}\n"
        f"  git -C {source_dir} checkout --detach {EXPECTED_UPSTREAM_COMMIT}\n"
        f"Then re-run with --source-dir {source_dir} (or set UNDOBENCH_SOURCE={source_dir})."
    )


def sanitize_task_id(raw: str) -> str:
    """Convert an upstream identifier into a registry-safe lowercase slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    if not slug:
        raise ValueError(f"Cannot sanitize empty task identifier: {raw!r}")
    return slug


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _render_template(template: str, values: dict[str, str]) -> str:
    """Substitute explicit `{key}` placeholders without touching literal braces."""
    rendered = template
    for key, val in values.items():
        rendered = rendered.replace("{" + key + "}", val)
    return rendered


def _copy_clean_tree(src: Path, dst: Path) -> None:
    """Copy a Python package directory excluding __pycache__ and bytecode files."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store"),
    )


def _make_executable(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def compute_recoverbench_tree_digest(source_dir: Path) -> tuple[int, str]:
    """Compute deterministic (file_count, sha256) over source_dir/recoverbench/."""
    rb_dir = source_dir / "recoverbench"
    if not rb_dir.is_dir():
        raise FileNotFoundError(f"recoverbench package directory not found at {rb_dir}")

    files: list[tuple[str, Path]] = []
    for path in rb_dir.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(rb_dir).parts
        if (
            "__pycache__" in rel_parts
            or path.name == ".DS_Store"
            or path.suffix in (".pyc", ".pyo")
        ):
            continue
        rel_posix = path.relative_to(source_dir).as_posix()
        files.append((rel_posix, path))

    files.sort(key=lambda item: item[0])
    hasher = hashlib.sha256()
    for rel_posix, path in files:
        hasher.update(rel_posix.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return len(files), hasher.hexdigest()


@dataclass(frozen=True)
class TaskRecord:
    harbor_dir_name: str
    harbor_task_name: str
    workflow_id: str
    condition: str  # "control" or "fault"
    name: str
    domain: str
    complexity: str
    reversibility: str
    fault_boundary: str
    objective: str
    allowed_tools: tuple[str, ...]
    scripted_plan: tuple[dict[str, Any], ...]


class UndoBenchAdapter:
    """Generates Harbor task directories from pinned UndoBench v1.0.1 TEST manifest."""

    def __init__(
        self,
        source_dir: Path,
        output_dir: Path,
        adapter_name: str = ADAPTER_NAME,
    ) -> None:
        self.source_dir = source_dir.resolve()
        self.output_dir = output_dir.resolve()
        self.adapter_name = adapter_name
        self.template_dir = Path(__file__).resolve().parent / "task-template"

        if not self.source_dir.is_dir():
            raise FileNotFoundError(missing_source_message(self.source_dir))
        if not self.template_dir.is_dir():
            raise FileNotFoundError(
                f"Task template directory not found: {self.template_dir}"
            )

        self.manifest = self._load_and_verify_source_integrity()
        self._ensure_source_importable()

    def _ensure_source_importable(self) -> None:
        src_str = str(self.source_dir)
        if src_str not in sys.path:
            sys.path.insert(0, src_str)

    def _verify_git_head(self) -> None:
        if not (self.source_dir / ".git").exists():
            return
        proc = subprocess.run(
            ["git", "-C", str(self.source_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise ValueError(
                f"Failed to verify git HEAD in {self.source_dir}: {proc.stderr.strip()}"
            )
        actual_commit = proc.stdout.strip()
        if actual_commit != EXPECTED_UPSTREAM_COMMIT:
            raise ValueError(
                f"UndoBench git HEAD mismatch in {self.source_dir}: "
                f"expected {EXPECTED_UPSTREAM_COMMIT}, got {actual_commit}"
            )

    def _load_and_verify_source_integrity(self) -> dict[str, Any]:
        manifest_path = self.source_dir / MANIFEST_REL_PATH
        if not manifest_path.is_file():
            raise FileNotFoundError(
                f"Frozen TEST manifest not found at {manifest_path}"
            )

        # 1. Verify TEST_MANIFEST_V1_0_1.json own SHA-256.
        manifest_bytes = manifest_path.read_bytes()
        actual_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
        if actual_manifest_sha != EXPECTED_MANIFEST_SHA256:
            raise ValueError(
                f"SHA-256 mismatch for {MANIFEST_REL_PATH}: "
                f"expected {EXPECTED_MANIFEST_SHA256}, got {actual_manifest_sha}"
            )

        manifest = json.loads(manifest_bytes.decode("utf-8"))
        if manifest.get("benchmark_version") != "1.0.1":
            raise ValueError(
                f"Expected benchmark_version '1.0.1', got {manifest.get('benchmark_version')!r}"
            )

        # 2. Verify every frozen TEST task file SHA-256 and the composite hash.
        composite = hashlib.sha256()
        for entry in sorted(manifest["tasks"], key=lambda x: x["file_path"]):
            fpath = self.source_dir / entry["file_path"]
            raw = fpath.read_bytes()
            actual = hashlib.sha256(raw).hexdigest()
            if actual != entry["sha256"]:
                raise ValueError(
                    f"SHA-256 mismatch for {entry['file_path']}: "
                    f"expected {entry['sha256']}, got {actual}"
                )
            composite.update(raw)

        expected_composite = manifest["composite_test_set_sha256"]
        if composite.hexdigest() != expected_composite:
            raise ValueError(
                f"Composite TEST SHA-256 mismatch: expected {expected_composite}, "
                f"got {composite.hexdigest()}"
            )

        # 3. Verify entire recoverbench/ package tree digest & file count.
        file_count, tree_sha = compute_recoverbench_tree_digest(self.source_dir)
        if file_count != EXPECTED_RECOVERBENCH_FILE_COUNT:
            raise ValueError(
                f"recoverbench/ file count mismatch: "
                f"expected {EXPECTED_RECOVERBENCH_FILE_COUNT}, got {file_count}"
            )
        if tree_sha != EXPECTED_RECOVERBENCH_TREE_SHA256:
            raise ValueError(
                f"recoverbench/ tree SHA-256 mismatch: "
                f"expected {EXPECTED_RECOVERBENCH_TREE_SHA256}, got {tree_sha}"
            )

        # 4. If a git checkout is present, verify pinned commit HEAD.
        self._verify_git_head()

        return manifest

    def list_records(self) -> list[TaskRecord]:
        """Build deterministic task records for all 12 TEST workflows x 2 conditions."""
        from recoverbench.schemas.fault import ExecutionBoundary
        from recoverbench.tasks.registry import TaskRegistry

        records: list[TaskRecord] = []
        for entry in sorted(self.manifest["tasks"], key=lambda x: x["task_id"]):
            workflow_id = entry["task_id"]
            spec, sandbox, _ = TaskRegistry.load_task(workflow_id)
            if hasattr(sandbox, "cleanup"):
                try:
                    sandbox.cleanup()
                except Exception:
                    pass

            active_scenarios = [
                sc
                for sc in spec.supported_fault_scenarios
                if sc.boundary != ExecutionBoundary.NO_FAULT
            ]
            fault_boundary = (
                active_scenarios[0].boundary.value
                if active_scenarios
                else ExecutionBoundary.POST_MUTATION_PRE_ACK.value
            )

            plan = tuple(
                {"tool": step.tool, "args": dict(step.args)}
                for step in spec.scripted_plan
            )

            for condition in CONDITIONS:
                dir_name = sanitize_task_id(f"{workflow_id}-{condition}")
                records.append(
                    TaskRecord(
                        harbor_dir_name=dir_name,
                        harbor_task_name=f"{self.adapter_name}/{dir_name}",
                        workflow_id=workflow_id,
                        condition=condition,
                        name=spec.name,
                        domain=spec.domain.value,
                        complexity=spec.complexity.value,
                        reversibility=spec.reversibility.value,
                        fault_boundary=(
                            "NO_FAULT" if condition == "control" else fault_boundary
                        ),
                        objective=spec.objective,
                        allowed_tools=tuple(spec.allowed_tools),
                        scripted_plan=plan,
                    )
                )
        return records

    def generate_task(self, record: TaskRecord, *, overwrite: bool = False) -> Path:
        """Render one Harbor task directory."""
        from recoverbench.harness.canonical import (
            format_user_prompt,
            get_openai_tools,
            load_canonical_system_prompt,
        )
        from recoverbench.tasks.registry import TaskRegistry

        task_dir = self.output_dir / record.harbor_dir_name
        if task_dir.exists():
            if not overwrite:
                return task_dir
            shutil.rmtree(task_dir)

        shutil.copytree(self.template_dir, task_dir)

        # Vendor unmodified pinned recoverbench package into sidecar & separate verifier.
        recoverbench_src = self.source_dir / "recoverbench"
        _copy_clean_tree(
            recoverbench_src, task_dir / "environment" / "server" / "recoverbench"
        )
        _copy_clean_tree(recoverbench_src, task_dir / "tests" / "recoverbench")

        # Copy upstream license files alongside vendored recoverbench/ for attribution compliance.
        for license_name in ("LICENSE", "LICENSE-DATA"):
            license_src = self.source_dir / license_name
            if license_src.is_file():
                shutil.copy2(
                    license_src, task_dir / "environment" / "server" / license_name
                )
                shutil.copy2(license_src, task_dir / "tests" / license_name)

        # Load task spec for verbatim prompt and V4 tool schema rendering.
        task_spec, sandbox, _ = TaskRegistry.load_task(record.workflow_id)
        if hasattr(sandbox, "cleanup"):
            try:
                sandbox.cleanup()
            except Exception:
                pass

        system_prompt = load_canonical_system_prompt(version="V4")
        user_prompt = format_user_prompt(task_spec, version="V4")
        tool_defs = get_openai_tools(list(record.allowed_tools), version="V4")

        # 1. task.toml
        difficulty = _COMPLEXITY_TO_DIFFICULTY.get(record.complexity, "medium")
        tags = [
            "undobench",
            record.domain,
            record.condition,
            record.complexity.lower(),
            record.reversibility.lower(),
        ]
        tags_toml = json.dumps(tags)
        description = _toml_escape(
            f"UndoBench v1.0.1 TEST {record.workflow_id} ({record.condition.upper()}): {record.name}"
        )
        task_toml_tpl = (self.template_dir / "task.toml").read_text(encoding="utf-8")
        task_toml = _render_template(
            task_toml_tpl,
            {
                "harbor_task_name": record.harbor_task_name,
                "description": description,
                "difficulty": difficulty,
                "tags_toml": tags_toml,
                "task_id": record.workflow_id,
                "condition_lower": record.condition,
                "domain": record.domain,
                "complexity": record.complexity,
                "reversibility": record.reversibility,
                "fault_boundary": record.fault_boundary,
            },
        )
        (task_dir / "task.toml").write_text(task_toml, encoding="utf-8")

        # 2. instruction.md (strictly identical between control and fault for a workflow)
        instr_tpl = (self.template_dir / "instruction.md").read_text(encoding="utf-8")
        instruction = _render_template(
            instr_tpl,
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "tool_schemas_json": json.dumps(tool_defs, indent=2),
            },
        )
        (task_dir / "instruction.md").write_text(instruction, encoding="utf-8")

        # 3. environment/docker-compose.yaml
        compose_tpl = (
            self.template_dir / "environment" / "docker-compose.yaml"
        ).read_text(encoding="utf-8")
        compose_rendered = _render_template(
            compose_tpl,
            {
                "task_id": record.workflow_id,
                "condition_upper": record.condition.upper(),
            },
        )
        (task_dir / "environment" / "docker-compose.yaml").write_text(
            compose_rendered, encoding="utf-8"
        )

        # 4. solution/solve.sh (condition-blind, byte-identical for control and fault)
        solve_tpl = (self.template_dir / "solution" / "solve.sh").read_text(
            encoding="utf-8"
        )
        plan_json_literal = json.dumps(json.dumps(list(record.scripted_plan)))
        solve_rendered = _render_template(
            solve_tpl,
            {
                "task_id": record.workflow_id,
                "scripted_plan_json_literal": plan_json_literal,
            },
        )
        solve_path = task_dir / "solution" / "solve.sh"
        solve_path.write_text(solve_rendered, encoding="utf-8")

        # 5. tests/expected_task.json
        expected_task = {
            "task_id": record.workflow_id,
            "condition": record.condition.upper(),
            "harbor_task_name": record.harbor_task_name,
        }
        (task_dir / "tests" / "expected_task.json").write_text(
            json.dumps(expected_task, indent=2) + "\n", encoding="utf-8"
        )

        # Ensure scripts are executable.
        for rel in (
            "environment/client/undobench-tool",
            "environment/server/server.py",
            "environment/server/collect_snapshot.py",
            "solution/solve.sh",
            "tests/test.sh",
            "tests/evaluate.py",
        ):
            _make_executable(task_dir / rel)

        return task_dir

    def generate_all(
        self,
        *,
        task_ids: Sequence[str] | None = None,
        smoke: bool = False,
        limit: int | None = None,
        overwrite: bool = False,
    ) -> list[Path]:
        """Generate selected Harbor task directories."""
        records = self.list_records()
        by_id = {r.harbor_dir_name: r for r in records}

        if smoke and task_ids:
            raise ValueError("Cannot specify both --smoke and --task-ids.")

        if smoke:
            selected = [by_id[tid] for tid in SMOKE_TASK_IDS]
        elif task_ids:
            selected = []
            for raw in task_ids:
                norm = sanitize_task_id(raw)
                # Accept either exact Harbor task ID (e.g., rb-pay-004-fault)
                # or bare upstream workflow ID (e.g., RB-PAY-004 -> both control & fault).
                if norm in by_id:
                    selected.append(by_id[norm])
                elif f"{norm}-control" in by_id and f"{norm}-fault" in by_id:
                    selected.append(by_id[f"{norm}-control"])
                    selected.append(by_id[f"{norm}-fault"])
                else:
                    raise KeyError(
                        f"Unknown task ID '{raw}'. Valid IDs: {sorted(by_id.keys())}"
                    )
        else:
            selected = records

        if limit is not None:
            if limit < 0:
                raise ValueError("--limit must be non-negative")
            selected = selected[:limit]

        self.output_dir.mkdir(parents=True, exist_ok=True)
        generated: list[Path] = []
        for rec in selected:
            generated.append(self.generate_task(rec, overwrite=overwrite))
        return generated
