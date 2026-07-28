# Verification: the receipt-envelope change against real committed receipts

Companion to `../implementation/RECEIPT_RECONCILIATION_ENVELOPE.md`. This is
the pre-deployment migration check the plan called load-bearing: **stored
receipts do not change shape; the readers do.** Run 2026-07-28 on a copy of the
live database taken with `docker cp nous:/data/harness.db`, against the running
`nous` container (up 6 h, healthy).

## Corpus

| | |
|---|---:|
| Receipts on disk | 220 |
| Distinct stored key sets | 1 — `(error, ok, output, tool_id, truncated)` |
| Carrying the legacy reconciliation wrapper | 12 |
| `memory_artifacts` rows | 1 |
| Answer-claim rows | 0 |

Every stored receipt has the five-key shape, as expected: nothing on disk
carries `reconciliation` yet. Of the 12 wrapped receipts, 5 are
`create_reminder` and 7 are `mcp.gcal.create_event`; 6 of the latter are
`ok: false` / `effect_not_observed`, i.e. the evidence-only legacy shape.

## Method

Each of the three readers was run over all 220 receipts in both its old and new
implementation and the results compared row by row: `_event_from_receipt`
(artifact projector), `_unwrap` (answer claims), `_receipt_body` (ingest
adapter).

## Result

| Reader | Rows differing |
|---|---:|
| Ingest adapter | 0 |
| Artifact projector | 1 |
| Answer-claim unwrap | 7 |

**No regression: nothing that used to resolve stopped resolving.** All eight
differing rows resolve to *more* than before, and six of the seven answer-claim
rows are inert.

### `action_2fc8810d` — a calendar event that had been silently lost

A completed `mcp.gcal.create_event` whose own payload was mangled by
observation redaction (`"[REDACTED] with AgileEngine\"}}"`), while the
reconciliation evidence held the event intact. The old projector read `result`,
found unparseable JSON, and returned `{}` — the event never reached memory. The
new projector keeps the same precedence (payload first, evidence second) but
its fallback is reachable in every shape, so it projects:

```
{"event_id": "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
 "summary": "Interview with AgileEngine",
 "start": "2026-07-21T13:00:00-04:00",
 "end":   "2026-07-21T14:00:00-04:00",
 "status": "confirmed"}
```

Two bounds on how far to read this. Nothing is rewritten retroactively: this
action has no `artifact_distillation_skipped` event and never attempted
distillation, so no stored memory changes — the case simply stops being lost
going forward. And the content is still screened at the write boundary:
`summary` and `location` pass through `secrets.check`, which skips the write
with `secret_detected` on a hit.

It also named the reason the two copies differed: `verify_action` returned the
verify handler's raw output without `observation.normalize`, so evidence was
neither scrubbed nor capped while the tool's own payload was both. **That gap
is closed in this change** (Peter's direction, after the replay surfaced it):
the verdict is computed from the raw answer first, then the evidence is
normalized for storage, with redactions audited through `tool_tokens_redacted`
(`stage: "reconciliation"`) and counted on `reconciliation_resolved`. A
regression test proves an AWS key echoed by a verifier reaches neither the
receipt nor any event payload; it was confirmed red by returning the raw
output.

The finding therefore reads in both directions, and the second is the one worth
keeping: the payload was redacted and the evidence was not, so **the mangled
copy was the correctly handled one.** What the replay found was not a projector
that lost an event but a scrub that only covered one of two paths into the same
receipt.

### `action_b4575780` — a citable number appears

`calculate` returns `{"expression": "17 * 23", "result": 391}`. The old unwrap
consumed the `result` key and left a bare scalar, which `receipt_fields` drops
because it has no path. The new unwrap leaves the payload intact and `result`
becomes citable as a number. There are zero answer-claim rows and
`answer_distillation_enabled = false` with shadow true, so nothing stored
changes; the first shadow review sees the corrected behavior.

### The six inert rows

`mcp.gcal.create_event` receipts in the evidence-only legacy shape. Old unwrap
returned the `{"reconciliation": …}` dict, new returns `None` — but all six are
`ok: false`, and `receipt_fields` discards a non-`ok` receipt before unwrapping.
No live effect either way.

## Offline suite

457 passed, 6 live deselected, ~15 s. `ruff check` and `ruff format --check`
clean across 189 files.

Four of the new tests were confirmed red against the pre-change code: three by
stashing the implementation and re-running, and the evidence-scrub test by
returning the raw verify output, which put `AKIAIOSFODNN7EXAMPLE` verbatim into
the stored receipt.

## Deployed

Commit `44929f6`, `docker compose up -d --build nous`, 2026-07-28 ~20:30Z.
`check-nous.sh` green before and after — status `ok`, worker alive, crashes 0,
queue 0/0/0, WAL 0 bytes; container `healthy`.

The running image was confirmed to carry the change rather than inferred from
the build succeeding:

```
envelope keys: ['error', 'ok', 'output', 'reconciliation', 'tool_id', 'truncated']
verify normalizes evidence: True
audits redactions: True
```

Then a live read-only task, `task_58728572` (*"What is the current time?"*),
completed with *"The current time is 4:30 PM EDT on Tuesday, July 28, 2026."*
Its `get_current_time` receipt is the first written by the deployed harness:

```json
{"error": null, "ok": true,
 "output": {"date": "2026-07-28", "iso8601": "2026-07-28T16:30:33.053311-04:00",
            "timezone": "America/New_York", "weekday": "Tuesday", …},
 "reconciliation": null, "tool_id": "get_current_time", "truncated": false}
```

Six keys, `output` carrying the tool's own payload at the documented depth, and
`reconciliation: null` because no verifier ran — which is the whole point: the
key is unconditional, so a path into `output` no longer depends on how the tool
is classified.

**Not yet exercised live: a verified external mutation.** Every such tool holds
`confirmation_policy: "always"`, so producing one means confirming a real
reminder or calendar write. The completed, did-not-happen, pending, unavailable,
and evidence-scrub paths are covered offline against a real gateway; the first
live confirmation will be the first production receipt carrying a non-null
`reconciliation`. Worth a look when it happens.
