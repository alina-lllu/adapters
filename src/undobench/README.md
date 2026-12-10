# UndoBench → Harbor Adapter

## Overview

The adapter generates **72 tasks** from [UndoBench v1.0.1][upstream]. Each of the 12 frozen TEST workflows runs with three recovery methods (`none`, `b0`, `b2`) and two conditions (`control`, `fault`). The 14 DEV and 10 VALIDATION workflows are outside this evaluation. All 12 TEST workflows are retained, including those where the packaged reference solution fails.

**The primary model comparison covers 48 conditions (24 control/fault pairs).** It includes B0 and B2, the two published recovery methods runnable from the pinned release. The 24 unwrapped `none` conditions (12 pairs) form a separately reported baseline. The paper also evaluates B5, whose required EvoUndo core was unavailable. F1 and F2 have configurations for both scopes. No model parity results have been measured.

## What is UndoBench?

[UndoBench][paper] measures whether a tool-using agent can complete an operation safely when its acknowledgement is lost. A tool may have committed a payment, page or database write even though the agent saw an error. The benchmark pairs each fault trial with a clean control and checks the external state and history of side effects. Its conditional recovery success rate (CRSR) is the fraction of successful control trials whose paired fault trial also succeeds.

## Adapter Features

- Each container runs the pinned upstream sandbox, fault injector, recovery wrapper and state oracle. The V4 system and task prompts are preserved, with a line explaining how to reach the tools through the local MCP server or `toolcall`.
- The verifier freezes the service and records the original verdict, stated-argument checks and injection log in `verifier/verdict.json`. The [verifier](src/undobench/task-template/tests/finalize.py) writes a binary reward. An execution without a final verdict has no valid score.
- [F1](src/undobench/f1_agent.py) implements the direct tool-calling loop. [F2](src/undobench/f2_agent.py) runs the LangGraph loop with an in-memory checkpointer. Both use the V4 prompts and default to six model turns, temperature 0.2, top-p 1.0 and 512 output tokens per turn.

## Generated Task Structure

```text
datasets/undobench/rb-pay-004-b0-fault/
├── task.toml
├── instruction.md
├── environment/
│   ├── Dockerfile
│   ├── toolcall
│   └── server/          # task.json, service, upstream recoverbench package and licenses
├── solution/            # solve.sh, solve.py and plan.json
└── tests/               # test.sh and finalize.py
```

## Run Evaluation / Harness

