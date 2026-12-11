# UndoBench reference runs

The upstream scripted policy and the current Harbor Docker Oracle passed the same 55 of 72 frozen conditions. The previous packaged policy passed 60. Sending its recorded calls to the current service reproduced all 60, including the same five additional passes. Harbor NOP passed none. These runs used no model inference.

| Scope | Upstream script | Current Harbor Oracle | Previous packaged in Harbor Docker | Previous actions on current service | Current Harbor NOP |
|---|---:|---:|---:|---:|---:|
| B0/B2 primary | 33/48 | 33/48 | 36/48 | 36/48 | 0/48 |
| Unwrapped supplement | 22/24 | 22/24 | 24/24 | 24/24 | 0/24 |
| Control | 36/36 | 36/36 | 36/36 | 36/36 | 0/36 |
| Fault-labelled | 19/36 | 19/36 | 24/36 | 24/36 | 0/36 |
| All | **55/72** | **55/72** | **60/72** | **60/72** | **0/72** |

## Inspect a condition

Start with the [72 scores](scores.md) or the [17 failures and five policy changes](failures.md). Each row links to its record. The source labels distinguish the upstream CLI, the current Docker trial, the previous packaged Docker trial and the current local service replay. For the current jobs, the [Oracle result](harbor-jobs/oracle-result.json) and [NOP result](harbor-jobs/nop-result.json) are original job-level files. The [console excerpt](harbor-console.txt) reproduces their captured summary tables. Each job completed 72 trials with zero errors, cancellations or retries.

For each native trajectory and current Docker Oracle verdict, the twelve [workflow files](trials) give the two sets of eight Boolean clauses separately. They map the upstream CLI's `overall_success` to the Harbor verifier's `overall_recovery_correct`. Both fields record the source rule. The seven other names are unchanged. The files also retain the failure class, missing and duplicate counts, and each side's violation text. In 14 native records the upstream CLI added execution-error text, including some passing rows. Boolean verdicts and observed effects agreed on all 72.

The matching observations are stored once per condition. A logical call lists the caller's arguments before the recovery wrapper acted. Its physical calls include all attempts, exact arguments, target, operation, commit flag, ACK flag and error. The source records contain 116 physical calls from the scripted policy on each side. Each side's SHA-256 over those eight fields is published. The terminal state removes only generated page/delivery IDs and their timestamps in the messaging workflows. This normalization affected 12 cross-engine state comparisons. Both hashes of the unmodified states are retained. The injection list keeps the tool, trigger index, boundary and perturbation. It omits the raw output context, which can contain generated IDs.

Thirty of the 36 fault-labelled scripted conditions actually injected a fault. RB-CLOUD-004 and RB-STOR-005 did not reach an injection under any of the three strategies. NOP executed no calls and triggered no faults in all 72 conditions. Physical evidence and source scores were retained even where a solver saw an error after its only required effect had already committed.

The previous packaged policy section records the logical input, physical attempts and terminal state observed on the previous Docker adapter and on the current service. Both sides' physical call hashes are included. A replay creates a new process per condition. That experiment used macOS, Python 3.12.14 and SQLite 3.53.1. It did not launch additional Harbor Docker jobs.

## Reproduce the runs

Use a checkout of this PR and a separate checkout of [upstream UndoBench](https://github.com/tradertanmay/undobench/tree/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e). The adapter and upstream projects both have a CLI named `undobench`. Run each command in the project specified below. The source revision, dataset manifest digest, three native trajectory hashes, job IDs, original job hashes and service runtime versions are in [provenance.json](provenance.json).

From the PR repository root, choose a new output directory for these runs. The following commands require Git, uv and a working Docker engine.

```sh
ROOT="$(pwd)"
OUT="$(mktemp -d)"
git clone https://github.com/tradertanmay/undobench.git "$OUT/upstream"
git -C "$OUT/upstream" checkout --detach 4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e

# Native author-script trajectories, one pair per workflow per strategy
for strategy in naive idempotency none
do
  uv run --project "$OUT/upstream" undobench run --split test --recovery "$strategy" \
    --workers 1 --seeds 42 --allow-frozen-test-execution --output "$OUT/native"
done

# Generate the full grid and run both built-in Harbor agents
uv run --locked --project "$ROOT/src/undobench" undobench --source "$OUT/upstream" \
  --output-dir "$OUT/undobench-autoadapter"
for agent in oracle nop
do
  uv run --locked --project "$ROOT/src/undobench" harbor run -p "$OUT/undobench-autoadapter" \
    -a "$agent" -e docker -n 2 --max-retries 0 --force-build -y \
    --jobs-dir "$OUT/jobs" --job-name "undobench-$agent"
done

EVIDENCE="$ROOT/src/undobench/parity/evidence"
python3 "$EVIDENCE/verify.py" --native "$OUT/native" \
  --oracle-job "$OUT/jobs/undobench-oracle" --nop-job "$OUT/jobs/undobench-nop"
uv run --locked --project "$ROOT/src/undobench" python -B "$EVIDENCE/replay_previous.py" \
  "$OUT/undobench-autoadapter"
```

To check only the published bundle, run `python3 src/undobench/parity/evidence/verify.py` from the repository root. The checker validates [SHA256SUMS](SHA256SUMS), the complete grid, per-row score agreements, physical-call hashes, the five changed conditions and the original Harbor result summaries. Optional fresh-run checks compare task identity, digest, verdict clauses, physical calls and normalized terminal state. Trial UUIDs, byte hashes of fresh result files and timestamps can change on a rerun. The [previous PR revision](https://github.com/alina-lllu/adapters/tree/7b539f476b9e251c39f057b66d02142298a9ee69/src/undobench) contains that adapter's code and its [published native/Docker reference cells](https://github.com/alina-lllu/adapters/blob/7b539f476b9e251c39f057b66d02142298a9ee69/src/undobench/parity/evidence/reference_cells.csv).

## Limits of the comparison

- The previous adapter added a check on explicit task arguments. In a separate RB-PAY-005/B0/control probe, transferring 500000 cents passed both adapters. The simulated transfer of 500001 cents also committed. The source rule returned 1 on both, the previous adapter returned 0 and the current adapter returned 1. The four action and reward records appear in [diagnostics.json](diagnostics.json).
- Strictly offline fixed replies at seed 42 gave 57/72 per framework for both F1 and F2 on the previous and current adapters. The previous adapter's host-side loop drove isolated Docker task services. The current side used retained Harbor Docker trials. Normalized behavior agreed in all 144 pairs, while the complete request sequences matched byte-for-byte in 51/72 per framework. These results cover that input tape only.
- Of 98 selected archived conditions, the historical reward, fresh original action replay and generated-service replay agreed on 96. The two exceptions, archive lines 247 and 319, both involve RB-DB-004/B0/fault. On row 247 the archived/native/service scores were 1/1/0. On row 319 they were 1/0/0. SQLite locking and connection lifetime remain a reproducibility limitation. No SQLite patch is applied.
- The 48 B0/B2 conditions cover the primary comparison. The 24 unwrapped conditions are supplementary. B5 was excluded because the separate EvoUndo v0.3.0 core needed by the pinned [upstream wrapper](https://github.com/tradertanmay/undobench/blob/4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e/recoverbench/recovery_methods/evoundo_adapter.py) was unavailable. Formal matched model runs, costs, cloud evaluation and registry publication remain pending.
