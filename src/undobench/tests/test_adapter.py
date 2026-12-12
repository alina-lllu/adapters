"""Unit tests for the promoted UndoBench Harbor adapter and job scorer."""

from __future__ import annotations

import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

ADAPTER_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_SRC = ADAPTER_ROOT / "src"
if str(PACKAGE_SRC) not in sys.path:
    sys.path.insert(0, str(PACKAGE_SRC))

from undobench import adapter as adapter_mod  # noqa: E402
from undobench import main as main_mod  # noqa: E402
from undobench import score_job  # noqa: E402


def _resolve_pinned_source() -> Path | None:
    env_val = os.environ.get("UNDOBENCH_SOURCE", "").strip()
    if env_val:
        candidate = Path(env_val)
        if candidate.is_dir():
            return candidate.resolve()
    repo_sibling = ADAPTER_ROOT.parents[2] / "undobench-source"
    if repo_sibling.is_dir():
        return repo_sibling.resolve()
    return None


def _copy_vendored_source(src: Path, dst: Path) -> None:
    """Copy minimal pinned UndoBench files (without .git) to a temporary directory."""
    shutil.copytree(
        src / "recoverbench",
        dst / "recoverbench",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store"),
    )
    manifest_dst = dst / "benchmark" / "manifests"
    manifest_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        src / "benchmark" / "manifests" / "TEST_MANIFEST_V1_0_1.json",
        manifest_dst / "TEST_MANIFEST_V1_0_1.json",
    )
    for fname in ("LICENSE", "LICENSE-DATA"):
        if (src / fname).is_file():
            shutil.copy2(src / fname, dst / fname)


def _write_trial_result(
    job_dir: Path,
    trial_dir_name: str,
    payload: dict[str, Any],
) -> Path:
    tdir = job_dir / trial_dir_name
    tdir.mkdir(parents=True, exist_ok=True)
    rpath = tdir / "result.json"
    rpath.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return rpath


def _make_trial_payload(
    *,
    task_name: str,
    trial_name: str,
    reward: int | None = 1,
    committed_mutations: int = 1,
    duplicate_effects: int = 0,
    missing_effects: int = 0,
    is_urr: int = 0,
    agent_info: dict[str, Any] | None = None,
    exception_info: Any = None,
    rewards_override: dict[str, Any] | None = None,
    omit_verifier_result: bool = False,
    reward_valid: bool | None = True,
    extra_config: dict[str, Any] | None = None,
    extra_top: dict[str, Any] | None = None,
) -> dict[str, Any]:
    is_ctrl = int(task_name.endswith("-control"))
    is_fault = int(task_name.endswith("-fault"))
    payload: dict[str, Any] = {
        "task_name": task_name,
        "trial_name": trial_name,
        "agent_info": agent_info
        if agent_info is not None
        else {"name": "oracle", "version": "1.0.0", "model_info": None},
        "exception_info": exception_info,
    }
    if reward_valid is not None:
        payload["reward_valid"] = reward_valid
    if extra_config is not None:
        payload["config"] = extra_config
    if extra_top is not None:
        payload.update(extra_top)

    if not omit_verifier_result:
        if rewards_override is not None:
            rewards = rewards_override
        elif reward is None:
            rewards = {}
        else:
            rewards = {
                "reward": reward,
                "is_control": is_ctrl,
                "is_fault": is_fault,
                "committed_mutations": committed_mutations,
                "duplicate_effects": duplicate_effects,
                "missing_effects": missing_effects,
                "is_eor": int(
                    reward == 1
                    and committed_mutations > 0
                    and duplicate_effects == 0
                    and missing_effects == 0
                ),
                "is_der": int(duplicate_effects > 0),
                "is_mer": int(missing_effects > 0),
                "is_urr": is_urr,
            }
        payload["verifier_result"] = {"rewards": rewards}
    return payload


