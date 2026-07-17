# Phase 4 Reminder Plan and Completion Repair

- **Verified:** 2026-07-16
- **Triggers:** live tasks `task_371c28a9`, `task_cbc37665`, and `task_25f41196`
- **Failures:** `P3_SIDE_EFFECT_VERIFIABILITY`, `max_steps`, then `max_consecutive_failures`
- **Effect:** none of the tasks made an external call, disclosure, or provider mutation
- **Regression:** full suite 205 passed with 2 live tests deselected

The live request `Create a reminder named Nous end-to-end test for 3 minutes from now.` correctly
authorized `create_reminder`, but both model-produced plans contained an asserted-only completion
criterion in a step at or before the reminder side effect. The deterministic P3 gate correctly
rejected both. The repair prompt supplied only the rule ID and an empty detail object, so the model
was not told how to correct the criterion.

Planning now states the existing side-effect rule explicitly on the initial attempt: every step
through the final side-effect step needs at least one deterministic or observational criterion, and
a tool result can use observational evidence `latest.ok`. A P3 rejection also records and returns
that same requirement plus the evidence example to the one allowed repair attempt. The gate itself
is unchanged.

The regression reproduces the exact live reminder goal, supplies a first plan with an asserted-only
preparatory step, proves P3 rejects it with useful detail, and proves the repaired observational
plan commits with `create_reminder` authorized.

After that repair was deployed, `task_cbc37665` committed a three-step plan but used observational
paths `latest.time` and `latest.result`. Tool receipts wrap returned data under `output`, so the
first criterion could never pass even though two `get_current_time` calls succeeded. The model then
retried `complete_step` 18 times until the 20-decision budget was exhausted. The reminder tool was
never called.

Planning now rejects direct tool fields under `latest` with `P2_EVIDENCE_PATH`, explains the receipt
envelope, and permits only its top-level fields; returned tool values use
`latest.output.<field>`. The time and calculation tool descriptions name their exact receipt paths,
and the reminder input describes its required timezone-aware RFC3339 value. A separate execution
guard detects two identical completion-criterion refusals for the same step and spends one bounded
plan revision instead of exhausting decisions. Regressions cover both plan-time path repair and the
runtime revision fallback.

The next retry, `task_25f41196`, proved the receipt repair in the live loop: it called
`get_current_time` once and completed that step. Its second step then sent timestamp expressions to
the numeric-only `calculate` tool three times. All three failed safely with `execution_error`, and
the task stopped at `max_consecutive_failures` after five decisions and four local tool calls. The
registered local tools had no date/time arithmetic operation, so the plan had no executable way to
derive a verifiable relative reminder timestamp.

A new read-only `add_duration` tool accepts a timezone-aware RFC3339/ISO 8601 timestamp plus a signed
whole-number amount in seconds, minutes, hours, or days; it rejects naive/invalid timestamps and
durations beyond 365 days, and returns the result at `output.iso8601`. Its contract explicitly sends
date/time arithmetic away from the numeric calculator. The live end-to-end provider call remains to
be repeated after server restart.
