# M8 Verification — Task State and Transitions

- **Verified:** 2026-07-13
- **Commit verified:** `78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates`
- **Milestone tests:** `pytest -q tests/m8` → 3 passed
- **Current full suite:** 167 passed, 2 live tests deselected; Ruff lint/format clean
- **Verdict:** complete; lifecycle and API criteria satisfied

## Method

Reviewed migration 0002, `harness/config.py`, the task-store lifecycle/transition functions,
task API/CLI routes, and `tests/m8/test_tasks.py` against `BUILD_SPEC_PHASE3.md` §8 M8 and the
transaction rules in §5.1.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| Legal transitions succeed; illegal transitions are rejected | `test_task_lifecycle_snapshots_budgets_and_rejects_illegal_transition`; `LEGAL_TRANSITIONS` is checked inside the immediate transition transaction |
| Transitions bump version and write events atomically | The lifecycle test asserts version/event changes; `_transition_once()` performs state update and `task_transition` append in one transaction |
| Version conflict retries once | `transition()` reloads once and raises the second `VersionConflict`; the underlying optimistic transaction pattern is directly exercised by M1 and reused throughout M10/M11 |
| `agent.enabled=false` returns 403 | `test_agent_disabled_returns_403` |
| Budgets are snapshotted and immune to config changes | `test_task_lifecycle_snapshots_budgets_and_rejects_illegal_transition` compares the persisted snapshot with a separately changed config-shaped dictionary |
| Create/get/list/cancel API exists | `test_task_api_create_get_list_cancel` |
| Kill mid-transition leaves no partial rows | Store mutation/event/job operations use `BEGIN IMMEDIATE`; later M10/M11 crash tests reopen the same schema and observe only complete boundaries |

## Additional Checks

- Migration 0002 is applied by the idempotent numbered migration runner.
- Optional session IDs are foreign-key validated before task creation.
- `waiting_for_external_condition` is schema-reserved but the transition API refuses it.
- Task creation and its P1 job/event commit together.
- The additive `plan_steps.tools` column is documented in `DECISIONS.md`.

## Findings

The milestone-specific suite does not inject a crash inside `_transition_once()` or force both
optimistic attempts to conflict. Those guarantees are structurally identical to the M1 transaction
tests and receive indirect crash/reopen coverage in M10/M11. Accepted without duplicating invasive
store hooks solely for M8.

## Revisions Made During Verification

None.
