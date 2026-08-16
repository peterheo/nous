# Gmail Reservation Discovery Repair

Date: 2026-08-15

## Incident

The operator asked Nous to find restaurant reservation emails from the last
two weeks and add them to Calendar. Production task `task_97cd66b9` completed
after one Gmail call and claimed there were none. Its only query was:

```text
restaurant reservation newer_than:14d
```

That evidence could not support the answer. Gmail treats adjacent bare terms
as literal AND terms, so the query required both guessed words somewhere in a
message. It was not a semantic search over the requested time window.

Three completeness defects were visible behind that query:

1. `harness.tools.observation.drop_redacted_results` removed an entire
   `results[]` row whenever the detector matched its serialized form. For the
   Gmail bridge's fixed metadata projection, an opaque sender value could
   therefore erase the fact that the message matched.
2. Some values were safe when scanned alone but crossed the entropy threshold
   only inside JSON punctuation. Redacting raw fields alone still left those
   rows vulnerable to the generic final scan.
3. `truncated: true` was documented by the bridge but was not part of the
   agent's universal execution contract, so a maximum-size prefix could still
   be used as evidence of absence.

The first evidence pass stayed inside the then-ratified Primary-only boundary,
so it could not yet test the category filter itself. Once the operator named
Can Solé and authorized one cross-category Inbox diagnostic, that boundary was
proved to be a fourth independent defect for this goal: Gmail labels both
expected confirmations `CATEGORY_UPDATES`.

## Repair

`servers/gmail_bridge.py` now tells the planner, within the runtime's 500-byte
catalog-description limit, that bare terms are literal AND terms. For
reservation discovery it names the bounded multilingual query
`(reservation OR reserva OR booking) newer_than:14d`, `max_results: 50`, and
the opt-in argument `include_updates:true`. If the result is truncated it names
Gmail's exact absolute split form, `after:YYYY/MM/DD before:YYYY/MM/DD`. The
generic execution contract in `harness/agent/schema.py` carries the prefix rule
for every listing tool.

`include_updates` is a strict boolean with default false and is rejected unless
a non-empty query is also supplied. True removes only
`-category:updates` from the provider query. Promotions, Social, Forums, spam,
and trash remain unreachable, and the external read remains confirmation-gated.

`harness/tools/gateway.py` adds one narrow observation exception for the exact
`mcp.gmail.list_messages` projection:

- the item must have exactly `from`, `label_ids`, `message_id`, `received_at`,
  `subject`, and `thread_id`, with the expected types;
- each known field is independently redacted;
- a singleton JSON serialization of each field is checked as well, and a
  wrapper-only match replaces that whole field;
- `redacted_fields` tells the caller which metadata is unavailable while
  preserving the remaining safe evidence and the fact that the row matched;
- the ordinary whole-result scanner runs afterwards; an unknown or expanded
  shape is never accepted by the exception and remains fail-closed.

No message body or attachment was added. Bulk listings still omit snippets,
and `get_message` remains an always-confirmed single-message metadata/snippet
read. No Gmail or Calendar write capability changed.

## Red-first verification

The new integration path uses the real durable action and gateway with a fake
MCP response. Regressions were observed before each repair for:

- a raw secret in `subject` deleting the message row;
- a secret in `label_ids` deleting the row;
- a value that becomes high-entropy only in its singleton JSON wrapper;
- catalog text that failed to disclose literal AND semantics and safe
  reservation discovery;
- the missing strict `include_updates` argument, its default Primary query,
  and the requirement that opting in leave every other category exclusion in
  place;
- catalog guidance that omitted both the multilingual OR and Gmail's valid
  absolute split syntax;
- an execution contract that allowed a truncated prefix to prove absence.

The green suite also proves that an unknown `snippet` field containing a
secret still drops the whole item, the secret never reaches a receipt or audit
payload, and redaction events carry only pattern names and counts.

Final offline gates:

- `pytest`: **692 passed, 10 deselected**;
- security suite in isolation: **119 passed**;
- provider contracts in isolation: **47 passed**;
- `ruff check .`: clean;
- `ruff format --check .`: 221 files already formatted.

## First-stage deployment and live proof

