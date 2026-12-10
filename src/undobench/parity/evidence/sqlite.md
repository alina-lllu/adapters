# SQLite sensitivity in the frozen TEST split

The counts below come from four completed reference runs at upstream commit
`4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e`. Each policy ran on native UndoBench and on
Harbor Docker. The upstream scripted agent stops on a tool error. The packaged oracle
continues through its plan. Neither policy calls a model.

## Frozen rewards

Each entry counts passing conditions divided by conditions run. A pair is the CONTROL and
FAULT condition for one workflow and recovery method on the same engine. The sensitivity
column drops the two complete `RB-DB-004` pairs with B0 and B2 on **both** engines.
`RB-DB-005` stays in. The full-grid and primary scores retain every original trial.

| Reference policy | Engine | Frozen full grid (36 pairs) | B0/B2 paper overlap (24 pairs) | B0/B2 SQLite sensitivity (22 pairs) | Separate none baseline (12 pairs) |
|---|---|---:|---:|---:|---:|
| Upstream scripted | Native | 55/72 | 33/48 | 31/44 | 22/24 |
| Upstream scripted | Harbor | 55/72 | 33/48 | 31/44 | 22/24 |
| Packaged oracle | Native | 60/72 | 36/48 | 34/44 | 24/24 |
| Packaged oracle | Harbor | 60/72 | 36/48 | 34/44 | 24/24 |

Every CONTROL passed. In the primary comparison, the scripted policy passed 9/24 FAULT
conditions, split into 3/12 B0 and 6/12 B2. The packaged oracle passed 12/24, split into
6/12 for each method. With the two SQLite pairs removed, those FAULT rates become 9/22
and 12/22. Each side of the separate none baseline has 10/12 and 12/12 FAULT passes
respectively. There is no SQLite exclusion in the none baseline. B5 is outside these
four reference runs. These are binary trial rewards. Reproducing the paper's model EOR
requires the authors' archived model traces and their semantic-effect calculation.

The [per-condition CSV](reference_cells.csv) contains the four observations for each of the
72 frozen conditions. It projects scores, fault classifications, effect counts and database
diagnostics from the two [verified native/Harbor comparisons](../compare_reference_trials.py).
It omits prompts, tool arguments, paths and generated identifiers. Filter by policy and
engine before summing `reward`. The [offline test](../../tests/test_sqlite_sensitivity.py)
recomputes all four columns.

## Database state and write locks

The following entries hold on both native and Harbor in these reference runs. The CSV lists
the observations separately for every engine, method and condition. Lock entries count
physical calls with the recorded error `database is locked`. An empty list means no such
error appeared in the effect log. The trial did not probe whether a lock was held at exit.

| Workflow | Method and condition | Migrations | Audit count | Lock errors on upstream script | Lock errors on packaged oracle |
|---|---|---|---|---|---|
| RB-DB-004 | B0, B2 and none CONTROL | [2] | 1 | 0 | 0 |
| RB-DB-004 | B0 and B2 FAULT | [2] | 0 | Migration call 3 | Migration call 3 and audit calls 1, 2 and 3 |
| RB-DB-004 | none FAULT | [2] | 0 scripted, 1 packaged | 0 | 0 |
| RB-DB-005 | B0, B2 and none, CONTROL and FAULT | [] | 0 | 0 | 0 |

In the two affected FAULT conditions the first migration committed and lost its
acknowledgement. The second physical migration hit the primary-key constraint and
the third saw a write lock. The scripted agent stopped. The packaged oracle submitted
the audit request and all three physical writes failed. The DB-005 B0/B2 failures
instead involved duplicate business effects.

For a future model run, use `parity/compare_runs.py --sqlite-sensitivity` with one
`--run ORIGINAL_DIR HARBOR_JOB` per seed as described in the [adapter README](../../README.md).
Keep the same framework, model and scoring convention. The tool validates the primary
24 pairs, computes the same paired metrics on the remaining 22, and emits each database
trial's final migrations, audit count and physical lock errors for both engines.
A missing database trajectory or mismatched pair identity prevents the sensitivity report.
Use a separate comparison with `--methods none` for the unwrapped baseline.

## Shared patch evaluated separately

The [candidate patch](sqlite-exception-close.patch) moves the existing close into a
`finally` block in `apply_schema_migration`. This releases the failed transaction on a
duplicate insert while preserving the first committed migration. The upstream git object
and all 72 generated frozen task copies had SHA-256
`aea588567b23da323480463f6fccc8124a1a33578f9d1a313969ef77397a43fb`.
The patched native module and the read-only Docker overlay had SHA-256
`7a7ce1a00fd4c1e6f0957929182fbefc980f5be44aa704d2671c673b1c5d581d`.

| RB-DB-004 FAULT replay | Native B0 | Harbor B0 | Native B2 | Harbor B2 |
|---|---:|---:|---:|---:|
| Frozen, fixed F1 responses | 1/3 | 0/3 | 2/3 | 0/3 |
| Shared patch, same fixed F1 responses | 1/1 | 1/1 | 1/1 | 1/1 |
| Shared patch, packaged oracle | 1/1 | 3/3 | 1/1 | 3/3 |

The fixed-response F1 replay used a deterministic provider fixture. The packaged policy
executed its ordinary plan. Each [patched FAULT trial](candidate_trials.csv) recorded one
injection, four physical calls, two commits, `migrations=[2]`, `audit_count=1` and zero
write-lock errors. The raw-record digest identifies the native replay record or Harbor
verifier verdict used for the projection. The two duplicate migration attempts still
reported the primary-key error. The subsequent audit committed on its first attempt.
Only these targeted trials were scored with the shared patch. The adapter generator
still packages the frozen SQLite file.

To reproduce the resource check locally, point `UPSTREAM` at the pinned checkout and
`DATASET` at the generated 72-task dataset. From the adapter directory run

```sh
python -B parity/evidence/probe_sqlite_patch.py --upstream "$UPSTREAM" --dataset "$DATASET"
```

The probe checks the frozen and candidate hashes and applies the patch only in temporary
copies. While it retains the duplicate-insert exception, a second connection attempts
`BEGIN IMMEDIATE` with zero wait. The frozen module reports a lock and the patched
module acquires and rolls back the transaction. Both snapshots still have migration 2
and zero audits because this probe never requests an audit. It exercises both source
copies under the local interpreter. The table above reports the separate native
and Docker scoring experiments. A future benchmark revision would need its own version,
the same change on both engines, and new runs to obtain full-grid scores.
