# Agent Result Boundary Repair

## Purpose

Ensure an agent task returns the requested answer or deliverable rather than an internal description
of what its decisions planned or claimed to do. This repairs live task `task_3742b07b` after M16; it
does not activate M17 or Phase 4 Part II.

## Root Cause

`complete_step` correctly persisted only completion claims. Once all steps were complete, the model
was asked for a concise `finish.summary`; it interpreted that field as a retrospective status line.
The state machine then copied that summary verbatim into `tasks.result`. The terminal UI had no
missing content to recover and correctly rendered the inadequate persisted value.

## Implementation

- Replaced the finish decision's `summary` field with required `result` in the JSON schema and strict
  validator.
- Defined `result` as the exact complete user-facing answer, including requested advice, drafts,
  facts, explanations, or other deliverables.
- Removed the legacy behavior that converted a finish `message` into a summary.
- Updated the all-steps-complete instruction to distinguish the internal decision wrapper from the
  user-facing result explicitly.
- Added a deterministic meta-completion check for common retrospective prefixes. Rejection uses the
  existing single structured-output repair path and does not add another model call budget class.
- Limited that prefix check to trimmed results of at most 300 characters. This keeps the guard on
  concise retrospective status lines without rejecting longer prose whose opening word happens to
  match the heuristic.
- Persisted only `decision["result"]` during the terminal transition.
- Migrated scripted agent scenarios from `summary` to `result` and made read tests return their
  actual observed content rather than an execution-status sentence.

## Boundaries

Plans and safe progress remain visible during execution. This change concerns only the terminal data
contract: decision objects, plan descriptions, and completion claims cannot substitute for the final
answer. No tool authority, task budget, confirmation policy, or UI dependency changed.