Before the final rebuild, `deploy/backup/nous-backup.sh` produced a WAL-safe
43,241,472-byte database backup at
`/var/backups/nous/daily/harness-20260815T220106Z.db` and mirrored it to
`/mnt/backup-disk/nous-backups/daily/harness-20260815T220106Z.db`. Nous rebuilt
and restarted successfully. The
deployed Gmail snapshot was acknowledged as:

```text
07bb626dbac68c781ad95f4b55f5503219d48fdc733cf0ee0067c017517c0ce2
```

Read-only production probes established the following:

- `task_53bed193` repeated a five-row date query that had exposed only four
  rows before the repair. It returned all five and preserved the formerly
  hidden row with `redacted_fields: ["from"]`.
- `task_258ee55e` showed the second boundary: the provider supplied 50 rows but
  a wrapper-only detector hit still left 49. The final singleton-wrapper
  repair closed it.
- `task_2527af79` then executed the intended natural discovery query,
  `newer_than:14d` with limit 50. Its receipt contained all 50 rows,
  `truncated: true`, and zero dropped results. Both formerly hidden rows were
  retained; their subjects were `Re: Givzey opportunity` and
  `Re: Expression Opportunity`, so neither was a restaurant reservation.
- `task_b3776666` supplied an untruncated adjacent date window. Deduplicating
  the two receipts yielded 68 metadata rows across July 31 through August 15
  (65 on or after August 1), with no recognizable restaurant sender or
  reservation subject.
- `task_35b0696c` ran an exact current-window reservation-platform/phrase OR
  query and returned zero, untruncated.
- `task_6fb9bba0` removed the received-date bound and searched `reservation`.
  Its 29 untruncated matches contained no current restaurant reservation; the
  only restaurant-like result was a January 2025 event inquiry.
- `task_c66f496a` broadened the no-date vocabulary. Its newest 2026 matches
  were interviews, appointments, insurance, and travel rather than restaurant
  reservations.

The natural probe stopped for approval before opening an apartment food-truck
announcement. That was not approved; the diagnostic task and the malformed
follow-up probe were cancelled. Every executed provider action was
`mcp.gmail.list_messages`. No message detail, Calendar operation, label change,
send, delete, or other external write occurred.

## Named-restaurant follow-up and final deployment

The operator supplied Can Solé and authorized one read-only search across the
other Inbox categories. The diagnostic used the same fixed six-field metadata
projection and the repaired redaction boundary, still excluded spam and trash,
and returned three untruncated matches. The two current restaurant rows were:

| Received UTC | Sender / subject | Gmail labels |
| --- | --- | --- |
| 2026-08-11 01:07 | Can Solé — `Confirmation of your reservation at Can Solé` | `IMPORTANT`, `CATEGORY_UPDATES`, `INBOX` |
| 2026-08-10 01:18 | Can Vallés — `Reserva confirmada a Can Vallés` | `CATEGORY_UPDATES`, `INBOX` |

This is why every Primary-only query returned zero: the UI-visible Inbox
messages are machine-labelled Updates. The bridge was changed to the bounded
opt-in described above rather than made an unrestricted mailbox reader.

Two prompt iterations were stopped without approving their bad pending calls:
one appended an English keyword to a date-only search and one generated
invalid absolute `newer_than:` / `older_than:` syntax. A third prefix probe
repeated its truncated query and was also cancelled. Those live failures drove
the final exact multilingual query and split-syntax catalog contract.

Controlled task `task_2edbda2f` then used
`(reservation OR reserva OR booking) newer_than:14d` with Updates enabled. It
returned 14 untruncated metadata rows, including both restaurants. Final
natural-language task `task_ce2c20d7` independently selected the same query and
`include_updates:true`, made one Gmail call, classified the listing, and
completed with exactly Can Solé and Can Vallés in its result.

The final WAL-safe backup is
`/var/backups/nous/daily/harness-20260816T023643Z.db`, 43,241,472 bytes, mirrored
under `/mnt/backup-disk/nous-backups/daily/`. The final acknowledged Gmail
listing snapshot is:

```text
a7b3dafadc1243f8e6dd2be6f4150c927e0a035ca46e479afa68b9dd2e311f20
```

Docker health is green. Every live provider action remained a confirmed
`mcp.gmail.list_messages` read. No `get_message`, Calendar operation, label
change, send, delete, or other external write occurred.
