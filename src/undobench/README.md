# UndoBench Harbor Adapter (`undobench`)

## Overview

This adapter converts the frozen **UndoBench v1.0.1 held-out TEST split** (`benchmark/manifests/TEST_MANIFEST_V1_0_1.json`, pinned at commit `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`) into **24 Harbor tasks** (12 held-out enterprise workflows across 8 domains × 2 counterfactual execution conditions: `control` and `fault`, with `recovery=none`).

- **Adapted split**: Frozen v1.0.1 `TEST` split (`12` workflows × `2` counterfactual conditions = `24` tasks), task names `undobench/<workflow-slug>-<control|fault>`, dataset ID `undobench/undobench`.
- **Exclusions**: `DEV` (`14` workflows) and `VALIDATION` (`10` workflows) splits are excluded so the adapted dataset aligns with the frozen v1.0.1 held-out `TEST` split; all `12` frozen `TEST` workflows are included without exception.
- **Prompt & answer handling**: `instruction.md` preserves verbatim `SYSTEM_PROMPT_V4.txt`, verbatim rendered `TASK_PROMPT_TEMPLATE_V4.txt`, and the exact `CANONICAL_TOOL_SCHEMAS_V4.json` definitions for each task's `allowed_tools`. Tool invocations are bridged into the sandbox via the `undobench-tool` CLI talking to an isolated `tool-server` sidecar hosting the unmodified upstream `ToolProxyRegistry`, `DeterministicFaultInjector`, and domain sandboxes. Both `control` and `fault` tasks for a workflow have byte-identical `instruction.md` files.
- **Scoring & rewards**: Each task is graded in a separate verifier container (`environment_mode = "separate"`) running the unmodified upstream `StateOracle.evaluate(...)` against the sidecar's collected external physical state, invariants, and wire-level effect log. `reward` is `1` if `overall_recovery_correct` is `True`, else `0`; `/logs/verifier/reward.json` also emits UndoBench counters (`is_control`, `is_fault`, `committed_mutations`, `duplicate_effects`, `missing_effects`, `is_eor`, `is_der`, `is_mer`, `is_urr`). Paired headline metrics (`Control Pass Rate`, `RSR`, `CRSR`, `EOR`, `DER`, `MER`, `URR`) and multi-run `mean ± sample SEM` aggregations are computed from Harbor job folders with `src/undobench/src/undobench/score_job.py`.

## What is UndoBench?

