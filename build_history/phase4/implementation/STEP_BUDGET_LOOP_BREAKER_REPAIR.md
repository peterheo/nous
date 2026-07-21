# Agent Step-Budget Loop-Breaker Repair

## Problem

A live two-operation request ("create the psychiatrist appointment AND move the AgileEngine
interview") completed the first write, then could not find the interview event to update. The agent
entered a decision loop: after a plan revision it repeatedly proposed `complete_step` for a step that
was not the active one, producing nine consecutive `decision_refused: step_not_active` events. Each
refusal burned one `step` but was **not** counted as a failure, so it never tripped
`max_consecutive_failures` (3) and instead silently drained `max_steps` (20). The user saw only
`budget exhausted: max_steps` with no indication of what went wrong.

The root cause was an asymmetry in refusal accounting:

- The `call_tool` non-active path routes through `tasks.deny_decision`, which increments
  `failures`/`consecutive_failures`.
- The `complete_step` non-active path used `tasks.record_event` directly and incremented neither, so
  a stream of misdirected `complete_step` decisions made no progress yet never reached the fast
  failure budget.

## Implementation

- `harness/agent/loop.py`: the `complete_step` refusal for a missing/non-active step
  (`step_not_active` / `all_steps_complete_use_finish`) now increments `failures` and
  `consecutive_failures` via `tasks.update_runtime`, symmetric with the `call_tool` deny path. The
  `decision_refused` event and its payload shape are unchanged, so existing observers still work.
- Progress (a completed step or a successful tool call) still resets `consecutive_failures`, so this
  only accumulates across *consecutive* no-progress decisions and cannot false-trip on a long healthy
  task.

## Effect

Repeated misdirection now trips `max_consecutive_failures` after 3 refusals (~3 spent steps) and the
task fails with `budget exhausted: max_consecutive_failures`. The partial result carries the
`completed_steps` list, so the user-facing summary reflects that the first operation succeeded and the
task stopped on the second. No budget value, confirmation, retry, or plan-revision policy changed.
