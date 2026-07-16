# Phase 4 Reminder Plan Repair

- **Verified:** 2026-07-16
- **Trigger:** live task `task_371c28a9`
- **Failure:** `plan rejected: P3_SIDE_EFFECT_VERIFIABILITY`
- **Effect:** no plan committed, no tool call, no external disclosure, and no provider mutation
- **Regression:** 1 targeted case; full suite 200 passed with 2 live tests deselected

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
plan commits with `create_reminder` authorized. The live end-to-end provider call remains to be
repeated after server restart.
