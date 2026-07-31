# Google Calendar Listing Pagination and Attribution Repair

## Problem

`task_e1b96871` (2026-07-31, "tell me my schedule for next week") reported every day
correctly except Friday, for which it said "No events currently scheduled." Friday was not
empty. Four defects, only the first of which the model could have worked around.

1. **`list_events` read one page and called it the window.** `tool_list_events` sent
   `maxResults` (default and hard maximum 25) and ignored `nextPageToken`. Both calls in the
   task returned exactly 25 rows: the first (Jul 29 → Aug 5) stopped mid-Monday, the second
   (Aug 3 → Aug 9) stopped Thursday 17:45. At ~6 events per weekday, any window past four
   days was answered with its own prefix. `MAX_WINDOW` meanwhile advertised 62 days.

2. **The truncation flag could not fire.** `truncated` was `len(rows) > max_results`, where
   `rows` is a page Google already limited to `maxResults` — so the comparison was
   structurally false and the only writer left was the byte-limit pop loop. The receipt
   therefore carried an affirmative claim of completeness. This is the defect that turned a
   short read into a wrong answer: the model reported absence because it was told the listing
   was whole. Same class as the recovery-message failures in
   `build_history/maintenance/TASK_FLOW_REPAIR_2026-07-29.md` — the harness asserted
   something false rather than signalling that it did not know.

3. **Free-text fields cost whole events.** `drop_redacted_results` drops an entire results[]
   item when the detector fires anywhere inside it. Listing rows carried `description` and
   `location`; a Zoom URL with a `pwd=` query reads as `high_entropy`. Three events were
   dropped from the first call and one from the second, on top of the pagination loss. Google
   Meet links do not match; Zoom links do.

4. **The redaction events were unattributable.** `tool_result_redacted` and
   `tool_tokens_redacted` were written without a `task_id`, and their payloads record a
   pattern name and never a value. Diagnosis therefore required scanning the whole events
   table, and from the task itself the four dropped events were invisible.

## Implementation

- `_list_event_pages` follows `nextPageToken` until the window is covered or the caller's
  limit is reached, requesting one row past the limit so truncation is observed rather than
  inferred. `MAX_PAGES = 10` bounds the call independently of the token stream.
- `truncated` now reports whether upstream had more to give. The byte-limit pop loop remains
  as a second writer.
- `MAX_EVENTS = 250` replaces 25 as both the default and the schema maximum for
  `max_results`; `PAGE_SIZE = 250` matches Google's own page default.
- `_project_event(..., summary_only=True)` is the listing projection: `summary`, `start`,
  `end`, `status`, `event_id`. `get_event` keeps `description` and `location` and remains the
  detail read for one known id. `_CALENDAR_TOOLS` in `harness/memory/artifacts.py` does not
  include `list_events`, so artifact distillation is unaffected.
- The `list_events` description states what the row carries, where prose lives, and what
  `truncated` means.
- `ToolGateway._event` takes an optional `task_id`; the four observation-altered events
  (`tool_result_redacted` and `tool_tokens_redacted`, on both the execute and reconciliation
  paths) now pass it. The gateway's other events — `tool_started`, `tool_completed`,
  `tool_failed`, `tool_denied`, `reconciliation_started`, `reconciliation_resolved` — still
  omit it; that gap is known and not addressed here.
- `SERVER_VERSION` 1.1.0 → 1.2.0.

No confirmation, disclosure, credential, host, retry, or server-policy behavior changed, and
the detector was not weakened — the change reduces what a listing sends it.

## Tests

Written before the code, red first.

- `tests/contract/test_provider_bridges.py::test_a_calendar_list_covers_its_window_or_says_it_could_not`
  — parametrized over a stream that ends and a stream that does not: the events returned and
  the honesty of the flag, plus that a second page was actually requested with its token.
- `…::test_a_listed_event_carries_no_free_text_so_one_link_cannot_cost_it` — the listing
  projection is exactly the five fields, while `get_event` still carries prose.
- `tests/integration/test_reconciliation_flow.py::test_verifier_evidence_is_scrubbed_before_it_becomes_durable`
  gained the attribution assertion at the site that causes the event.

The contract module is two functions over its 15-function budget, recorded in its docstring.

499 offline tests pass with 6 live ceremonies deselected; `ruff check .` and
`ruff format --check .` clean.

## Deployment note

The `list_events` description and input schema both changed, so the next discovery will raise
`mcp_drift_detected` on the `gcal` server and revert its tool policy until an operator
`python -m harness.cli.mcp ack` — Phase 5 §6.6, working as designed. Under Phase 9 §6.6 drift
would also suspend any standing grant on the tool; there are none (`[grants].enabled = false`,
zero rows), so nothing is suspended.
