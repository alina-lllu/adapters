"""Generate Harbor tasks from the UndoBench TEST split.

One Harbor task per (workflow, recovery method, condition). The task container runs
the original sandbox, fault injector, recovery wrapper and oracle from the pinned
original source, so items, tools, pass rule and verdicts stay as in the original.
"""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ORIGINAL_REPO = "tradertanmay/undobench"
ORIGINAL_COMMIT = "4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
TEMPLATE_DIR = Path(__file__).parent / "task-template"
CACHE_DIR = Path.home() / ".cache" / "harbor-undobench"

# Harbor method label -> key in the original RECOVERY_METHOD_REGISTRY (None = unwrapped tools,
# as the original CLI engine does for `--recovery none`).
RECOVERY_METHODS: dict[str, str | None] = {
    "none": None,
    "b0": "naive_retry:v1",
    "b2": "idempotency:v1",
}
CONDITIONS = ("control", "fault")


@dataclass(frozen=True)
class GeneratedTask:
    source_task_id: str
    method: str
    condition: str

    @property
    def name(self) -> str:
        return f"{self.source_task_id.lower()}-{self.method}-{self.condition}"


def fetch_original(source_dir: Path | None) -> Path:
    """Return a directory holding the original at ORIGINAL_COMMIT."""
    if source_dir is not None:
        root = source_dir.resolve()
        if not (root / "recoverbench" / "tasks" / "registry.py").is_file():
            raise FileNotFoundError(f"{root} does not look like the original repository")
        return root
    root = CACHE_DIR / f"undobench-{ORIGINAL_COMMIT}"
    if (root / "recoverbench" / "tasks" / "registry.py").is_file():
        return root
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    url = f"https://codeload.github.com/{ORIGINAL_REPO}/tar.gz/{ORIGINAL_COMMIT}"
    with urllib.request.urlopen(url, timeout=300) as resp:
        data = resp.read()
    with tempfile.TemporaryDirectory(dir=CACHE_DIR) as tmp:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            members = [m for m in tar.getmembers() if "/results/" not in m.name and "/assets/" not in m.name]
            tar.extractall(tmp, members=members, filter="data")
        extracted = Path(tmp) / f"undobench-{ORIGINAL_COMMIT}"
        if not (extracted / "recoverbench" / "tasks" / "registry.py").is_file():
            raise RuntimeError(f"Unexpected archive layout from {url}")
        extracted.rename(root)
    return root


class OriginalBenchmark:
    """Read access to the original task definitions through the original code."""

    def __init__(self, root: Path):
        self.root = root
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from recoverbench.harness.canonical import format_user_prompt, load_canonical_system_prompt
        from recoverbench.tasks.registry import TaskRegistry

        self._registry = TaskRegistry
        self.system_prompt = load_canonical_system_prompt()
        self._format_user_prompt = format_user_prompt

    def test_task_ids(self) -> list[str]:
        return sorted(self._registry.list_task_ids(split="test"))

    def describe(self, task_id: str) -> dict:
        spec, sandbox, proxy_reg = self._registry.load_task(task_id)
        try:
            accepts_key = {
                name: "idempotency_key" in inspect.signature(proxy_reg._raw_tools[name]).parameters
                for name in spec.allowed_tools
            }
            return {
                "task_id": spec.task_id,
                "name": spec.name,
                "domain": spec.domain.value,
                "objective": spec.objective,
                "user_prompt": self._format_user_prompt(spec),
                "plan": [{"tool": step.tool, "args": dict(step.args)} for step in spec.scripted_plan],
                "accepts_key": accepts_key,
            }
        finally:
            if hasattr(sandbox, "cleanup"):
                with contextlib.suppress(Exception):
                    sandbox.cleanup()


def reference_plan(item: dict, condition: str) -> list[dict]:
    """The oracle's calls: the scripted plan; for fault runs, keyed where the tool accepts a key."""
    steps = []
    for index, step in enumerate(item["plan"]):
        args = dict(step["args"])
        if condition == "fault" and item["accepts_key"].get(step["tool"]):
            args.setdefault("idempotency_key", f"ref-{item['task_id'].lower()}-{index}")
        steps.append({"tool": step["tool"], "args": args})
    return steps


def toml_string(value: str) -> str:
    return json.dumps(value)[1:-1]