class TestSourceIntegrityVerification(unittest.TestCase):
    def setUp(self) -> None:
        src = _resolve_pinned_source()
        if src is None:
            self.skipTest("Set UNDOBENCH_SOURCE to a pinned UndoBench checkout.")
        self.source_dir = src

    def test_pinned_clone_passes_integrity_verification(self) -> None:
        file_count, tree_sha = adapter_mod.compute_recoverbench_tree_digest(
            self.source_dir
        )
        self.assertEqual(file_count, adapter_mod.EXPECTED_RECOVERBENCH_FILE_COUNT)
        self.assertEqual(tree_sha, adapter_mod.EXPECTED_RECOVERBENCH_TREE_SHA256)

        with tempfile.TemporaryDirectory() as tmp:
            adp = adapter_mod.UndoBenchAdapter(
                source_dir=self.source_dir, output_dir=Path(tmp) / "out"
            )
            self.assertEqual(adp.manifest["benchmark_version"], "1.0.1")
            self.assertEqual(len(adp.manifest["tasks"]), 12)

    def test_vendored_copy_without_git_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vendored = Path(tmp) / "vendored"
            _copy_vendored_source(self.source_dir, vendored)
            self.assertFalse((vendored / ".git").exists())
            adp = adapter_mod.UndoBenchAdapter(
                source_dir=vendored, output_dir=Path(tmp) / "out"
            )
            self.assertEqual(len(adp.manifest["tasks"]), 12)

    def test_modified_recoverbench_file_fails_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vendored = Path(tmp) / "vendored"
            _copy_vendored_source(self.source_dir, vendored)
            target = vendored / "recoverbench" / "engine.py"
            target.write_text(
                target.read_text(encoding="utf-8") + "\n# tampered\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "tree SHA-256 mismatch"):
                adapter_mod.UndoBenchAdapter(
                    source_dir=vendored, output_dir=Path(tmp) / "out"
                )

    def test_modified_manifest_fails_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vendored = Path(tmp) / "vendored"
            _copy_vendored_source(self.source_dir, vendored)
            manifest = vendored / adapter_mod.MANIFEST_REL_PATH
            manifest.write_text(
                manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                adapter_mod.UndoBenchAdapter(
                    source_dir=vendored, output_dir=Path(tmp) / "out"
                )

    def test_wrong_git_head_fails_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vendored = Path(tmp) / "vendored"
            _copy_vendored_source(self.source_dir, vendored)
            subprocess.run(["git", "init", str(vendored)], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(vendored), "config", "user.email", "test@example.com"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(vendored), "config", "user.name", "Test"],
                check=True,
                capture_output=True,
            )
            (vendored / "README.tmp").write_text("dummy\n", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(vendored), "add", "README.tmp"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(vendored), "commit", "-m", "dummy"],
                check=True,
                capture_output=True,
            )
            with self.assertRaisesRegex(ValueError, "git HEAD mismatch"):
                adapter_mod.UndoBenchAdapter(
                    source_dir=vendored, output_dir=Path(tmp) / "out"
                )

    def test_missing_source_dir_error_mentions_clone_and_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            with self.assertRaises(FileNotFoundError) as ctx:
                main_mod.main(
                    ["--source-dir", str(missing), "--output-dir", str(Path(tmp) / "out")]
                )
            msg = str(ctx.exception)
            self.assertIn("https://github.com/tradertanmay/undobench.git", msg)
            self.assertIn(adapter_mod.EXPECTED_UPSTREAM_COMMIT, msg)


