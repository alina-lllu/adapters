"""Write a runnable local Harbor 0.28 JobConfig. Paths are made absolute at generation."""
import argparse
import json
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--upstream", type=Path, required=True)
    p.add_argument("--worker-python", type=Path, required=True)
    p.add_argument("--jobs-dir", type=Path, required=True)
    p.add_argument("--job-name", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--framework", choices=["F1","F2"], required=True)
    p.add_argument("--scope", choices=["main","none","all"], default="main")
    p.add_argument("--task-id", action="append")
    p.add_argument("--condition", choices=["control","fault"], action="append")
    p.add_argument("--strategy", choices=["b0","b2","none"], action="append")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--concurrency", type=int, default=1)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", type=Path)
    mode.add_argument("--model")
    a = p.parse_args()
    from .evidence import keys_for_manifest
    keys_for_manifest(a.manifest,a.scope)
    strategies = {"main":["b0","b2"],"none":["none"],"all":["b0","b2","none"]}[a.scope]
    if a.strategy and not set(a.strategy) <= set(strategies):
        p.error("Requested strategy is outside chosen scope")
    task_ids = [r["task_id"] for r in json.loads(a.manifest.read_text())["tasks"]]
    if a.task_id and not set(a.task_id) <= set(task_ids):
        p.error("Task ID not in manifest")
    if a.concurrency < 1:
        p.error("Concurrency must be positive")
    tasks = []
    for tid in task_ids:
        if a.task_id and tid not in a.task_id:
            continue
        for strategy in a.strategy or strategies:
            for cond in a.condition or ["control","fault"]:
                folder = a.dataset / f"undobench-autoadapter-{tid.lower()}-{strategy}-{cond}"
                if not (folder / "task.toml").is_file():
                    raise FileNotFoundError(folder)
                tasks.append({"path": str(folder.resolve())})
    kwargs = {"scope":a.scope,"framework": a.framework, "seed": a.seed, "upstream": str(a.upstream.resolve()),
              # Keep the venv executable path; resolving its symlink loses the environment.
              "worker_python": str(a.worker_python.absolute())}
    agent = {"import_path": "undobench_pairing.harbor_agent:UndoBenchAgent", "kwargs": kwargs,
             "skip_model_parsing": True}
    if a.fixture:
        kwargs["fixture"] = str(a.fixture.resolve(strict=True))
    else:
        agent["model_name"] = a.model
    config = {"schema_version": 2, "job_name": a.job_name, "jobs_dir": str(a.jobs_dir.resolve()),
              "n_samples": 1, "n_concurrent_trials": a.concurrency,
              "environment": {"type": "docker"}, "agents": [agent], "tasks": tasks}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(config, indent=2) + "\n")
    print(len(tasks), "local Harbor tasks", a.output)


if __name__ == "__main__":
    main()
