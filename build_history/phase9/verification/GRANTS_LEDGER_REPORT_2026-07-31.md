# Standing-Grant Eligibility Ledger — 2026-07-31

`python -m harness.cli.grants report` against the live deployment, read-only. The ledger is
computed from receipts and corrections at read time (Phase 9 §0.2), so this is a snapshot of
a derivation, not stored state.

## Headline

| | |
| --- | --- |
| (tool, argument shape) pairs | 76 |
| Eligible pairs | **0** |
| Corrections on the ledger | 2 |
| Rows in `standing_grants` | **0** |

Nothing is eligible and no grant exists, which is the expected posture: `[grants]` is
dormant and M36 is gated. Eligibility is a computed property here and creates nothing on its
own.

## Distribution

| Tool | Pairs | Notes |
| --- | ---: | --- |
| `mcp.exa.get_contents` | 11 | One shape at 9 clean, the rest 1–2 |
| `mcp.gcal.list_events` | 15 | Holds both corrections |
| `mcp.exa.search` | 13 | All 1 clean |
| `mcp.gcal.create_event` | 12 | All 1 clean |
| `mcp.firecrawl.scrape` | 10 | |
| `create_reminder` | 5 | |
| `mcp.firecrawl.search` | 3 | |
| `mcp.nous-status.*` | 4 | |
| `mcp.gcal.update_event` | 2 | |
| `mcp.gcal.get_event` | 1 | |

The long tail of single-clean pairs is the shape rule working as intended: arguments differ
per call, so almost nothing accumulates a streak. `mcp.exa.get_contents` at 9 clean on one
shape is the only pair with any depth, and it is still `eligible: false`.

## The two corrections

Both are `kind: "flag"`, recorded 2026-07-31T00:28 UTC against `task_e1b96871` — the
schedule-listing task whose Friday came back empty:

| correction_id | action_id | tool | window |
| --- | --- | --- | --- |
| `corr_4cbfc9c7` | `action_517b6b84` | `mcp.gcal.list_events` | Jul 29 → Aug 5 |
| `corr_5335262a` | `action_f027b560` | `mcp.gcal.list_events` | Aug 3 → Aug 9 |

Both actions have `status: "completed"` — they succeeded and returned a truncated window
while claiming completeness, which is precisely the case a correction exists to capture. The
ledger reflects this correctly: each flagged pair now reads `clean: 0, corrections: 1`. A
tool that fails outright never reaches the ledger as clean in the first place, so the
correction mechanism is doing the work only it can do — marking an action that *looked* fine.

## No corrections recorded this session

Considered and declined: today's three `mcp.exa.get_contents` failures
(`upstream_invalid_shape`, task_64b8ac4a). They never completed, so there is no effect to
undo and no false claim of success to flag — the receipts already record them as failures.
Recording a correction there would misstate what happened, not improve the ledger.

The 2026-07-29 phantom calendar event (`task_9271cd17`, an `mcp.gcal.create_event` that
succeeded after the model had ruled it out, deleted by hand afterwards) is the one
outstanding candidate for an `undo` correction and is **not** on the ledger. Left for the
operator: it is a governed write against a dormant subsystem, and recording it is an
operator act by construction.