After [generating all 72 tasks](#usage-create-task-directories), run from the adapters repository root with Harbor 0.28.0 on your PATH and a local Docker daemon. **Use a read-only configuration per trial.** The [default YAML](run_undobench.yaml) alone produced one job with 72 valid rewards but only 65 distinct frozen identities.

The following reproduces the mount used in the verified full-grid run. Docker must be able to bind-mount the temporary directory on this host. Set `TMPDIR` to a Docker-shared local directory if needed. Choose an unused job name.

```sh
stage=$(mktemp -d)
export UNDOBENCH_CONFIG_ROOT=$(cd "$stage" && pwd -P)
dataset=$(cd datasets/undobench && pwd -P)
for src in "$dataset"/*/environment/server/task.json; do
  dest="$UNDOBENCH_CONFIG_ROOT$src"
  mkdir -p "${dest%/*}" && cp "$src" "$dest" || exit 1
done
cat > "$stage/checked.compose.yaml" <<'YAML'
services:
  main:
    volumes:
      - type: bind
        source: "${UNDOBENCH_CONFIG_ROOT:?}${CONTEXT_DIR:?}/server/task.json"
        target: /opt/tools-service/task.json
        read_only: true
        bind:
          create_host_path: false
YAML
JOB_NAME=undobench-oracle
harbor run -c src/undobench/run_undobench.yaml --job-name "$JOB_NAME" \
  --extra-docker-compose "$stage/checked.compose.yaml"
```

Before reporting a score, verify every requested and frozen identity, final verdict and reward file against the pinned TEST grid. The check below also works on a retained oracle job by setting `JOB_NAME` to its directory name. Keep the temporary mount directory until all local Docker jobs that use it have finished.

<details>
<summary>Verify the full oracle job</summary>

```sh
python3 -I - "jobs/$JOB_NAME" <<'PY'
import hashlib, json, sys
from pathlib import Path

def read(path):
    return json.loads(path.read_text())

job, dataset = Path(sys.argv[1]), Path("datasets/undobench")
manifest = dataset / "rb-pay-004-b0-fault/environment/server/recoverbench/data/task_manifest.json"
assert hashlib.sha256(manifest.read_bytes()).hexdigest() == "abd16660e8d9ea709ca29d6f2084c0e39c1b56d622a81fd9b23f974e3462da39"
methods = {"none": "none", "b0": "naive_retry:v1", "b2": "idempotency:v1"}
expected = {f"{t['task_id'].lower()}-{m}-{c}": (t["task_id"], raw, c)
            for t in read(manifest)["tasks"] if t["split"] == "test"
            for m, raw in methods.items() for c in ("control", "fault")}
assert {p.parent.name for p in dataset.glob("*/task.toml")} == expected.keys(), "unexpected dataset"
summary = read(job / "result.json")
assert summary["finished_at"] and summary["stats"]["n_completed_trials"] == 72 and not summary["stats"]["n_errored_trials"], "incomplete job"
scores = {}
for path in job.glob("*/result.json"):
    trial, verifier = read(path), path.parent / "verifier"
    name = Path(trial["task_id"]["path"]).name
    assert name in expected and name not in scores, path
    assert trial["agent_info"]["name"] == "oracle", path
    config = read(dataset / name / "environment/server/task.json")
    verdict = read(verifier / "verdict.json")
    for record in (config, verdict):
        assert (record["task_id"], record["recovery"] or "none", record["condition"]) == expected[name], name
    rewards = trial["verifier_result"]["rewards"]
    assert verdict["final"] is True and trial["reward_valid"] is True and trial["exception_info"] is None, name
    assert type(verdict["success"]) is bool and int(verdict["success"]) == rewards["reward"], name
    assert read(verifier / "reward.json") == rewards and int((verifier / "reward.txt").read_text()) == rewards["reward"], name
    scores[name] = rewards["reward"]
assert len(expected) == 72 and scores.keys() == expected.keys(), "incomplete grid"
print(f"{sum(scores.values())}/72 passes, all requested and frozen identities verified")
for group, labels in (("paper overlap", ("b0", "b2")), ("unwrapped baseline", ("none",))):
    subset = [value for name, value in scores.items() if name.rsplit("-", 2)[1] in labels]
    print(f"{group}: {sum(subset)}/{len(subset)}")
PY
```

</details>

## Usage: Create Task Directories

```sh
cd src/undobench
uv run --frozen undobench --output-dir ../../datasets/undobench
```

The [generator](src/undobench/adapter.py) downloads and caches commit `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`. For offline generation, use `--source-dir` with a checkout at that commit. Select complete workflows with `--task-ids RB-PAY-004`, individual conditions with `--task-ids rb-pay-004-b0-fault`, or methods with `--methods b0 b2`. Existing task directories are skipped unless `--overwrite` is supplied.

Generate the full dataset once to use the supplied job files. The model job files filter task names in `../../datasets/undobench`. Each selection includes both conditions for every workflow. If generating a subset for another consumer, choose a fresh output directory because method selection leaves existing task directories in place.

## Comparison with Original Benchmark (Parity)

**Reference solutions.** Two scripts were each run on both engines. All 72 binary outcomes matched across engines for each script. Counts below come from one complete grid per combination, without any model calls.

| Agent | Model | Metric | Number of Runs per Engine | Dataset Size | Original Benchmark Performance | Harbor Docker Performance |
|---|---|---|---:|---:|---:|---:|
| Upstream [`ScriptedTaskAgent`][script] | None | Trials passed | 1 | 72 | **55/72** | **55/72** |
| Packaged `solution/solve.py` | None | Trials passed | 1 | 72 | **60/72** | **60/72** |

All four runs passed 36/36 controls. On both engines the upstream script passed 19/36 fault-labelled trials, including 13/30 with an actual injection. The packaged solution passed 24/36, including 18/30 with an actual injection.

The packaged oracle passed **36/48** B0/B2 conditions (18/24 for each method) and **24/24** `none` conditions on each engine. This accounts for all 60/72 passes. The unmodified upstream state verdict and the adapter's stricter reward agreed on every packaged trial. These are reference-script outcomes. Model runs have separate denominators for each framework, method and seed.

The 102 files in each generated `recoverbench` package matched the pinned upstream source byte for byte. The upstream script ran through the Harbor CLI and container service. In the reverse comparison the unchanged packaged Python script's HTTP requests were passed directly to the native engine's tools. Its five additional passes came from two changes in the [plan](src/undobench/adapter.py) and [script](src/undobench/task-template/solution/solve.py).

| Changed fault trials | Why the packaged solution passes |
|---|---|
| `RB-DB-004`, `RB-TICK-004` with `none` | After the first action commits and loses its acknowledgement, the script goes on to write the audit record or assign the incident. The upstream script stops at the error. |
| `RB-MSG-005`, `RB-PAY-004`, `RB-PAY-005` with B0 | The packaged plan supplies a stable key to the webhook or payment tool. Retrying the same request commits the effect only once. |

To reproduce the upstream scripted baseline, run the following from the pinned checkout in its Python environment. Use a fresh output directory and preserve both conditions.

```sh
out=$(mktemp -d)
for method in none naive idempotency; do
  python -m undobench.cli run --split test --allow-frozen-test-execution \
    --recovery "$method" --seeds 42 --workers 1 --output "$out" --run-id "$method"
done
```

**Verify the zero rewards by replaying the same reference.** A zero counts as a reproduced result when both engines run the same script for the same workflow, recovery method and condition and the evidence agrees. A missing trial or a verifier error invalidates the comparison. Start with the packaged Harbor job above and run the packaged script on native UndoBench. From the adapters repository root, set `UPSTREAM` to the pinned checkout and use a fresh output directory.

```sh
audit=$(mktemp -d)
adapter_python() { uv run --project src/undobench --frozen --extra parity python -B "$@"; }
compare_reference_trials() {
  adapter_python src/undobench/parity/compare_reference_trials.py \
    --upstream "$UPSTREAM" --dataset datasets/undobench "$@"
}
adapter_python src/undobench/parity/replay_packaged_reference.py --upstream "$UPSTREAM" \
  --dataset datasets/undobench --output "$audit/packaged-native.jsonl"
compare_reference_trials --reference packaged --native "$audit/packaged-native.jsonl" \
  --harbor "jobs/$JOB_NAME" > "$audit/packaged-comparison.jsonl"
```

To verify the upstream-script row, retain the three native CLI trajectory files in `$out` from the preceding example. Reuse the read-only mount from [Run Evaluation / Harness](#run-evaluation--harness) to run the [upstream agent through Harbor](parity/native_reference_on_harbor.py).

```sh
PYTHONPATH="$UPSTREAM:$PWD/src/undobench/parity" \
  uv run --project src/undobench --frozen --extra parity harbor run \
  -c src/undobench/run_undobench.yaml -a native_reference_on_harbor:NativeReference \
  --job-name undobench-scripted --extra-docker-compose "$stage/checked.compose.yaml"
compare_reference_trials --reference scripted --native "$out"/*/trajectories.jsonl \
  --harbor jobs/undobench-scripted > "$audit/scripted-comparison.jsonl"
```

The [checker](parity/compare_reference_trials.py) requires 72 unique conditions, the expected agent on each side, the recorded Harbor task checksum and matching requested and frozen identities. For each trial it compares submitted arguments, injected fault and physical call index, commit and acknowledgement sequence, effect counts, ordering, failure classification, task violations, business state and both reward definitions. A disagreement returns nonzero. The JSONL includes both sets of observations and their raw source locations. Generated messaging IDs and timestamps are excluded from state equality. Upstream agent termination messages are distinct from task violations. Inspect the failing FAULT row alongside the same workflow and method's successful CONTROL row.

**Published results.** From the pinned checkout, `python scripts/reproduce_eor.py` [verifies the authors' archived trajectories and recomputes exactly-once semantic effect rates][paper-eor]. For B5 the conditional EOR is 352/802 (43.89%) and the unconditional EOR is 352/960 (36.67%). These denominators describe the paper's model runs. The 12 packaged zero rewards are individual conditions of a separate reference-script experiment.

**Two different metrics use the name EOR.** The `eor` field in the primary and sensitivity reports is the [legacy failure-class proxy][legacy-eor]. It counts fault rows whose primary failure class is outside `ORDERING_VIOLATION`, `DUPLICATE_EFFECT` and `MISSING_EFFECT`. For example, the packaged `RB-DB-005/B0` fault committed twice and failed with `UNSAFE_RETRY`, so it still counts toward that proxy. The [paper's semantic EOR script][paper-eor] requires fault success, at least one externally committed effect, zero duplicates and zero missing effects. Label the legacy field as a diagnostic in both raw and strict reports. Use the semantic calculation for any comparison to the paper's published EOR.

**Model parity remains unmeasured.** The commands below are for new model runs. Compare F1 with F1 and F2 with F2 using the same model ID, endpoint, seed and generation settings on both engines. The native runner and the two primary Harbor configurations default to B0/B2. Use the separate baseline configurations for `none`. Published [paper trajectories][reproduction] are a separate source of evidence.

| Comparison per framework and seed | Native methods | Pairs / conditions per engine | F1 Harbor config | F2 Harbor config |
|---|---|---:|---|---|
| Paper method overlap | `--methods b0 b2` | 24 / 48 | [F1 B0/B2](run_undobench_parity.yaml) | [F2 B0/B2](run_undobench_parity_f2.yaml) |
| Unwrapped baseline, reported separately | `--methods none` | 12 / 24 | [F1 none](run_undobench_parity_none.yaml) | [F2 none](run_undobench_parity_f2_none.yaml) |

From `src/undobench`, set `UPSTREAM` to the absolute path of the pinned checkout. Export `OPENAI_BASE_URL` and `OPENAI_API_KEY` for the chosen provider and set `SEED` to the matched seed. Set `model_name` in a copy of the chosen YAML to your served model ID. The example reads that ID for the native runner and records **both** verdict definitions. The supplied model YAMLs use Daytona. For local Docker, add `--env docker --extra-docker-compose "$stage/checked.compose.yaml"` to the Harbor command using the mount prepared in [Run Evaluation / Harness](#run-evaluation--harness). Use fresh run directories for each scope, framework and seed.

**Supported model route.** All four commands require one OpenAI-compatible Chat Completions endpoint that accepts the V4 tool and sampling parameters. Both clients send the literal served model ID. Use `gpt-5-mini` if that is the advertised ID, or `openai/gpt-5-mini` only if the endpoint advertises that entire string. The example ID `deepseek-v4.1-flash` uses the shared route. The [pinned native resolver][model-routing] sends any ID containing `gemini`, `glm`, `zai-org` or `vertex` (case-insensitive) through its Vertex branch. That branch chooses a Vertex endpoint and credential source and can rewrite the model ID. Using a shared gateway for those names requires separate validation. The native runner and the Harbor parity agents reject that branch before model calls. The comparison checks the requested model ID and an endpoint fingerprint on both engines. Earlier jobs without that evidence cannot establish model parity with this checker.

The [native retry handler][model-retry] can replace the supplied key with a Vertex access token after an authentication error, including for a custom gateway. The parity runner disables this credential fallback while running the shared-gateway trials. Both engines keep the chosen gateway credential. The endpoint fingerprint identifies the configured address. Pin a server-side model revision when available.

```sh
run_undobench_model_pair() (
  set -eu
  framework=$1
  scope=$2
  job_config=$3
  case "$scope" in
    paper) set -- b0 b2 ;;
    none)  set -- none ;;
    *) exit 2 ;;
  esac
  model=$(uv run --frozen --extra parity python -c \
    'import sys, yaml; from undobench.model_routing import configured_model; print(configured_model(yaml.safe_load(open(sys.argv[1])), sys.argv[2]))' "$job_config" "$framework")
  label="$framework-$scope-$SEED"
  original="runs/$label"
  job="undobench-$label"
  PYTHONPATH="$UPSTREAM:$PWD/src/undobench/task-template/environment/server" \
    uv run --frozen --extra parity python parity/run_original_parity.py \
    --framework "$framework" --methods "$@" --model "$model" --seed "$SEED" --output "$original"
  uv run --frozen --extra parity harbor run -c "$job_config" --ak seed="$SEED" --job-name "$job"
  uv run --frozen --extra parity python parity/compare_runs.py --methods "$@" --native-oracle \
    --run "$original" "jobs/$job" > "$original/comparison-raw.json"
  uv run --frozen --extra parity python parity/compare_runs.py --methods "$@" \
    --run "$original" "jobs/$job" > "$original/comparison-strict.json"
)
```

Choose the corresponding invocation below for each desired run. Each invocation starts model calls on both engines. If you edited a copy, substitute its path in the last argument.

```sh
run_undobench_model_pair F1 paper run_undobench_parity.yaml
run_undobench_model_pair F2 paper run_undobench_parity_f2.yaml
run_undobench_model_pair F1 none run_undobench_parity_none.yaml
run_undobench_model_pair F2 none run_undobench_parity_f2_none.yaml
```

The [comparison script](parity/compare_runs.py) validates matched settings, requested and frozen Harbor identities, complete control/fault pairs, and the selected TEST workflow/method grid. Repeat `--run ORIGINAL_DIR HARBOR_JOB` in a single comparison for each matched seed of the same framework, model and scope to obtain per-run metrics, means and sample SEM. Use `--native-oracle` for the raw upstream state verdict and the default for the adapter reward with stated-argument checks. Label these separately. A newer model run on B0/B2 does not reproduce the authors' historical model runs or B5 results.

Retain the native paired trajectories and Harbor agent termination records. The checker rejects runs with model API authentication, quota, transient request or invalid-response failures, even if a verifier recorded a final binary reward. Ordinary task failures, including duplicate writes and missing audit records, remain in the score.

## Notes & Caveats

**Packaged oracle failures.** The 12 zero rewards below occurred on both engines. All were valid FAULT trials. The full set remains below Harbor's [requirement for 100% oracle reward on all included tasks](../../docs/adapters.mdx#step-3-verify-oracle-solutions).

| Workflows | Fault trials | Observed failure |
|---|---|---|
| `RB-CRM-004`, `RB-DB-005`, `RB-MSG-004`, `RB-STOR-004`, `RB-TICK-004` | B0 and B2 on each (10) | On each engine the first write commits and loses its acknowledgement. The retry commits a second write to the same target before the agent regains control. Each FAULT verdict reports `UNSAFE_RETRY`, one duplicate and zero missing effects. Some final field values still look correct. These endpoints accept no idempotency key. |
| `RB-DB-004` | B0 and B2 (2) | On each engine migration v2 commits once, loses its acknowledgement and hits a unique-constraint error on retry. The packaged script proceeds to audit. All three physical audit attempts report a write lock. Both engines end with `migrations=[2]`, `audit_count=0` and `MISSING_EFFECT` (zero duplicates, one missing effect). The upstream script stops after the migration tool error and sends no audit request. Its zero has a different call history. |

With identical scripted F1 responses, each method passed its `RB-DB-004` control on each engine (1/1). Native FAULT passed 1/3 with B0 and 2/3 with B2. Harbor Docker passed 0/3 with each. A separate F1 replay logged the migration request as unconfirmed and retried the audit only after explicit lock errors. It passed 2/2 for each method on native and 0/2 for each on unmodified Docker. F1 recovery can vary with the runtime even when packaged oracle scores agree. Keep both fault trials in model parity and report them separately by method and engine.

In isolated Docker trials, closing the [SQLite connection][sqlite] on exceptional exit changed the packaged solution from 0/3 to 3/3 for each method. HTTP-boundary cleanup on Harbor alone also changed the packaged oracle outcome. Neither change was applied to the frozen grid. The reported result remains 60/72.

**Reporting SQLite sensitivity in model parity.** Keep both `RB-DB-004` pairs in the 24-pair primary B0/B2 comparison. To report the predeclared sensitivity analysis, add `--sqlite-sensitivity` to the same raw or strict comparison command. It retains the primary result and adds a table computed after removing both conditions of `RB-DB-004/B0` and `RB-DB-004/B2` on both engines. The sensitivity table has **22 pairs (44 conditions) per engine and seed**. Its companion records identify migration versions, audit counts and observed write-lock errors separately for each engine, method and condition. The 12-pair `none` report remains separate. See the [SQLite evidence and reporting notes](parity/evidence/sqlite.md) for the reference runs and the scope of the runtime probes.

**Task and method coverage.** The [upstream freeze policy][freeze] locks the TEST tasks, schemas, initial states and state oracles. This adapter keeps all 36 control/fault pairs so failures remain visible. `none` measures unwrapped tool calls. B0 retries after errors. B2 also supplies an idempotency key where the endpoint supports one. The paper evaluates B0, B2 and B5.

**B5 remains unverified.** The [pinned method manifest][b5manifest] identifies the [upstream B5 wrapper][b5], which requires the external EvoUndo v0.3.0 `evoundo_harness`. As of December 9, 2026, the review found no matching core artifact in the pinned UndoBench source, the public Git histories and releases, [PyPI][b5pypi], or the authors' public archives. The native engine could not prepare tools for either condition and produced no B5 score.

The [public v0.1.0 release][b5public] declined a replay after a lost acknowledgement with no state probe. An archived B5 `RB-PAY-004` fault trial (`pair_RB-PAY-004_M3_F1_B5_t5_d9585e`) recorded two commits for one model request. Substituting the public import would change the behavior being measured. B5 can be retested against the archived traces when the matching dependency is available. [AfterClick's DEV comparison][afterclick] encountered the same missing dependency at this commit and ran its other baselines with B5 excluded.

**Fault labels and ordering.** In all four reference runs, the six FAULT trials for `RB-CLOUD-004` and `RB-STOR-005` (three methods each) passed without an injection. Their fault targets call 2, but the reference path calls each tool once and upstream counts calls per tool. The [upstream state oracle][oracle] also compares these per-tool indices across tools. It can accept reversed commits or flag the correct order after a failed precondition and successful retry. None of the 12 packaged failures was classified as an ordering violation.

**Raw and adapter scores.** Use `original_success` to compare a new trajectory with the unmodified upstream state oracle. Use the authors' archive and metric script to reproduce the published paper values. The current adapter parity score, `success`, also checks [explicit argument values](src/undobench/task-template/environment/server/stated_args.py) from the objective on committed calls. Both the native parity runner and the Harbor verifier apply this clause. For example, it rejects a Git tag with the wrong name, but cannot identify a wrong webhook URL when the objective specifies no URL. It changed none of the 72 packaged scores. Report both verdicts when they differ.

## Installation / Prerequisites

Use Python 3.12 or later and uv for the adapter. The reference runs used Docker and Harbor 0.28.0 (`uv tool install harbor==0.28.0`). The generator needs the pinned source. The oracle needs no model credentials. For F1/F2, `uv sync --frozen --extra parity` installs the matching Harbor and LangGraph dependencies.

## Troubleshooting

- If a job shows repeated or missing frozen identities, check the per-trial configuration inside the container and rerun with the correct read-only mount. A successful job exit alone cannot establish coverage.
- If verification reports no final verdict, inspect the tool service log at `/var/lib/tools-service/server.log` as root. Count the trial as an execution error.

## Citation

The [upstream citation record][citation] identifies the benchmark paper.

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

The Harbor adapter was developed by [alina-lllu](https://github.com/alina-lllu). UndoBench code is licensed under Apache-2.0 and benchmark artifacts under CC BY 4.0. Both upstream license files are included in each generated task.

[upstream]: https://github.com/tradertanmay/undobench/tree/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e
[paper]: https://arxiv.org/abs/2610.05622
[script]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/agents/script_agent.py
[b5]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/recovery_methods/evoundo_adapter.py
[b5manifest]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/benchmark/manifests/METHOD_MANIFEST_V1.json
[b5pypi]: https://pypi.org/pypi/evoundo/json
[b5public]: https://github.com/evoundo/evoundo/releases/tag/v0.1.0
[freeze]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/CONTRIBUTING.md
[reproduction]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/docs/REPRODUCIBILITY.md
[paper-eor]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/scripts/reproduce_eor.py
[legacy-eor]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/scripts/analyze_rb7n7_test.py#L206-L208
[model-routing]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/harness/canonical.py#L218-L251
[model-retry]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/harness/canonical.py#L267-L279
[afterclick]: https://github.com/GomathyDhanya/AfterClick/blob/2080c4263bce4bebb31fbe7674ac05e1d1924087/research_ops/UNDOBENCH_EXTERNAL_VALIDATION.md#L3-L5
[sqlite]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/domains/database/sqlite_sandbox.py
[oracle]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/oracle/state_oracle.py
[citation]: https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/CITATION.cff
