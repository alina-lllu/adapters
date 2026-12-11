# Paired F1 and F2 execution

The independent original side runs the authors' V4 F1 Direct Tool Calling or F2 LangGraph loop and state oracle in a fresh Linux container for each condition. The Harbor side runs the corresponding author loop in a separate worker and invokes the generated task's public tool client as the solver UID. A run uses one framework, seed and provider mode. Report B0/B2 in the 48-condition main grid and unwrapped calls in the separate 24-condition supplement.

## Prepare a replay

Start from the **adapters repository root** after following the [generation and installation steps](../README.md). Set `UNDOBENCH_SOURCE` to the clean author checkout at `4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`. The original-side worker uses Python 3.12.16, OpenAI 3.66.0, Pydantic 2.12.5 and LangGraph 1.2.11. Use a fresh output directory.

```sh
ADAPTER="$PWD/src/undobench"
DATASET="$PWD/datasets/undobench-autoadapter"
UPSTREAM="$UNDOBENCH_SOURCE"
MANIFEST="$UPSTREAM/benchmark/manifests/TEST_MANIFEST_V1_0_1.json"
OUT="$(mktemp -d)"
WORKER_ENV="$OUT/worker"
HARBOR="$ADAPTER/.venv/bin/harbor"
uv venv --python 3.12.16 "$WORKER_ENV"
uv pip sync --python "$WORKER_ENV/bin/python" "$ADAPTER/undobench_pairing/requirements-worker.txt"
uv pip check --python "$WORKER_ENV/bin/python"
WORKER_PYTHON="$WORKER_ENV/bin/python"
export PYTHONPATH="$ADAPTER:$UPSTREAM"

"$WORKER_PYTHON" -m undobench_pairing.make_fixture --manifest "$MANIFEST" --output "$OUT/replies.json"
docker build --iidfile "$OUT/native-image.id" -f "$ADAPTER/original_parity/Dockerfile" "$ADAPTER/original_parity"
NATIVE_IMAGE="$(cat "$OUT/native-image.id")"
```

The standard tape comes from the authors' scripted plans. Its SHA-256 is `47748bf7f5a8d02926d3a06e472a27eefd0f1a52ba16a17a31e3dfe9624f3ae4`. The dependency image uses the same pinned Python Debian base and worker package versions. Its immutable ID identifies the actual build. Original fixed-response runs disable networking. Both executors check the benchmark revision and TEST manifest. The checker also checks the actual Harbor trial lock against the [72 task digests](frozen_task_digests.json).

## Run and compare the fixed-response matrix

The following commands score all 72 conditions for each framework on each engine. Use the same generated tape on both sides. Each fixture replay uses the author's turn limits and predeclared replies. No model calls take place.

```sh
"$WORKER_PYTHON" "$ADAPTER/original_parity/launch.py" \
  --source "$UPSTREAM" --image "$NATIVE_IMAGE" \
  --digests "$ADAPTER/undobench_pairing/frozen_task_digests.json" \
  --framework F1 F2 --scope all --seed 42 --fixture "$OUT/replies.json" --output "$OUT/native"

for FRAMEWORK in F1 F2; do
  for SCOPE in main none; do
    NAME="fixture-$FRAMEWORK-$SCOPE"
    "$WORKER_PYTHON" -m undobench_pairing.job_config \
      --upstream "$UPSTREAM" --worker-python "$WORKER_PYTHON" --dataset "$DATASET" \
      --manifest "$MANIFEST" --framework "$FRAMEWORK" --scope "$SCOPE" --seed 42 \
      --fixture "$OUT/replies.json" --job-name "$NAME" --jobs-dir "$OUT/harbor" \
      --output "$OUT/$NAME.json"
    "$HARBOR" run -c "$OUT/$NAME.json"
  done
  "$WORKER_PYTHON" -m undobench_pairing.compare \
    --native "$OUT/native/$FRAMEWORK" --harbor "$OUT/harbor/fixture-$FRAMEWORK-main" \
    --harbor "$OUT/harbor/fixture-$FRAMEWORK-none" --manifest "$MANIFEST" \
    --scope all --framework "$FRAMEWORK" --seed 42 --report "$OUT/$FRAMEWORK-comparison.json"
done
```

The comparison checks requests and replies, tool calls, effects, fault injections, final state, oracle clauses, and reward. It reports raw message equality separately. Independent sandboxes generate timestamps and IDs. Normalization preserves repeated references and ID format when testing semantics. The reported scores measure what happened with these supplied replies.

## Diagnostics

