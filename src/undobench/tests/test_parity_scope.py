"""Verify the public scope configurations with Harbor's local dataset resolver."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import yaml
from harbor.models.job.config import JobConfig
from undobench.adapter import UndoBenchAdapter

ADAPTER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADAPTER / "parity"))
from compare_runs import TEST_WORKFLOWS


class ScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_scopes_partition_the_generated_dataset(self):
        with TemporaryDirectory() as tmp:
            dataset = Path(tmp)
            upstream = SimpleNamespace(test_task_ids=lambda: sorted(TEST_WORKFLOWS))

            def plan(methods=None):
                return {t.name for t in UndoBenchAdapter(dataset, methods=methods).planned_tasks(upstream)}

            full, paper, none = plan(), plan(["b0", "b2"]), plan(["none"])
            self.assertEqual((len(full), len(paper), len(none)), (72, 48, 24))
            self.assertFalse(paper & none)
            self.assertEqual(paper | none, full)
            for name in full:
                root = dataset / name
                (root / "environment").mkdir(parents=True)
                (root / "tests").mkdir()
                (root / "tests/test.sh").touch()
                (root / "instruction.md").touch()
                (root / "task.toml").write_text(f'version = "1.0"\n[task]\nname = "undobench/{name}"\n')

            async def resolved(file, cwd):
                job = JobConfig.model_validate(yaml.safe_load((ADAPTER / file).read_text()))
                [source] = job.datasets
                self.assertEqual((cwd / source.path).resolve(), ADAPTER.parents[1] / "datasets/undobench")
                source.path = dataset
                return {cfg.path.name for cfg in await source.get_task_configs()}

            self.assertEqual(await resolved("run_undobench.yaml", ADAPTER.parents[1]), full)
            for framework in ("", "_f2"):
                self.assertEqual(await resolved(f"run_undobench_parity{framework}.yaml", ADAPTER), paper)
                self.assertEqual(await resolved(f"run_undobench_parity{framework}_none.yaml", ADAPTER), none)


if __name__ == "__main__":
    unittest.main()