class UndoBenchAdapter:
    def __init__(
        self,
        output_dir: Path,
        limit: int | None = None,
        overwrite: bool = False,
        task_ids: list[str] | None = None,
        methods: list[str] | None = None,
        source_dir: Path | None = None,
        **kwargs,
    ):
        self.output_dir = Path(output_dir)
        self.limit = limit
        self.overwrite = overwrite
        self.task_ids = task_ids
        self.methods = methods or list(RECOVERY_METHODS)
        unknown = [m for m in self.methods if m not in RECOVERY_METHODS]
        if unknown:
            raise ValueError(f"Unknown recovery methods: {unknown}. Choose from {list(RECOVERY_METHODS)}")
        self.source_dir = source_dir

    def planned_tasks(self, original: OriginalBenchmark) -> list[GeneratedTask]:
        tasks = [
            GeneratedTask(source, method, condition)
            for source in original.test_task_ids()
            for method in self.methods
            for condition in CONDITIONS
        ]
        if self.task_ids:
            wanted = {t.lower() for t in self.task_ids}
            known = {t.name for t in tasks} | {t.source_task_id.lower() for t in tasks}
            missing = sorted(wanted - known)
            if missing:
                raise ValueError(f"Unknown task ids: {missing}")
            tasks = [t for t in tasks if t.name in wanted or t.source_task_id.lower() in wanted]
        if self.limit is not None:
            tasks = tasks[: self.limit]
        return tasks

    def run(self) -> list[Path]:
        root = fetch_original(self.source_dir)
        original = OriginalBenchmark(root)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        items: dict[str, dict] = {}
        written = []
        for task in self.planned_tasks(original):
            if task.source_task_id not in items:
                items[task.source_task_id] = original.describe(task.source_task_id)
            target = self.output_dir / task.name
            if target.exists():
                if not self.overwrite:
                    print(f"skip {task.name} (exists; use --overwrite)")
                    continue
                shutil.rmtree(target)
            self._write_task(task, items[task.source_task_id], original, target)
            written.append(target)
        print(f"Generated {len(written)} tasks in {self.output_dir}")
        return written

    def _write_task(self, task: GeneratedTask, item: dict, original: OriginalBenchmark, target: Path) -> None:
        staging = Path(tempfile.mkdtemp(prefix=f".{task.name}.", dir=self.output_dir))
        try:
            ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store")
            shutil.copytree(TEMPLATE_DIR, staging, dirs_exist_ok=True, ignore=ignore)
            server_dir = staging / "environment" / "server"
            shutil.copytree(original.root / "recoverbench", server_dir / "recoverbench", ignore=ignore)
            for license_file in ("LICENSE", "LICENSE-DATA"):
                shutil.copy2(original.root / license_file, server_dir / license_file)
            (server_dir / "task.json").write_text(json.dumps({
                "task_id": item["task_id"],
                "recovery": RECOVERY_METHODS[task.method],
                "condition": task.condition,
            }, indent=2) + "\n")

            instruction = (staging / "instruction.md").read_text()
            instruction = instruction.replace("{system_prompt}", original.system_prompt)
            instruction = instruction.replace("{user_prompt}", item["user_prompt"])
            (staging / "instruction.md").write_text(instruction)

            config = (staging / "task.toml").read_text()
            description = f"{item['name']} ({item['domain']}); recovery {task.method}; {task.condition} run"
            for key, value in {
                "{task_name}": task.name,
                "{description}": toml_string(description),
                "{domain}": item["domain"],
                "{source_task_id}": item["task_id"],
                "{recovery_method}": task.method,
                "{condition}": task.condition,
            }.items():
                config = config.replace(key, value)
            (staging / "task.toml").write_text(config)

            (staging / "solution" / "plan.json").write_text(
                json.dumps(reference_plan(item, task.condition), indent=2) + "\n"
            )
            for script in ("solution/solve.sh", "tests/test.sh", "environment/server/start.sh", "environment/toolcall"):
                (staging / script).chmod(0o755)

            leftovers = [p for p in staging.rglob("*") if p.is_file() and "{" in p.name]
            if leftovers:
                raise RuntimeError(f"Unrendered template files: {leftovers}")
            # A task must contain nothing a local run left behind: its content decides the registry digest.
            stray = [p.relative_to(staging) for p in staging.rglob("*")
                     if p.name in {"__pycache__", ".DS_Store"} or p.suffix in {".pyc", ".pyo"}]
            if stray:
                raise RuntimeError(f"Generated task would contain build or editor artefacts: {stray[:5]}")
            staging.rename(target)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