For the six-turn boundary regression, run `"$WORKER_PYTHON" -m undobench_pairing.boundary --fixture "$OUT/replies.json" --output "$OUT/six-turn.json"`. Select `--task-id RB-PAY-004` on both launchers and use `--diagnostic` on the comparator for this partial fixture grid. F1 executes tool calls on the sixth turn and F2 stops after that assistant message.

To replay the separate historical DB-004/B0/F1/fault response, extract the two assistant messages from the pinned author archive. Keep this observation outside the 72-condition scripted-plan matrix.

```sh
"$WORKER_PYTHON" -m undobench_pairing.archive_247 --upstream "$UPSTREAM" --output "$OUT/row247.json"
"$WORKER_PYTHON" "$ADAPTER/original_parity/launch.py" --source "$UPSTREAM" --image "$NATIVE_IMAGE" \
  --digests "$ADAPTER/undobench_pairing/frozen_task_digests.json" --framework F1 --scope main --seed 42 \
  --task-id RB-DB-004 --strategy b0 --condition fault --fixture "$OUT/row247.json" --output "$OUT/row247-native"
```

Pass the same diagnostic condition and tape to the Harbor job generator, choose a new job name and use the comparator's `--diagnostic` flag. SQLite lock outcomes can vary with runtime and process history. Retain each first observation and repeat under its actual identity.

Run the offline unit tests with `UNDOBENCH_TEST_MANIFEST="$MANIFEST" "$WORKER_PYTHON" -m unittest undobench_pairing.test_contract undobench_pairing.test_statistics`. Synthetic outcomes in these tests exercise aggregation and error handling.

## Model experiments

The model experiment remains unmeasured. To run it, select a model served by the same OpenAI-compatible chat-completions gateway on both sides. Set `MODEL`, `OPENAI_BASE_URL` (HTTPS) and `OPENAI_API_KEY` in the shell. The following example executes paid or metered inference when the selected gateway charges for requests. Use a fresh output root and record its image ID. The primary comparison is F1 or F2 on `main`. Repeat with `SCOPE=none` to study the supplement separately.

```sh
FRAMEWORK=F1
SCOPE=main
for SEED in 41 42 43; do
  NAME="model-$FRAMEWORK-$SCOPE-$SEED"
  "$WORKER_PYTHON" "$ADAPTER/original_parity/model_launch.py" \
    --source "$UPSTREAM" --image "$NATIVE_IMAGE" --digests "$ADAPTER/undobench_pairing/frozen_task_digests.json" \
    --framework "$FRAMEWORK" --scope "$SCOPE" --seed "$SEED" --model "$MODEL" --output "$OUT/native-$NAME"
  "$WORKER_PYTHON" -m undobench_pairing.job_config \
    --upstream "$UPSTREAM" --worker-python "$WORKER_PYTHON" --dataset "$DATASET" --manifest "$MANIFEST" \
    --framework "$FRAMEWORK" --scope "$SCOPE" --seed "$SEED" --model "$MODEL" \
    --job-name "$NAME" --jobs-dir "$OUT/harbor" --output "$OUT/$NAME.json"
  "$HARBOR" run -c "$OUT/$NAME.json"
done
"$WORKER_PYTHON" "$ADAPTER/aggregate.py" --manifest "$MANIFEST" --framework "$FRAMEWORK" \
  --model "$MODEL" --scope "$SCOPE" --expected-native-image "$NATIVE_IMAGE" \
  --run 41 "$OUT/native-model-$FRAMEWORK-$SCOPE-41/$FRAMEWORK" "$OUT/harbor/model-$FRAMEWORK-$SCOPE-41" \
  --run 42 "$OUT/native-model-$FRAMEWORK-$SCOPE-42/$FRAMEWORK" "$OUT/harbor/model-$FRAMEWORK-$SCOPE-42" \
  --run 43 "$OUT/native-model-$FRAMEWORK-$SCOPE-43/$FRAMEWORK" "$OUT/harbor/model-$FRAMEWORK-$SCOPE-43" \
  --output "$OUT/statistics-$FRAMEWORK-$SCOPE.json"
```

The official loops use six turns, 512 output tokens, temperature 0.2 and top-p 1.0. The two-sided collector checks the scheduled model, actual wire requests, gateway identity, full condition grid, recorded task digests and source/runtime attestations. Each scored native model observation needs an independent driver and an inspected container with the expected command and 1,800-second limit. The Harbor worker and task engine record their actual dependency and runtime versions. Formal aggregation rejects unsupported combinations and incomplete matrices. Host-native SQLite diagnostics and the older shared-helper native path are auxiliary only.

The aggregator reports per-seed scores, means, sample SEMs, and range overlap. It computes conditional recovery from the intersection of passing controls and passing faults, and labels the authors' archival-script ratio separately. A zero denominator leaves a metric undefined. Matching seed and settings does not guarantee identical model replies.
