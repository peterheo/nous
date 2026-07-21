# Google Calendar Deterministic Create IDs Verification

- **Verified:** 2026-07-20
- **Generated-ID binding:** the focused discovery/binding regression passes
  independently.
- **Durable confirmation boundary:** the focused agent-loop regression passes
  independently and proves the generated ID is persisted and argument-hashed
  before the task waits for user confirmation.
- **Calendar bridge:** `pytest -q tests/servers/test_gcal_bridge.py` → 12 passed.
- **Static checks:** focused Ruff lint and format checks pass.
- **Environment note:** the repository virtual environment is Python 3.14,
  while the project targets Python 3.12. Multi-test async modules can stall in
  pytest-asyncio runner teardown here; the two new async regressions were run
  as separate pytest processes and completed normally. No full-suite result is
  claimed in this pass.
- **Live deployment:** not performed; no schema acknowledgement, MCP policy,
  credential, Calendar event, or running container was changed.

## Acceptance evidence

| Criterion | Evidence |
|---|---|
| The model cannot choose the provider ID | Public schema omits `event_id`; an explicit value is rejected as `generated_argument:event_id` |
| Replay is stable | The same durable idempotency key produces the same 32-character ID |
| A retry separates identity | A new attempt key produces a different ID |
| Confirmation covers the actual ID | The persisted action arguments and hash contain the generated value before the task enters `waiting_for_user` |
| Loop detection remains model-facing | Stored-action fingerprints ignore the generated field and match the original requested arguments |
| A true duplicate is idempotent | A 409 followed by an exact event lookup returns success with `idempotent_replay: true` |
| A collision is not success | A 409 followed by different event content returns `event_id_collision` |