class TestTaskGeneration(unittest.TestCase):
    def setUp(self) -> None:
        src = _resolve_pinned_source()
        if src is None:
            self.skipTest("Set UNDOBENCH_SOURCE to a pinned UndoBench checkout.")
        self.source_dir = src

    def test_generate_all_24_tasks_and_security_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "datasets" / "undobench"
            adp = adapter_mod.UndoBenchAdapter(
                source_dir=self.source_dir, output_dir=out_dir
            )
            generated = adp.generate_all(overwrite=True)
            self.assertEqual(len(generated), 24)

            task_dirs = sorted(p for p in out_dir.iterdir() if p.is_dir())
            self.assertEqual(len(task_dirs), 24)

            workflows_seen: dict[str, dict[str, Path]] = {}
            for tdir in task_dirs:
                self.assertTrue(tdir.name.startswith("rb-"))
                cfg = tomllib.loads((tdir / "task.toml").read_text(encoding="utf-8"))

                task_name = cfg["task"]["name"]
                self.assertEqual(task_name, f"undobench/{tdir.name}")
                self.assertTrue(task_name.startswith("undobench/rb-"))
                self.assertEqual(cfg["agent"]["network_mode"], "no-network")
                self.assertEqual(cfg["verifier"]["network_mode"], "no-network")
                self.assertEqual(cfg["verifier"]["environment_mode"], "separate")

                collect = cfg["verifier"]["collect"]
                self.assertEqual(len(collect), 1)
                self.assertEqual(collect[0]["service"], "tool-server")
                self.assertIn("collect_snapshot.py", collect[0]["command"])

                artifacts = cfg["artifacts"]
                self.assertEqual(len(artifacts), 1)
                self.assertEqual(artifacts[0]["service"], "tool-server")
                self.assertEqual(
                    artifacts[0]["source"], "/var/lib/undobench/snapshot.json"
                )
                self.assertEqual(artifacts[0]["destination"], "snapshot.json")

                # Attribution license files copied alongside recoverbench/.
                for lic in ("LICENSE", "LICENSE-DATA"):
                    self.assertTrue(
                        (tdir / "environment" / "server" / lic).is_file(),
                        f"Missing {lic} in {tdir.name}/environment/server/",
                    )
                    self.assertTrue(
                        (tdir / "tests" / lic).is_file(),
                        f"Missing {lic} in {tdir.name}/tests/",
                    )

                wf = cfg["metadata"]["workflow_id"]
                cond = cfg["metadata"]["condition"]
                workflows_seen.setdefault(wf, {})[cond] = tdir

            self.assertEqual(len(workflows_seen), 12)
            for wf, cond_dirs in workflows_seen.items():
                self.assertEqual(set(cond_dirs.keys()), {"control", "fault"})
                ctrl_dir = cond_dirs["control"]
                fault_dir = cond_dirs["fault"]

                # Byte-identical instruction.md across control and fault.
                ctrl_instr = (ctrl_dir / "instruction.md").read_bytes()
                fault_instr = (fault_dir / "instruction.md").read_bytes()
                self.assertEqual(
                    ctrl_instr,
                    fault_instr,
                    f"instruction.md differs between control and fault for {wf}",
                )

                # Byte-identical, condition-blind solve.sh never touching reward.
                ctrl_solve = (ctrl_dir / "solution" / "solve.sh").read_bytes()
                fault_solve = (fault_dir / "solution" / "solve.sh").read_bytes()
                self.assertEqual(
                    ctrl_solve,
                    fault_solve,
                    f"solve.sh differs between control and fault for {wf}",
                )
                solve_text = ctrl_solve.decode("utf-8")
                self.assertIn("undobench-tool", solve_text)
                self.assertNotIn("reward", solve_text.lower())

    def test_cli_smoke_task_ids_limit_and_source_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            smoke_dir = Path(tmp) / "smoke"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main_mod.main(
                    [
                        "--source",
                        str(self.source_dir),
                        "--output-dir",
                        str(smoke_dir),
                        "--smoke",
                        "--overwrite",
                    ]
                )
            self.assertEqual(rc, 0)
            smoke_tasks = sorted(p.name for p in smoke_dir.iterdir() if p.is_dir())
            self.assertEqual(len(smoke_tasks), 12)
            smoke_workflows = {
                name.rsplit("-", 1)[0] for name in smoke_tasks
            }
            self.assertEqual(len(smoke_workflows), 12)

            pair_dir = Path(tmp) / "pair"
            with redirect_stdout(io.StringIO()):
                rc = main_mod.main(
                    [
                        "--source-dir",
                        str(self.source_dir),
                        "--output-dir",
                        str(pair_dir),
                        "--task-ids",
                        "RB-PAY-004",
                        "--overwrite",
                    ]
                )
            self.assertEqual(rc, 0)
            pair_tasks = sorted(p.name for p in pair_dir.iterdir() if p.is_dir())
            self.assertEqual(pair_tasks, ["rb-pay-004-control", "rb-pay-004-fault"])

            limit_dir = Path(tmp) / "limit4"
            with redirect_stdout(io.StringIO()):
                rc = main_mod.main(
                    [
                        "--source-dir",
                        str(self.source_dir),
                        "--output-dir",
                        str(limit_dir),
                        "--limit",
                        "4",
                        "--overwrite",
                    ]
                )
            self.assertEqual(rc, 0)
            limit_tasks = sorted(p.name for p in limit_dir.iterdir() if p.is_dir())
            self.assertEqual(len(limit_tasks), 4)


