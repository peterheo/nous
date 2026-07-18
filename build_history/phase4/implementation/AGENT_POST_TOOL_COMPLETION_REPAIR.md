# Agent Post-Tool Completion Repair

Date: 2026-07-17

## Problem

Task `task_ca748de1` successfully created Vikunja reminder `16`, but the agent then exhausted its 20-step budget. The final plan step remained active because the model returned `finish` repeatedly instead of recording `complete_step` after the successful tool receipt.

The failure message therefore described a bookkeeping failure after the requested side effect had already succeeded.

## Root cause

Two completion-path defects combined:

1. Once durable evidence satisfied the active step, the runtime only gave the model the generic next-decision instruction. It did not require the formal `complete_step` transition.
2. `latest.*` observational evidence selected the latest action for the entire task. A later step's action could therefore change how an earlier step's criterion evaluated.

## Implementation

- Scope `latest.*` observation lookup to the plan step being evaluated.
- Ignore actions without durable receipts when resolving `latest`.
- Detect when the active step has both a durable receipt and satisfied completion criteria.
- In that state, explicitly instruct the model to return `complete_step`.
- Reject `finish` and repeated `call_tool` decisions with the structured repair reason `active_step_satisfied_requires_complete_step`.
- Preserve the existing explicit step transition rather than auto-completing it inside the runtime.

This prevents duplicate side effects while retaining the plan and event audit trail.

## Affected files

- `harness/agent/loop.py`
- `harness/agent/validators.py`
- `tests/m9/test_agent_completion_repair.py`
- `tests/m12/test_agent_scenarios.py`

## Existing reminder

The original reminder already exists as Vikunja task `16`, due Friday, July 24, 2026 at 2:00 PM America/New_York (`2026-07-24T18:00:00Z`). It must not be recreated during verification.

## Addendum — actionable finish refusals (same day)

The steering above covers the satisfied-step case. When the model finishes early on a step that
is not satisfied (asserted-only criteria, or criteria that currently fail), the refusal was still
the bare `{"reason": "unfinished_steps"}` that the model looped on fourteen times live. The
`unfinished_steps` refusal payload now names up to five remaining steps (ID, sequence, truncated
description), a `blocked_by` classification for the first one (`asserted_criteria_require_
complete_step`, or `completion_criteria_failed` with failure details), and guidance stating the
exact `complete_step` decision that unblocks finish. Completion remains an explicit model
decision; nothing is auto-completed. Regression: a finish against an asserted-only step is
refused with the enriched payload, then completes normally through `complete_step`.
