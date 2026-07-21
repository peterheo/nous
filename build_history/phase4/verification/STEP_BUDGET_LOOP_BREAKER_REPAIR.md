# Verification — Agent Step-Budget Loop-Breaker Repair

## Acceptance test (test-first)

`tests/m9/test_agent_loop.py::test_repeated_step_not_active_refusal_fails_fast` scripts a plan with one
step and a model that repeatedly returns `complete_step` with a non-matching `step_id`. It asserts the
task ends `failed` via a `budget_exhausted` event whose budget is `max_consecutive_failures` (not
`max_steps`), that `spent["steps"] < max_steps`, that `consecutive_failures >= max_consecutive_failures`,
and that at least one `decision_refused: step_not_active` was recorded.

- Against the pre-fix code the test failed: the loop never terminated and exhausted the 12 scripted
  decisions ("scripted structured responses exhausted"), reproducing the silent step-drain.
- After the fix the test passes.

## Regression

- `pytest -q`: 440 passed, 2 deselected.
- `ruff check` and `ruff format --check` on `harness/agent/loop.py` and the test file: clean.

## Live trace this addresses

`task_39c14e42` (2026-07-21): first operation (create Dr. Okoroafor appointment) completed; the
second (update the AgileEngine interview) failed to locate the event; 9× `decision_refused:
step_not_active` followed by `budget_exhausted: max_steps`. Under the fix that path would stop after 3
consecutive refusals with `max_consecutive_failures`.