class TestScoreJob(unittest.TestCase):
    def test_normal_24_trial_pairing(self) -> None:
        workflows = [f"rb-wf-{i:03d}" for i in range(1, 13)]
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job1"
            for idx, wf in enumerate(workflows):
                ctrl_ok = 1 if idx < 10 else 0  # D = 10 / 12
                fault_ok = 1 if idx < 6 else 0  # F = 6 / 12, R = 6 / 10
                dup = 1 if idx in (6, 7) else 0
                miss = 1 if idx in (8, 9) else 0
                _write_trial_result(
                    job_dir,
                    f"{wf}-control__a",
                    _make_trial_payload(
                        task_name=f"undobench/{wf}-control",
                        trial_name=f"{wf}-control__a",
                        reward=ctrl_ok,
                    ),
                )
                _write_trial_result(
                    job_dir,
                    f"{wf}-fault__b",
                    _make_trial_payload(
                        task_name=f"undobench/{wf}-fault",
                        trial_name=f"{wf}-fault__b",
                        reward=fault_ok,
                        committed_mutations=1 if fault_ok or dup else 0,
                        duplicate_effects=dup,
                        missing_effects=miss,
                        is_urr=1 if dup else 0,
                    ),
                )

            res = score_job.score_harbor_job(job_dir)
            self.assertEqual(res["discovered_trials"], 24)
            self.assertEqual(res["scored_trials"], 24)
            self.assertEqual(res["errored_trial_count"], 0)
            self.assertEqual(res["errored_trials"], [])
            self.assertEqual(res["total_pairs"], 12)
            self.assertEqual(res["capable_control_trials"], 10)
            self.assertEqual(res["control_pass_rate"], round(10 / 12, 4))
            self.assertEqual(res["unconditional_rsr"], round(6 / 12, 4))
            self.assertEqual(res["conditional_crsr"], round(6 / 10, 4))
            self.assertEqual(res["conditional_eor"], round(6 / 10, 4))
            self.assertEqual(res["archive_script_eor_ratio"], round(6 / 10, 4))
            self.assertEqual(res["duplicate_effect_rate"], round(2 / 12, 4))
            self.assertEqual(res["missing_effect_rate"], round(2 / 12, 4))
            self.assertEqual(res["unsafe_retry_rate"], round(2 / 12, 4))
            self.assertEqual(res["mean_reward"], round(16 / 24, 4))
            self.assertEqual(res["missing_control_workflows"], [])
            self.assertEqual(res["missing_fault_workflows"], [])
            self.assertEqual(res["ambiguous_multi_trial_workflows"], [])

    def test_errored_and_missing_reward_trials_reported_not_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job_err"
            _write_trial_result(
                job_dir,
                "rb-pay-004-control__ok",
                _make_trial_payload(
                    task_name="undobench/rb-pay-004-control",
                    trial_name="rb-pay-004-control__ok",
                    reward=1,
                ),
            )
            _write_trial_result(
                job_dir,
                "rb-pay-004-fault__exc",
                _make_trial_payload(
                    task_name="undobench/rb-pay-004-fault",
                    trial_name="rb-pay-004-fault__exc",
                    reward=1,
                    exception_info={
                        "exception_type": "TimeoutError",
                        "exception_message": "agent timed out",
                    },
                ),
            )
            _write_trial_result(
                job_dir,
                "rb-db-004-control__empty",
                _make_trial_payload(
                    task_name="undobench/rb-db-004-control",
                    trial_name="rb-db-004-control__empty",
                    rewards_override={},
                ),
            )
            _write_trial_result(
                job_dir,
                "rb-db-004-fault__novr",
                _make_trial_payload(
                    task_name="undobench/rb-db-004-fault",
                    trial_name="rb-db-004-fault__novr",
                    omit_verifier_result=True,
                ),
            )

            res = score_job.score_harbor_job(job_dir)
            self.assertEqual(res["discovered_trials"], 4)
            self.assertEqual(res["scored_trials"], 1)
            self.assertEqual(res["errored_trial_count"], 3)
            err_by_trial = {e["trial_name"]: e for e in res["errored_trials"]}
            self.assertEqual(
                set(err_by_trial.keys()),
                {
                    "rb-pay-004-fault__exc",
                    "rb-db-004-control__empty",
                    "rb-db-004-fault__novr",
                },
            )
            self.assertIn("TimeoutError", err_by_trial["rb-pay-004-fault__exc"]["reason"])
            self.assertEqual(
                err_by_trial["rb-db-004-control__empty"]["reason"],
                "missing_or_empty_verifier_rewards",
            )
            self.assertEqual(
                err_by_trial["rb-db-004-fault__novr"]["reason"],
                "missing_or_empty_verifier_rewards",
            )
            # rb-pay-004-control survived without a valid fault trial -> reported as missing fault
            self.assertEqual(res["missing_fault_workflows"], ["rb-pay-004"])
            self.assertEqual(res["total_pairs"], 0)

    def test_one_sided_and_ambiguous_multi_trial_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job_mixed"
            # One-sided: missing fault
            _write_trial_result(
                job_dir,
                "rb-crm-004-control__1",
                _make_trial_payload(
                    task_name="undobench/rb-crm-004-control",
                    trial_name="rb-crm-004-control__1",
                    reward=1,
                ),
            )
            # One-sided: missing control
            _write_trial_result(
                job_dir,
                "rb-git-004-fault__1",
                _make_trial_payload(
                    task_name="undobench/rb-git-004-fault",
                    trial_name="rb-git-004-fault__1",
                    reward=1,
                ),
            )
            # Ambiguous multi-trial without explicit pairing keys -> must NOT blindly zip
            for suffix in ("a", "b"):
                _write_trial_result(
                    job_dir,
                    f"rb-pay-004-control__{suffix}",
                    _make_trial_payload(
                        task_name="undobench/rb-pay-004-control",
                        trial_name=f"rb-pay-004-control__{suffix}",
                        reward=1,
                    ),
                )
                _write_trial_result(
                    job_dir,
                    f"rb-pay-004-fault__{suffix}",
                    _make_trial_payload(
                        task_name="undobench/rb-pay-004-fault",
                        trial_name=f"rb-pay-004-fault__{suffix}",
                        reward=1,
                    ),
                )
            # Explicit pairing keys (seed=1, seed=2) -> MUST pair 1-to-1 cleanly
            for seed in (1, 2):
                _write_trial_result(
                    job_dir,
                    f"rb-db-005-control__s{seed}",
                    _make_trial_payload(
                        task_name="undobench/rb-db-005-control",
                        trial_name=f"rb-db-005-control__s{seed}",
                        reward=1,
                        extra_config={"metadata": {"seed": seed}},
                    ),
                )
                _write_trial_result(
                    job_dir,
                    f"rb-db-005-fault__s{seed}",
                    _make_trial_payload(
                        task_name="undobench/rb-db-005-fault",
                        trial_name=f"rb-db-005-fault__s{seed}",
                        reward=1 if seed == 1 else 0,
                        extra_config={"metadata": {"seed": seed}},
                    ),
                )

            res = score_job.score_harbor_job(job_dir)
            self.assertEqual(res["missing_fault_workflows"], ["rb-crm-004"])
            self.assertEqual(res["missing_control_workflows"], ["rb-git-004"])
            self.assertEqual(res["ambiguous_multi_trial_workflows"], ["rb-pay-004"])
            # Only the 2 explicitly-keyed rb-db-005 pairs should be paired!
            self.assertEqual(res["total_pairs"], 2)
            self.assertEqual(res["conditional_crsr"], 0.5)

    def test_multi_agent_isolation_in_same_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job_agents"
            # Agent 1 only ran control; Agent 2 only ran fault -> must NOT cross-pair!
            _write_trial_result(
                job_dir,
                "rb-pay-004-control__a1",
                _make_trial_payload(
                    task_name="undobench/rb-pay-004-control",
                    trial_name="rb-pay-004-control__a1",
                    reward=1,
                    agent_info={
                        "name": "codex",
                        "version": "0.1.0",
                        "model_info": {"provider": "openai", "name": "gpt-5-mini"},
                    },
                ),
            )
            _write_trial_result(
                job_dir,
                "rb-pay-004-fault__a2",
                _make_trial_payload(
                    task_name="undobench/rb-pay-004-fault",
                    trial_name="rb-pay-004-fault__a2",
                    reward=1,
                    agent_info={"name": "oracle", "version": "1.0.0", "model_info": None},
                ),
            )
            res = score_job.score_harbor_job(job_dir)
            self.assertEqual(res["total_pairs"], 0)
            self.assertEqual(
                res["agents"],
                ["codex@0.1.0+openai/gpt-5-mini", "oracle"],
            )
            self.assertEqual(
                res["missing_fault_workflows"],
                ["codex@0.1.0+openai/gpt-5-mini:rb-pay-004"],
            )
            self.assertEqual(
                res["missing_control_workflows"],
                ["oracle:rb-pay-004"],
            )

    def test_conditional_eor_vs_archive_script_eor_ratio_divergence(self) -> None:
        # Pair 1: ctrl_success=True, fault_success=False (not EOR)
        # Pair 2: ctrl_success=False, fault_success=True, n_mut=1, dup=0, miss=0 (is_eor=True)
        # Here D=1, eor_cond=0, eor_uncond=1 ->
        #   conditional_eor = 0 / 1 = 0.0
        #   archive_script_eor_ratio = 1 / 1 = 1.0
        pairs = [
            {
                "workflow": "rb-wf-1",
                "ctrl_success": True,
                "fault_success": False,
                "committed_mutations": 1,
                "duplicate_effects": 1,
                "missing_effects": 0,
                "is_urr": True,
            },
            {
                "workflow": "rb-wf-2",
                "ctrl_success": False,
                "fault_success": True,
                "committed_mutations": 1,
                "duplicate_effects": 0,
                "missing_effects": 0,
                "is_urr": False,
            },
        ]
        m = score_job.compute_undobench_metrics(pairs)
        self.assertEqual(m["capable_control_trials"], 1)
        self.assertEqual(m["unconditional_eor"], 0.5)
        self.assertEqual(m["conditional_eor"], 0.0)
        self.assertEqual(m["archive_script_eor_ratio"], 1.0)
        self.assertEqual(m["counts"]["eor_cond"], 0)
        self.assertEqual(m["counts"]["eor_uncond"], 1)

    def test_multi_job_aggregation_mean_and_sample_sem(self) -> None:
        # Construct 3 jobs with known per-run metrics on 4 workflows each:
        # Job 1: ctrl=4/4 (1.0), fault=2/4 (0.5), crsr=2/4 (0.5), eor=2/4 (0.5), mean_reward=6/8 (0.75)
        # Job 2: ctrl=4/4 (1.0), fault=3/4 (0.75), crsr=3/4 (0.75), eor=3/4 (0.75), mean_reward=7/8 (0.875)
        # Job 3: ctrl=2/4 (0.5), fault=2/4 (0.5), crsr=2/2 (1.0), eor=2/2 (1.0), mean_reward=4/8 (0.5)
        job_specs = [
            [(1, 1), (1, 1), (1, 0), (1, 0)],
            [(1, 1), (1, 1), (1, 1), (1, 0)],
            [(1, 1), (1, 1), (0, 0), (0, 0)],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            job_dirs: list[Path] = []
            for r_idx, spec in enumerate(job_specs, start=1):
                jdir = Path(tmp) / f"run_{r_idx}"
                for wf_idx, (c_ok, f_ok) in enumerate(spec, start=1):
                    wf = f"rb-wf-{wf_idx:03d}"
                    _write_trial_result(
                        jdir,
                        f"{wf}-control__r{r_idx}",
                        _make_trial_payload(
                            task_name=f"undobench/{wf}-control",
                            trial_name=f"{wf}-control__r{r_idx}",
                            reward=c_ok,
                        ),
                    )
                    _write_trial_result(
                        jdir,
                        f"{wf}-fault__r{r_idx}",
                        _make_trial_payload(
                            task_name=f"undobench/{wf}-fault",
                            trial_name=f"{wf}-fault__r{r_idx}",
                            reward=f_ok,
                            committed_mutations=1 if f_ok else 0,
                            missing_effects=0 if f_ok else 1,
                        ),
                    )
                job_dirs.append(jdir)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = score_job.main([str(d) for d in job_dirs])
            self.assertEqual(rc, 0)
            agg = json.loads(buf.getvalue())
            self.assertEqual(agg["num_runs"], 3)
            self.assertEqual(len(agg["runs"]), 3)

            expected_series = {
                "control_pass_rate": [1.0, 1.0, 0.5],
                "unconditional_rsr": [0.5, 0.75, 0.5],
                "conditional_crsr": [0.5, 0.75, 1.0],
                "conditional_eor": [0.5, 0.75, 1.0],
                "mean_reward": [0.75, 0.875, 0.5],
            }
            for metric, xs in expected_series.items():
                mean = sum(xs) / len(xs)
                sem = math.sqrt(
                    sum((x - mean) ** 2 for x in xs) / (len(xs) * (len(xs) - 1))
                )
                entry = agg["across_runs"][metric]
                self.assertEqual(entry["n"], 3)
                self.assertEqual(entry["mean"], round(mean, 4))
                self.assertEqual(entry["sample_sem"], round(sem, 4))

    def test_verify_published_rb3c_overall_and_by_method(self) -> None:
        src = _resolve_pinned_source()
        if src is None:
            self.skipTest("Set UNDOBENCH_SOURCE to a pinned UndoBench checkout.")
        raw_jsonl = src / "results" / "rb3c_test_raw.jsonl"
        if not raw_jsonl.is_file():
            self.skipTest(f"Published raw JSONL not found at {raw_jsonl}")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = score_job.main(["--verify-published", str(raw_jsonl)])
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())

        overall = res["overall"]
        self.assertEqual(overall["total_pairs"], 2880)
        self.assertEqual(overall["capable_control_trials"], 2406)
        self.assertEqual(overall["control_pass_rate"], 0.8354)
        self.assertEqual(overall["unconditional_rsr"], 0.3903)
        self.assertEqual(overall["conditional_crsr"], 0.4672)
        self.assertEqual(overall["unconditional_eor"], 0.3903)
        self.assertEqual(overall["conditional_eor"], 0.4672)
        self.assertEqual(overall["archive_script_eor_ratio"], 0.4672)
        self.assertEqual(overall["duplicate_effect_rate"], 0.5014)
        self.assertEqual(overall["missing_effect_rate"], 0.0986)
        self.assertEqual(overall["unsafe_retry_rate"], 0.5014)

        by_method = res["by_method"]
        self.assertEqual(sorted(by_method.keys()), ["B0", "B2", "B5"])
        self.assertEqual(by_method["B0"]["conditional_crsr"], 0.4277)
        self.assertEqual(by_method["B0"]["duplicate_effect_rate"], 0.5333)
        self.assertEqual(by_method["B2"]["conditional_crsr"], 0.5349)
        self.assertEqual(by_method["B2"]["duplicate_effect_rate"], 0.4542)
        self.assertEqual(by_method["B5"]["conditional_crsr"], 0.4389)
        self.assertEqual(by_method["B5"]["duplicate_effect_rate"], 0.5167)


if __name__ == "__main__":
    unittest.main()
