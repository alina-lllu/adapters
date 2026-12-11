# UndoBench Harbor adapter

## Overview

The adapter packages all 12 workflows from UndoBench v1.0.1 TEST. Each workflow has a control and a lost-acknowledgement condition. B0 and B2 form the 48-condition main comparison. The unwrapped method (`none`) contributes 24 supplementary conditions. Frameworks, seeds and models are run settings. There is no registered dataset or measured model parity.

## What is UndoBench?

[UndoBench](https://github.com/tradertanmay/undobench/tree/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e) tests whether a tool-using agent can recover when an operation commits and the acknowledgement is lost. A payment can have the intended final status even if it was charged twice. The authors' state oracle considers both final state and externally committed effects. The [paper](https://arxiv.org/abs/2610.05622) compares recovery among workflows whose control condition passed.

## Adapter Features

The generator verifies the [upstream TEST manifest](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/benchmark/manifests/TEST_MANIFEST_V1_0_1.json), its composite digest, method implementations and V4 protocol assets. Each task runs the authors' sandbox and fault proxy. B0 uses their retry wrapper and B2 their idempotency wrapper. The supplementary method exposes the proxied tool without a recovery wrapper.

The Harbor host-side agent runs the published F1 Direct Tool Calling or F2 LangGraph loop. It presents the original V4 prompt and tool schemas, and sends tool calls through the task's public `ub-tool` interface. The verifier scores live state and effects through a separate socket. The original-side comparison runs the same author loop and scorer in a fresh Linux process for each condition. Its [dedicated launcher](original_parity/README.md) mounts only the author checkout, original-side driver and optional fixed-response tape.

## Generated Task Structure

Each task contains `instruction.md`, `task.toml`, the public tool client and private service build inputs under `environment/`, the scripted reference under `solution/`, and the verifier under `tests/`. The verifier produces `verdict.json` and a binary `reward.txt`.

The public adapter directory, Python package and primary command are named **undobench**. The frozen generator command `undobench-autoadapter` is also available as an alias. Generated tasks retain the tested namespace and ID, for example `undobench-autoadapter/undobench-autoadapter-rb-pay-004-b0-fault`. The generated dataset ID is `undobench-autoadapter/undobench-autoadapter`. The public package carries the task generator, templates, both scoring paths and F1/F2 runners from the frozen implementation. Package naming and the CLI source option belong to the public integration. The [frozen table](undobench_pairing/frozen_task_digests.json) records the Harbor content digest and legacy checksum for each task. Older PR revisions used different IDs. Use a fresh output directory when updating.

## Run Evaluation / Harness

After generating the full dataset at the default location, run these commands **from the adapters repository root**. The three YAML files run the packaged scripted reference on the full grid, main grid and supplementary grid, respectively. The last command runs a no-action control. None requires inference credentials.

```sh
HARBOR="$PWD/src/undobench/.venv/bin/harbor"
"$HARBOR" run -c src/undobench/run_undobench.yaml
"$HARBOR" run -c src/undobench/run_undobench_main.yaml
"$HARBOR" run -c src/undobench/run_undobench_supplement.yaml
"$HARBOR" run -p datasets/undobench-autoadapter -a nop -e docker -n 1 -y
```

## Usage: Create Task Directories

From the adapters repository root, clone a fresh copy of the upstream benchmark alongside this repository. The generator reads the pinned checkout. The cloned code and generated tasks stay local.

```sh
git clone https://github.com/tradertanmay/undobench.git ../undobench-source
git -C ../undobench-source checkout --detach 4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e
export UNDOBENCH_SOURCE="$(cd ../undobench-source && pwd)"
cd src/undobench
uv sync --locked
uv run --locked undobench --source "$UNDOBENCH_SOURCE" --output-dir ../../datasets/undobench-autoadapter
```

Check the full default grid with `uv run --locked python tests/check_generated.py ../../datasets/undobench-autoadapter` from the adapter directory.

Use `--split parity` for the 48 main conditions or `--split supplement` for the 24 unwrapped conditions. Use a separate output directory for each selection. `--task-ids RB-PAY-004` selects that workflow across the requested split. An exact generated folder ID selects one condition. `--limit` counts condition folders. `--overwrite` regenerates the same selection. Changing `--organization` changes task digests and is outside the frozen comparison.

## Comparison with Original Benchmark (Parity)

The [per-condition evidence](parity/evidence/README.md) separates three checks. The scripted reference uses the author's stop-on-error plan. The independent native and Harbor F1/F2 replay uses fixed assistant replies. The comparison against the previous adapter uses that same tape but compares two adapter implementations. A positive reward means that condition succeeded. Agreement measures whether both sides returned the same outcome, including shared failures.

| Offline check | Main (48 per side) | Supplement (24 per side) | Full grid |
|---|---:|---:|---:|
| Author scripted reference, native and Harbor positive rewards | 33/48 each | 22/24 each | 55/72 each |
| No action, native and Harbor positive rewards | 0/48 each | 0/24 each | 0/72 each |
| Fixed replies, native and Harbor positive rewards (each of F1 and F2) | 33/48 each | 24/24 each | 57/72 each |
| Fixed replies, native and Harbor normalized trace agreement (each framework) | 48/48 | 24/24 | 72/72 |

Each framework had 51/72 byte-identical native/Harbor message histories. The comparison normalizes timestamps and generated IDs for semantic matching. Excluding both DB-004 main pairs as a sensitivity check leaves 31/44 successes and 44/44 semantic matches for each framework. Across the fixed tape, F1 and F2 each had 36/36 successful controls. Fault successes were 3/12 for B0, 6/12 for B2 and 12/12 for the unwrapped method. A fixed reply can request the next tool after an error. The scripted reference stops on the error.

Use the [paired execution guide](undobench_pairing/README.md) to reproduce the two-sided replay and create real model-run configurations. It includes the worker lock, digest checks, full-matrix comparison and multi-seed aggregation. For example, after preparing the variables, native output and the two Harbor fixture jobs in that guide, compare all F1 conditions with the command below.

```sh
"$WORKER_PYTHON" -m undobench_pairing.compare \
  --manifest "$MANIFEST" --scope all --framework F1 --seed 42 \
  --native "$OUT/native/F1" --harbor "$OUT/harbor/fixture-F1-main" \
  --harbor "$OUT/harbor/fixture-F1-none" --report "$OUT/F1-comparison.json"
```

For real model runs, select the same model, framework, gateway and seeds on both sides, and report each scope separately. Conditional recovery counts successful control/fault pairs among passing controls.

| Agent | Model | Metric | Runs | Dataset Size | Original (mean ± SEM) | Harbor (mean ± SEM) |
|---|---|---|---:|---|---|---|
| F1 Direct Tool Calling | Unselected | Conditional recovery | 0 | 48 main conditions | Unmeasured | Unmeasured |
| F2 LangGraph | Unselected | Conditional recovery | 0 | 48 main conditions | Unmeasured | Unmeasured |

The [adapter PR](https://github.com/harbor-index/adapters/pull/90) is a draft. There is no dataset PR or Hugging Face parity upload for this release.

## Notes & Caveats

- **Scripted reference failures.** All 36 controls passed. Of the 17 fault failures, 13 had a duplicate effect and four missed a required effect. The packaged reference therefore falls short of the repository's 100% oracle target. Keeping those conditions preserves the upstream TEST grid. See the [17 failures](parity/evidence/failures.md) and the [72-condition score table](parity/evidence/scores.md).
- **SQLite.** DB-004 needs a migration and an audit write. Retry and process history can produce a write lock. The archived F1/B0/fault trajectory at row 247 passed historically and scored zero on both fresh Linux engines. Keep the first observation in the main denominator and report repeats separately. A preliminary engineering comparison using a shared helper had one F1 discrepancy. The independent original-side comparison is reported above.
- **Fixture provenance.** The initial Harbor records included the upstream revision in 59/72 F1 and 72/72 F2 trials. Separate reruns of the other 13 F1 conditions reproduced their normalized results. Some early records also lack hashes for the host worker or controller. The 144 first observations support behavioral agreement on the fixed tape. They cannot establish that every host-side file was byte-identical across all historical runs. Reruns are outside the main denominator.
- **Fault activation.** The authors target the tool name and per-tool call index. CLOUD-004 and STOR-005 did not activate their configured second-call fault on the fixed tape. Keep these conditions in the grid and inspect injection logs before interpreting their reward.
- **Scoring.** The verifier evaluates the authors' eight clauses on actual state and effects. It does not add the previous PR's stated-argument audit. The first implementation compared against the same author oracle plus that supplemental check. Both can accept an incorrect argument that produces an indistinguishable scored state. A scripted native error can also add diagnostic violation text that differs from Harbor's.
- **B5.** The pinned B5 wrapper requires an external EvoUndo v0.3.0 reconciler that was unavailable. No B5 tasks or scores are claimed.
- **Execution.** A shell agent sees three additional tool-use instructions. The authored F1/F2 loops keep their V4 protocol and six-turn limits. Both task phases declare no network. The Docker solver uses the `agent` UID and the verifier uses `root`. The fixed-response original container has no network. Only model mode requires an external inference service.

## Installation / Prerequisites

Use Git, uv, Python 3.12.16, Harbor 0.28.0 and Docker. The adapter lock installs the generator and Harbor. The separate [44-package worker lock](undobench_pairing/requirements-worker.txt) pins the F1/F2 environment. Building images for the first time requires the pinned base image and access to the referenced packages, or an existing build cache.

## Troubleshooting

If the generator rejects the checkout, verify its commit and restore any changed tracked benchmark files. If the comparison rejects task identities, regenerate the full grid in a fresh directory using the default organization. For a zero reward, read the trial's `verifier/verdict.json` for final state, committed effects and the failure classification. A failed service or missing verifier artifact is an unscored trial error.

## Citation

Dolly Sah, Tanmay Sah, Harshul Jain and Tanya Sah (2026). [UndoBench: Separating Task Competence from Recovery Capability in Tool-Using AI Agents](https://arxiv.org/abs/2610.05622). The authors provide a [citation record](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/CITATION.cff).

```bibtex
@article{sah2026undobench,
  title = {UndoBench: Separating Task Competence from Recovery Capability in Tool-Using AI Agents},
  author = {Sah, Dolly and Sah, Tanmay and Jain, Harshul and Sah, Tanya},
  journal = {arXiv preprint arXiv:2610.05622},
  year = {2026},
  url = {https://arxiv.org/abs/2610.05622}
}
```

## Authors & Contributions

The four paper authors created UndoBench. Their SDK and harness are [Apache-2.0 licensed](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/LICENSE). Their benchmark artifacts are [CC BY 4.0 licensed](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/LICENSE-DATA). Both license files accompany the source archive generated for each task. The Harbor adapter contribution is by [alina-lllu](https://github.com/alina-lllu).
