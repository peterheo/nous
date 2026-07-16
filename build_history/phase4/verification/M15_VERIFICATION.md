# M15 Verification — Fire-and-Forget Safety

- **Verified:** 2026-07-16
- **Milestone cases:** `pytest -q tests/m15` → 5 passed
- **Related UI case:** durable external disclosure rendering in `tests/test_agent_ui.py`
- **Verdict:** complete

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Always confirm | unsafe registration is rejected |
| Zero retries | registry overwrites nominal retry count to zero |
| Arguments/disclosure bind approval | tampered durable disclosure causes confirmation conflict |
| Attempt before send | MockTransport callback observes committed `send_attempt_recorded` |
| Exactly one send | second execution is refused; transport sees one request |
| Crash ambiguity | recovery routes user, retains pending action, emits required event |
| No production exemplar | production registry and catalog contain no fixture tool |
