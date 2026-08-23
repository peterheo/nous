# CLAUDE.md — `tests/store/`

Durable state. Real SQLite, always: a temp file, real migrations, foreign keys
on. Never mock persistence.

## Invariants

1. **Mutation and audit commit together, or neither commits.**
2. **The three BUILD_SPEC §5.1 transaction contracts are never split** — turn
   commit, supersession, deletion.
3. **A turn commit never lands against a transcript version the generation did
   not observe.** Deliberately not retried.
4. **A task only ever moves along a declared edge**, and terminal is terminal.
   The one exception is `force_expire`, which §6.1 requires to reach `expired`
   from any non-terminal state.
5. **At most one action is in flight per task**, its pointer set and cleared in
   the same transaction as the status it implies.
6. **An idempotency key names one action forever.** A replay returns the
   original row: no second dispatch, no second spend, no second event. All
   three `actions` foreign keys refuse as domain errors, not raw
   `IntegrityError`.
7. **Trust ordering is enforced in the store, not at the caller.** Assistant
   speculation never overwrites a human statement, whatever the arrival order.
8. **Deletion propagates and the tombstone holds** — record, FTS entry, vector,
   artifacts, core memory, ingestion hash — and re-ingesting the same source
   stays deleted.
9. **A migration applies exactly once, inside one transaction**, and a failure
   leaves the database exactly as it was.
10. **Phase 9 evidence is attributable and non-transferable.** Corrections are
    append-only and commit with their audit event; the ledger counts only
    completed, confirmed, confirmation-gated actions for the exact pair; a
    correction resets only that pair's evidence window.
11. **A standing grant only ever removes a confirmation, and only for its exact
    pair.** Match, budget, and authorized action commit in one transaction or
    none. A non-match, a suspended grant, and an exhausted budget all produce
    the action the system would have produced without Phase 9. Budget is
    counted from `grant_usage` rows, never decremented.
12. **Initiative authority is closed and delivery is counted, never
    decremented.** Class lifecycle mutations commit with their audit event; a
    message links to the exact scheduled-task action that composed it; every
    source reference resolves; delivery reservation, daily-budget use, and its
    event commit together before provider I/O. Quiet, muted, digest-window, and
    exhausted messages remain in the inbox.

## What to test

Public store operations only: `create_session`, `commit_turn`, `create_task`,
`transition`, `dispatch_action`, `complete_action`, `confirm_action`,
`write_candidate`, `delete`, `claim_next`, `record_correction`. For each:
normal operation, repeated operation, invalid ordering, rollback, uniqueness
and foreign-key constraints.

Crash injection at each transaction boundary via the store's own
`after_change` / `after_turn_inserts` / `after_old_update` hooks — both halves
absent after a rollback, both present after a commit.

**Property-based tests** (`hypothesis`, marked `slow`) over the task state
machine: generate arbitrary operation sequences, attempt every operation
unconditionally (a refusal is a pass), assert no impossible state is reachable.

The job queue's claiming, priority, and recovery-from-a-dead-worker belong
here. Job *races* under concurrency belong in `crash/` (§20). Scheduler storage
and the firing decision live in `tests/scheduler/`.

## What not to test

- Private helpers. Start from a public operation or do not start.
- SQLite itself. One test proves foreign keys are on.
- Every column of every row.
- Each field's validation separately when one parametrized test over the
  invalid-value class says the same thing.
- Read helpers that are a single `SELECT` with no filtering logic.
- The same rollback for mutations sharing one code path. Prove the contract
  once per contract, not once per caller.

## Budget

**~120 test functions, measured per file:** sessions 15, tasks 38, task rows 9,
task properties 3, standing grants 12, grants 2, initiative 7, memory 12,
jobs 8, migrations 8, feedback 3, code projects 1.

Fake nothing except the clock where a timestamp is asserted.
