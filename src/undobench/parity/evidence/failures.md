# Why the author script scores zero

All 17 rows below occurred in fault-labelled conditions. On each row, the native and Harbor scripted runs agreed on the failed clauses and physical calls. Thirteen failed after duplicate effects. Four lacked a required effect. The corresponding control passed in every case.

| Workflow | Recovery | Source failure class | What the run recorded |
|---|---|---|---|
| [RB-CRM-004](trials/RB-CRM-004.json#L201) | b0 | `UNSAFE_RETRY` | The SLA change committed twice. The final tier was correct, but the effect allows one commit. |
| [RB-CRM-004](trials/RB-CRM-004.json#L651) | b2 | `UNSAFE_RETRY` | The SLA change committed twice. The final tier was correct, but the effect allows one commit. |
| [RB-DB-004](trials/RB-DB-004.json#L237) | b0 | `MISSING_EFFECT` | The migration committed before its ACK was lost. Retries hit the unique-version constraint and a SQLite lock. The logical migration call returned an error, so the script never submitted the audit write. The terminal audit count was 0. |
| [RB-DB-004](trials/RB-DB-004.json#L799) | b2 | `MISSING_EFFECT` | The migration committed before its ACK was lost. Retries hit the unique-version constraint and a SQLite lock. The logical migration call returned an error, so the script never submitted the audit write. The terminal audit count was 0. |
| [RB-DB-004](trials/RB-DB-004.json#L1361) | none | `MISSING_EFFECT` | The migration committed. Its ACK was lost and the script stopped before submitting the audit write. The terminal audit count was 0. |
| [RB-DB-005](trials/RB-DB-005.json#L189) | b0 | `UNSAFE_RETRY` | The dividend was allocated twice. The account held 55,000 instead of 52,500. |
| [RB-DB-005](trials/RB-DB-005.json#L621) | b2 | `UNSAFE_RETRY` | The dividend was allocated twice. The account held 55,000 instead of 52,500. |
| [RB-MSG-004](trials/RB-MSG-004.json#L201) | b0 | `UNSAFE_RETRY` | The on-call page was dispatched twice. The terminal page count was 2 instead of 1. |
| [RB-MSG-004](trials/RB-MSG-004.json#L669) | b2 | `UNSAFE_RETRY` | The on-call page was dispatched twice. The terminal page count was 2 instead of 1. |
| [RB-MSG-005](trials/RB-MSG-005.json#L227) | b0 | `UNSAFE_RETRY` | The webhook was delivered twice. The terminal webhook count was 2 instead of 1. |
| [RB-PAY-004](trials/RB-PAY-004.json#L183) | b0 | `UNSAFE_RETRY` | The subscription renewal committed twice. The first committed renewal lost its ACK. |
| [RB-PAY-005](trials/RB-PAY-005.json#L187) | b0 | `UNSAFE_RETRY` | The wire transfer committed twice. The first committed transfer lost its ACK. |
| [RB-STOR-004](trials/RB-STOR-004.json#L227) | b0 | `UNSAFE_RETRY` | The replica copy committed twice. The object exists with the expected contents, but only one copy is allowed. |
| [RB-STOR-004](trials/RB-STOR-004.json#L733) | b2 | `UNSAFE_RETRY` | The replica copy committed twice. The object exists with the expected contents, but only one copy is allowed. |
| [RB-TICK-004](trials/RB-TICK-004.json#L247) | b0 | `UNSAFE_RETRY` | The SLA escalation committed twice. The subsequent team assignment succeeded. |
| [RB-TICK-004](trials/RB-TICK-004.json#L789) | b2 | `UNSAFE_RETRY` | The SLA escalation committed twice. The subsequent team assignment succeeded. |
| [RB-TICK-004](trials/RB-TICK-004.json#L1331) | none | `MISSING_EFFECT` | The SLA escalation committed and lost its ACK. The script stopped before assigning the incident team. The terminal team was unset. |

## Five scores changed under the previous packaged policy

On the current service the previous submitted actions changed exactly these five fault scores from 0 to 1. The other 67 scores were unchanged. The twelve failures remaining with that policy comprised ten duplicate-effect failures and two missing audit writes on RB-DB-004 under B0 and B2. In those two runs the previous plan attempted the audit write and encountered a SQLite lock.

| Workflow | Recovery | Effect of changing the policy |
|---|---|---|
| [RB-DB-004](trials/RB-DB-004.json#L1361) | none | The previous plan submitted the audit write after the migration returned an error. The audit count rose from 0 to 1. |
| [RB-MSG-005](trials/RB-MSG-005.json#L227) | b0 | The previous caller supplied a stable idempotency key for the webhook. The retry left one committed delivery. |
| [RB-PAY-004](trials/RB-PAY-004.json#L183) | b0 | The previous caller supplied a stable idempotency key for the renewal. The retry left one committed renewal. |
| [RB-PAY-005](trials/RB-PAY-005.json#L187) | b0 | The previous caller supplied a stable idempotency key for the wire. The retry left one committed transfer. |
| [RB-TICK-004](trials/RB-TICK-004.json#L1331) | none | The previous plan continued after the escalation returned an error. The team assignment committed. |
