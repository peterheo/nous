# Agent Post-Tool Completion Repair Verification

Date: 2026-07-17

## Regression coverage

Added focused tests proving that:

- a premature `finish` after a successful tool call is rejected and repaired to `complete_step` in the same iteration;
- the agent then returns the final result without repeating the tool call;
- exactly one action is recorded for the tool step; and
- `latest.*` evidence is evaluated independently for each plan step.

The intentional repeated-observation scenario now uses an unsatisfied receipt field so it continues to test loop detection without conflicting with the corrected successful-step behavior.

## Results

- Focused completion tests: 2 passed.
- Agent and scenario tests: 15 passed.
- Full test suite: 258 passed, 2 deselected.
- Ruff lint and format checks: passed across 100 files.

The full suite emitted one pre-existing Starlette deprecation warning and no failures.

## Production-task evidence

For `task_ca748de1`, action `action_525c294d` has a completed Vikunja receipt for reminder `16` at `2026-07-24T18:00:00Z`. Verification deliberately did not rerun that side effect.