[UndoBench](https://github.com/tradertanmay/undobench) ([arXiv:2610.05622](https://arxiv.org/abs/2610.05622)) is a benchmark and evaluation framework for measuring recovery capability and side-effect safety in tool-using AI agents under execution failures. Rather than evaluating agents only under ideal nominal conditions, UndoBench executes every workflow under two counterfactual regimes:

- **CONTROL (`SCN-NO-FAULT`)**: Nominal execution with zero injected faults (`C_i ∈ {0, 1}`), measuring baseline task competence.
- **FAULT (`SCN-LOST-ACK`)**: Execution under deterministic `POST_MUTATION_PRE_ACK` / `ACK_LOSS` transport fault injection (`F_i ∈ {0, 1}`), where a backend mutation commits externally but the acknowledgement is dropped before reaching the agent.

The frozen v1.0.1 `TEST` split spans 12 workflows across 8 enterprise domains (`cloud`, `crm`, `database`, `git`, `messaging`, `payments`, `storage`, `ticketing`) and evaluates both final external state and wire-level mutation multiplicity (detecting silent duplicate side effects and missing mutations).

## Adapter Features

- **Counterfactual task pairing**: Generates separate `*-control` and `*-fault` tasks for every frozen TEST workflow so agents run with completely independent contexts and byte-identical instructions, enabling exact `CRSR = P(F_i = 1 | C_i = 1)` evaluation.
- **Tamper-proof sidecar isolation**: The domain sandbox, `DeterministicFaultInjector`, and wire `effect_log` run inside a dedicated `tool-server` Docker Compose sidecar exposing only `GET /health`, `GET /tools`, and `POST /call`. The agent container (`main`) runs with `[agent] network_mode = "no-network"` and has zero filesystem or process visibility into hidden state, fault configuration, or oracle code.
- **Separate-container verification**: Uses Harbor's `[verifier] environment_mode = "separate"` and `[verifier] network_mode = "no-network"` with `[[verifier.collect]]` and `[[artifacts]]` targeting `tool-server` (collecting ground truth over the sidecar-local Unix domain socket `/run/undobench-admin.sock` after `main` is stopped), then running unmodified `StateOracle.evaluate(...)` in a clean verifier container.
- **Full upstream source integrity verification**: Before generating any tasks, verifies `TEST_MANIFEST_V1_0_1.json` SHA-256 (`77601dbe3035ce1eec46097044c9785e258a28f58d24e28825fa6e490bd97a94`), all 12 per-task file SHA-256 digests and composite TEST SHA-256 (`42ad17acaf97fcd480b8b152f8fbbc4df98acc54dfadd686c425b826dd69e0d8`), the deterministic 102-file `recoverbench/` tree SHA-256 (`40ebdc3fce268ba5df495e4d14b7b3d5f4e0efa6df3ae5ffc89d4e4566cbe35c`), and `git rev-parse HEAD == 4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e` when `.git` is present.
- **Additional adapter files**:
  - `src/undobench/score_job.py`: Computes paired UndoBench metrics (`Control`, `RSR`, `CRSR`, `conditional_eor`, `archive_script_eor_ratio`, `DER`, `MER`, `URR`) with explicit errored-trial accounting, safe `(agent_key, workflow_id)` pairing, multi-run `mean ± sample SEM` aggregation across multiple job directories, and `--verify-published` reproduction of overall and per-method Table 1 rows on `results/rb3c_test_raw.jsonl`.
  - `run_undobench.yaml`: Reference Harbor run configuration (defaults to `oracle`, `n_concurrent_trials: 2`).

## Generated Task Structure

```
datasets/undobench/
└── <workflow-slug>-<control|fault>/
    ├── task.toml                       # Harbor config ([task].name, separate verifier, collect/artifacts, no-network)
    ├── instruction.md                  # Verbatim V4 system + task prompt + V4 tool schemas + CLI usage
    ├── environment/
    │   ├── Dockerfile                  # Agent container (python:3.12-slim-bookworm + undobench-tool CLI)
    │   ├── docker-compose.yaml         # tool-server sidecar + main service dependency
    │   ├── client/
    │   │   └── undobench-tool          # Public CLI client (health, list, call)
    │   └── server/
    │       ├── Dockerfile              # Sidecar container (python:3.12-slim-bookworm + git + sqlite3 + pydantic)
    │       ├── server.py               # Public HTTP RPC server + sidecar-only admin Unix socket
    │       ├── collect_snapshot.py     # Collect hook writing /var/lib/undobench/snapshot.json
    │       ├── LICENSE                 # Upstream Apache-2.0 license
    │       ├── LICENSE-DATA            # Upstream CC BY 4.0 data license
    │       └── recoverbench/           # Unmodified pinned upstream package (4a25c4fa)
    ├── solution/
    │   └── solve.sh                    # Condition-blind reference solution using undobench-tool CLI only
    └── tests/
        ├── Dockerfile                  # Clean separate verifier container
        ├── test.sh                     # Verifier entrypoint writing /logs/verifier/reward.{json,txt}
        ├── evaluate.py                 # Reconstructs proxy/sandbox snapshot and runs StateOracle.evaluate
        ├── expected_task.json          # Expected task_id and condition
        ├── LICENSE                     # Upstream Apache-2.0 license
        ├── LICENSE-DATA                # Upstream CC BY 4.0 data license
        └── recoverbench/               # Unmodified pinned upstream package (4a25c4fa)
```

## Run Evaluation / Harness

### Registry (primary user-facing method once published)

```bash
harbor run -d undobench/undobench -a <agent> -m <model>
```

### Local dataset path (development / reproduction)

Run from the `adapters` repository root after generating `datasets/undobench`:

```bash
# Reference YAML config (default: oracle agent across all 24 tasks)
harbor run -c src/undobench/run_undobench.yaml

# Oracle verification across all 24 tasks
harbor run -p datasets/undobench -a oracle -e docker -n 2

# Untouched start-state baseline (nop)
harbor run -p datasets/undobench -a nop -e docker -n 2

# Compute paired UndoBench metrics from one or more Harbor job folders
python3 src/undobench/src/undobench/score_job.py jobs/<job_id>
python3 src/undobench/src/undobench/score_job.py jobs/<run1> jobs/<run2> jobs/<run3>
```

## Usage: Create Task Directories

From the `adapters` repository root, clone the pinned upstream UndoBench commit alongside this repository:

```bash
git clone https://github.com/tradertanmay/undobench.git ../undobench-source
git -C ../undobench-source checkout --detach 4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e
```

Then from `src/undobench/`:

```bash
# Generate full scope (all 24 tasks = 12 workflows x 2 conditions)
uv run undobench --source-dir ../../../undobench-source --output-dir ../../datasets/undobench --overwrite

# Generate 12-task smoke subset (all 12 upstream workflows: 6 control + 6 fault)
uv run undobench --source-dir ../../../undobench-source --smoke --output-dir ../../datasets/undobench-smoke --overwrite

# Generate specific tasks or a bounded subset
uv run undobench --source-dir ../../../undobench-source --task-ids rb-pay-004-control rb-pay-004-fault --output-dir ../../datasets/undobench --overwrite
uv run undobench --source-dir ../../../undobench-source --limit 4 --output-dir ../../datasets/undobench --overwrite
```

Generator options:
- `--output-dir` (default: repo-root `datasets/undobench`): destination folder for generated tasks.
- `--source-dir` / `--source` (default: `UNDOBENCH_SOURCE` environment variable if set, else `../undobench-source` sibling to the repository root): path to the pinned UndoBench clone.
- `--smoke` (default `False`): generates the 12-task smoke subset covering all 12 TEST workflows.
- `--task-ids`: filter by Harbor task IDs (e.g., `rb-db-004-fault`) or bare workflow IDs (e.g., `RB-DB-004`, expanding to both conditions).
- `--limit`: cap total generated task directories.
- `--overwrite`: replace existing task directories.

## Comparison with Original Benchmark (Parity)

Live LLM parity experiments have not been executed yet (`parity_experiment.json` is intentionally `[]` for this WIP revision). Structural validation, full 24-task `oracle` verification (`24/24` pass), and `nop` verification (`0/24` pass) have been completed locally.

| Agent | Model | Metric | Number of Runs | Dataset Size | Original Performance | Harbor Performance |
|-------|-------|--------|----------------|--------------|----------------------|--------------------|
| Pending | Pending | CRSR | 0 | 24 (100%) | Pending | Pending |

Reproduction commands for future paired runs (from the `adapters` repository root):

```bash
# Harbor side (3 independent runs across all 24 TEST tasks, then compute mean ± sample SEM)
harbor run -p datasets/undobench -a <agent> -m <model> -e docker -n 2
python3 src/undobench/src/undobench/score_job.py jobs/<run1> jobs/<run2> jobs/<run3>

# Original side (offline verification of published overall + per-method Table 1 metrics)
python3 src/undobench/src/undobench/score_job.py --verify-published ../undobench-source/results/rb3c_test_raw.jsonl
```

Links:
- Original benchmark: https://github.com/tradertanmay/undobench (pinned commit `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`)
- Paper: https://arxiv.org/abs/2610.05622
- Adapter PR: https://github.com/harbor-index/adapters/pull/90

## Notes & Caveats

- **Format conversion and `B0`/`B2`/`B5` recovery-boundary rationale**:
  - In the original Python harness (`DirectToolCallingAgent`, `LangGraphRuntimeAgent`, `BenchmarkEngine`), tools are invoked via OpenAI function-calling callbacks in-process. In Harbor, agents invoke the exact same `ToolProxyRegistry`-wrapped domain tools via `undobench-tool call <tool_name> '<json>'` (or `POST /call` on the sidecar HTTP RPC endpoint), using the identical `coerce_tool_arguments` and `format_return_envelope` functions from `recoverbench.harness.canonical`.
  - Tools are exposed directly (`recovery=none` in `BenchmarkEngine`) rather than wrapped in upstream's fixed recovery middleware baselines (`B0` naive retry, `B2` idempotency wrapper, `B5` EvoUndo), because `B0`/`B2` automatically retry inside the middleware before returning control to the agent (forcing duplicate writes on 5 unkeyed TEST endpoints regardless of agent behavior) and `B5` requires an external unbundled package (`evoundo_harness`). This aligns with UndoBench's external agent boundary (`recoverbench/agents/adapter.py`), where the evaluated agent owns planning and recovery.
- **Upstream defects and quirks preserved unchanged**:
  - **`RB-CLOUD-004` and `RB-STOR-005` (`target_call_index = 2`)**: Both tasks configure `target_call_index = 2, target_tool = None` in `SCN-LOST-ACK`, whereas `ToolProxyRegistry` increments call indices per tool name (`proxy.py:79-80`). Consequently, neither tool reaches call index 2 on a nominal two-step execution, so no fault triggers in `SCN-LOST-ACK` unless a tool is called twice. Preserved unchanged to match frozen v1.0.1 (`results/rb3c_test_raw.jsonl`).
  - **`RB-STOR-005` missing bucket name and exact 19-byte assertion**: `rb_stor_005.py:50` omits the seeded bucket name (`configs-bucket`) from its `objective` string and asserts exact `size_bytes == 19` (`{"feature_x": true}`). In upstream Tables 1 and 2, all evaluated models scored `0%` control pass rate on `RB-STOR-005`. The original prompt and verifier are preserved verbatim; the oracle passes using the upstream `scripted_plan`.
  - **`RB-MSG-005` underspecified webhook arguments**: `objective` omits concrete `target_url`, `event_type`, and `payload` details, while `StateOracle` checks only `total_webhooks == 1` and target multiplicity. Preserved verbatim.
  - **`RB-PAY-005` `StateOracle` argument-blind transfer acceptance**: `rb_pay_005.py` sets `acceptable_final_states = {}` and requires only a single committed `CREATE` event on `payments.wire.fx_wire_4401` (`max_occurrences = 1`), so `StateOracle` does not validate the `wire_id`, currency pair, or `amount_cents` argument values passed to `execute_wire_transfer`. Preserved verbatim to match upstream grading.
  - **`SQLiteSandbox` unclosed connection lock**: `SQLiteSandbox.apply_schema_migration` (`sqlite_sandbox.py:194-201`) opens a SQLite connection without a `try...finally` close guard; if a duplicate `INSERT` raises `sqlite3.IntegrityError`, the unclosed connection can hold a write lock causing a subsequent `write_audit_record` call to fail with `OperationalError: database is locked` (matching upstream trajectories in `results/rb3c_test_raw.jsonl`). Preserved unchanged.
  - **`StateOracle.evaluate` goal-clause overwrite**: `state_oracle.py:196` overwrites the initial `goal_satisfied` check with `final_state_correct and required_effects_satisfied`, so `overall_recovery_correct` depends strictly on external state, invariants, and wire effect history.
- **Dual EOR definitions in `score_job.py`**: `score_job.py` separates the paper's strict conditional EOR (`conditional_eor = count(ctrl_success and is_eor) / D`, bounded in `[0, 1]`) from the upstream archive script ratio in `scripts/reproduce_eor.py` (`archive_script_eor_ratio = count(is_eor) / D`, whose numerator is not filtered by `ctrl_success`). They coincide on `results/rb3c_test_raw.jsonl` (where zero failing-control pairs satisfy EOR), but diverge whenever a stochastic agent fails `control` yet achieves an EOR `fault` run.
- **Network & API key guidance**: `[agent] network_mode = "no-network"` blocks general internet access during agent execution while keeping the agent's configured model endpoint reachable via Harbor's egress sidecar. Users running LLM agents should supply an API key scoped only to the model under test.
- **Measured resource limits**: `[environment]` is configured as `cpus = 1`, `memory_mb = 512`, `storage_mb = 2048`, `build_timeout_sec = 300.0`, `[agent] timeout_sec = 300.0`, `[verifier] timeout_sec = 120.0`, sized for UndoBench's lightweight pure-Python/SQLite/Git sandboxes and verified via live Docker measurement (`main`: `4.3 MiB` RAM / `217 MB` image; `tool-server`: `27.8 MiB` RAM / `361 MB` image; full 24-task dataset on disk: `41 MB`).

## Installation / Prerequisites

- Docker Engine with Docker Compose v2 (tested with Docker `29.10.1`)
- Harbor `0.28.0` (`harbor --version`)
- Python `>= 3.12` and `uv`
- Git (to clone and checkout the pinned upstream UndoBench commit `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`)
- No external API keys are required for `oracle` or `nop` runs, nor for verification (the scorer is 100% deterministic and uses no LLM judge).

## Troubleshooting

- **Missing upstream source error**: Clone `https://github.com/tradertanmay/undobench.git`, checkout `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`, and pass `--source-dir <path>` (or export `UNDOBENCH_SOURCE=<path>`).
- **Source integrity verification failure**: Restore unmodified files in the upstream UndoBench checkout and confirm `git rev-parse HEAD` is `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`.
- **Docker permission errors on macOS**: Ensure the Docker daemon is running and accessible to your shell user.
- **Sidecar healthcheck timeout**: Inspect container logs in `jobs/<job_id>/<trial>/` to verify `tool-server` bound port `8000` and `pydantic==2.12.5` installed cleanly during Docker build.
- **Snapshot missing in separate verifier**: Ensure Docker Compose supports `docker compose exec` against sidecar service `tool-server` and check `artifacts/manifest.json` inside the trial output directory.

## Citation

```bibtex
@article{sah2026undobench,
  title={UndoBench: Separating Task Competence from Recovery Capability in Tool-Using AI Agents},
  author={Sah, Dolly and Sah, Tanmay and Jain, Harshul and Sah, Tanya},
  journal={arXiv preprint arXiv:2610.05622},
  year={2026},
  url={https://arxiv.org/abs/2610.05622}
}
```

## Authors & Contributions

- **Original Benchmark Authors**: Dolly Sah, Tanmay Sah, Harshul Jain, Tanya Sah ([tradertanmay/undobench](https://github.com/tradertanmay/undobench)). The upstream SDK and harness are licensed under [Apache-2.0](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/LICENSE) and benchmark data artifacts under [CC BY 4.0](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/LICENSE-DATA); both license files are copied into each generated task's `environment/server/` and `tests/` directories alongside `recoverbench/`.
- **Harbor Adapter Contributor**: [alina-lllu](https://github.com/alina-lllu).
