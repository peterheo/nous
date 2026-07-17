# Phase 4 Reminder Plan and Completion Repair

- **Verified:** 2026-07-17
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
date/time arithmetic away from the numeric calculator.

The remaining live retries validated the safety boundaries and exposed deployment state rather than
code failures. `task_35629a9d` reached confirmation, then entered ambiguity reconciliation while
`peter-sys` was offline on Tailscale; it was cancelled after its reminder time passed.
`task_1009bbac` reached the adapter but received 401 from both creation and reconciliation. The
documented bare macOS `security ... -w` command had stored an empty password, so both deployment
READMEs now use a hidden zsh variable and pass its value explicitly to `-w`.
`task_eac39444` authenticated successfully and durably registered its idempotency key, but the
adapter returned `processing`: its configured Vikunja project ID was 1 while the actual
`Nous Reminders` project was ID 2. The deployment example now requires the actual numeric project
ID instead of assuming 1. All three past-due tasks were stopped without a verified provider effect.

After synchronizing the bearer token and setting project ID 2, authenticated reconciliation returned
the expected `404 not_found` for an unknown key. Final task `task_784eb0d0` completed end to end:
`get_current_time`, `add_duration`, and one confirmed `create_reminder` call produced Vikunja
reminder ID 15 for `2026-07-17T17:31:05.425558Z`. Creation returned HTTP 201, immediate
idempotency reconciliation returned HTTP 200, and Nous completed in seven decisions with three tool
calls. The user subsequently confirmed receipt of the scheduled notification. This closes the live
adapter integration check.
