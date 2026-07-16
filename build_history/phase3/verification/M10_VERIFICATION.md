# M10 Verification — Checkpointing and Crash Recovery

- **Verified:** 2026-07-13
- **Commit verified:** `78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates`
- **Milestone tests:** `pytest -q tests/m10` → 2 passed
- **Current full suite:** 167 passed, 2 live tests deselected; Ruff lint/format clean
- **Verdict:** complete with recovery seams additionally covered by M11/M12

## Method

Reviewed checkpoint construction/writes in `store/tasks.py`, startup recovery in
`agent/recover.py`, worker startup ordering, job deduplication, and the M10–M12 recovery tests against
`BUILD_SPEC_PHASE3.md` §6.1, §6.9, and §8 M10.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| Pending read after crash is failed and retried as a new attempt | `test_pending_read_is_failed_for_a_new_attempt_after_restart` verifies old action failure, cleared pointer, running task, and re-enqueued P1 job |
| `waiting_for_user` survives restart untouched | `test_waiting_for_user_survives_restart_untouched` |
| Pending write reconciles without duplicate effect | M11 `test_pending_write_reconciles_from_intent_hash_without_reexecution` |
| Past-deadline task expires with checkpoint and partial result | M12 `test_deadline_exhaustion_scenario` |
| Dispatch is exactly-once/idempotent | Unique action idempotency keys, replay return path, atomic pending pointer, M11/M12 crash matrix |
| Runnable tasks resume once | startup requeue plus `enqueue_step()` queued-job deduplication |

## Additional Checks

- Checkpoints contain plan, active step, pending action, spent counters, result, and status.
- Side-effect completion writes the receipt and checkpoint atomically.
- Cancelled running actions discard receipts at their completion boundary.
- Recovery events expose decisions without file contents or credentials.

## Findings

The M10-specific file covers the two primary restart branches rather than literally killing at every
checkpoint reason. M11 and M12 supply the ambiguous-side-effect and deadline branches, while plan,
step, wait, and side-effect checkpoints all share `_write_checkpoint()`. Coverage is accepted as a
cross-milestone matrix.

Phase 3 recovery is deliberately class-blind for unknown tools. `BUILD_SPEC_PHASE4.md` §0.1 requires
receipt-class-aware reconciliation before any external tool can register.

## Revisions Made During Verification

None.
