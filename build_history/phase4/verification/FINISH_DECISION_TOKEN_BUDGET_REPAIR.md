# Verification: finish-decision token budget repair

## Offline

Acceptance tests written before the change and confirmed failing first
(`ImportError: cannot import name 'TruncatedOutputError'`).

`tests/test_llm_client_payloads.py`
- `test_output_cut_off_by_the_token_cap_is_reported_as_truncation` — a
  `finish_reason: "length"` response with an unterminated document raises
  `TruncatedOutputError`.
- `test_truncation_error_is_a_structured_output_error` — the subclass keeps
  existing handlers working.
- `test_malformed_output_without_length_stays_a_plain_structured_error` —
  genuine malformed output is not relabelled as truncation.
- `test_complete_document_is_accepted_even_at_the_length_boundary` — a
  parseable document at the cap is still a valid decision.

`tests/m9/test_agent_loop.py`
- `test_finish_capable_decision_gets_the_finish_token_budget` — the
  finish-capable call gets 2048 while the interim decision in the same task
  stays at 400.
- `test_finish_budget_falls_back_for_tasks_predating_the_key` — a budget
  snapshot without the new key falls back to the decision budget and the task
  still completes.
- `test_truncated_decision_tells_the_model_it_was_cut_off` — the repair prompt
  says "truncated" and asks for something "shorter", and the recovered
  iteration records no `invalid_decision_output`.

`tests/m8/test_tasks.py` budget-snapshot assertion updated for the new key.

Full offline suite: **620 passed, 2 deselected** in 12.31s.
`ruff check .` clean; `ruff format --check .` reports 212 files formatted.

## Live

Image rebuilt and `nous` recreated 2026-07-25 (no in-flight tasks at restart).
Deployed code confirmed to carry the change (`max_output_tokens_finish` present
in `/app/harness/config.py` and `/data/config.toml`), and the running container
loads it:

```
decision budget: 400
finish budget  : 2048
snapshot key   : True
```

End-to-end against the live generation server, replaying the exact payload that
killed `task_989c86a7` — all 37 calendar events from that task's own receipts,
at the deployed finish budget:

```
deployed finish budget: 2048
finish_reason: stop | completion_tokens: 856
validates as decision: finish | result chars: 1468
```

The document parses and passes `validate_decision_document`, returning the real
week-by-week answer. The same payload at the old 400-token cap returns
`finish_reason: length` and an unterminated JSON string, which is the failure
this repairs.

## Not covered

The live re-run is of the finish generation, not of a whole task: the
`mcp.gcal.list_events` calls in that goal are confirmation-gated, so a full
unattended replay is not possible under Phase 6 v1. The loop-level budget
selection and truncation recovery are covered offline.
