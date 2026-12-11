# Run original UndoBench independently

The fixed-response launcher starts a fresh Linux container for each workflow, method, condition and framework. The original worker imports the author checkout and runs its F1 or F2 loop, paired runner and state oracle. The mounted inputs are read-only and the fixture container has no network. No generated task, Harbor verifier or host-side comparison module enters the condition process. Optional Harbor digests are attached by the host after the original score is recorded.

Use the [paired guide](../undobench_pairing/README.md) to install the worker, generate the tape from public upstream data and run the complete original and Harbor grids. To run just the original side, prepare the variables and the image in that guide, then run this from the adapters repository root.

```sh
"$WORKER_PYTHON" "$ADAPTER/original_parity/launch.py" \
  --source "$UPSTREAM" --image "$NATIVE_IMAGE" \
  --digests "$ADAPTER/undobench_pairing/frozen_task_digests.json" \
  --scope all --framework F1 F2 --seed 42 \
  --fixture "$OUT/replies.json" --output "$OUT/original"
```

The output path must be new. `raw/F1` and `raw/F2` hold requests, replies, effects and original verdicts. Framework directories at the output root contain copies with comparison metadata. The `audit` directory records container inspections. Building the dependency image on another host can change its Docker image ID. Record the ID you actually used and keep it fixed across matched repeats.

To investigate DB-004 without adding repeat observations to the main matrix, pass `--task-id RB-DB-004` and a fresh output directory for each repeat. To replay the historical F1/B0/fault row 247, use the archive extraction command in the paired guide. The extractor checks both the source archive and the row hash.

For model runs, use `model_launch.py`. It validates the exact Docker command against the scheduled workflow, framework, strategy, condition, seed and model before permitting any inference. It supplies the credential through stdin and requires a read-only root, UID 999, expected resource limits and read-only mounts. Use the same explicit HTTPS gateway, model ID and seed on both engines. Requests and replies can contain private content. Review outputs before sharing them.

The model launcher applies a 1,800-second deadline from Docker attach until the worker exits. A timeout is unscored. Harbor applies 1,800 seconds to the agent phase and a separate verifier limit. The fixed-response original launcher uses a 600-second diagnostic deadline. A local test exercises the model timeout path without creating a container or making an inference request.

```sh
"$WORKER_PYTHON" "$ADAPTER/tests/test_model_timeout.py" "$UPSTREAM" "$ADAPTER/original_parity"
```
