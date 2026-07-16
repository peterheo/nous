# M10 Implementation: Checkpointing and Crash Recovery

## Purpose

Milestone M10 makes task progress recoverable across worker or service interruption. It persists
checkpoint snapshots at safe boundaries, reconciles pending actions on startup, resumes runnable
tasks exactly once, preserves user waits, and expires overdue tasks with partial results.

## Checkpoint State

`harness/store/tasks.py` writes checkpoints for plan commit/revision, side effects, step completion,
user waits, and periodic reads. Each snapshot records task status, plan ID, active step, pending
action, spent budgets, and partial result. Writing the checkpoint, updating the task pointer, and
emitting `checkpoint_written` share one transaction.

## Startup Reconciliation

`harness/agent/recover.py` scans non-terminal tasks when the worker starts:

- past-deadline tasks receive a checkpoint, non-empty partial result, and `expired` state;
- confirmation waits survive unchanged;
- pending read-only actions are marked failed and cleared so a new attempt may run;
- pending `write_file` actions are reconciled by intent hash (completed if the intended bytes are
  present, failed for retry otherwise);
- orphan `waiting_for_tool` states are cleared; and
- runnable work is deduplicated and re-enqueued.

Recovery emits `task_recovered` with a decision label but never stores file contents. A running
external fire-and-forget action is deliberately unsupported; Phase 4 revises this class-blind
fallback before external tools can exist.

## Exactly-Once Boundaries

Actions are durably dispatched before execution and carry a unique idempotency key. Replaying the
same key returns the existing action. Completion is idempotent once an action leaves `pending`.
Recovery creates a new attempt only after the ambiguous prior attempt is durably resolved.

The worker requeues interrupted jobs at startup, then `enqueue_step()` suppresses duplicate queued
work per task. Only one decision is executed per job.

## Deadline and Partial Results

Deadline checks run before model/action boundaries and during startup. Expiry writes a checkpoint
and a JSON partial result containing completed steps, reason, and spent budgets. Budget exhaustion
uses the same non-empty partial-result shape.

## Acceptance Coverage

`tests/m10/test_recovery.py` verifies that a pending read is failed and retried as a new attempt and
that `waiting_for_user` survives restart untouched. M11's intent-hash test covers the ambiguous
write seam. M12 exercises crash-after-side-effect, cancellation, and deadline recovery scenarios.

## Repository Record

M10 shipped with M8–M12 in commit `78a0b6b`. No new schema beyond migration 0002 and no external
reconciliation semantics were added.
