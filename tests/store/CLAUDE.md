# CLAUDE.md — `tests/store/`

Durable state. This subsystem owns authoritative state, so it carries the
heaviest coverage in the suite and the strictest standard.

Real SQLite, always: a temp file, real migrations, foreign keys on. Never
mock persistence behavior — a mocked store proves only that the mock agrees
with the test.

## Invariants

1. **Mutation and audit commit together, or neither commits.** For every
   mutation requiring an audit event, `mutation + event` or nothing. Never
   `mutation committed, audit missing`.
2. **The three BUILD_SPEC §5.1 transaction contracts are never split** —
   turn commit, supersession, deletion.
3. **A turn commit never lands against a transcript version the generation
   did not observe.** This one is deliberately *not* retried: retrying would
   attach an answer to a conversation that did not exist when it was written.
4. **A task only ever moves along a declared edge**, and terminal is
   terminal. The one exception is `force_expire`, which §6.1 requires to
   reach `expired` from any non-terminal state.
5. **At most one action is in flight per task**, and its pointer is set and
   cleared in the same transaction as the status it implies.
6. **An idempotency key names one action forever.** A replay returns the
   original row: no second dispatch, no second spend, no second event. All
   three of `actions`' foreign keys refuse as domain errors, not as a raw
   `IntegrityError` the dispatch path does not catch.
7. **Trust ordering is enforced in the store, not at the caller**, so no
   writer can opt out of it. Assistant speculation never overwrites a human
   statement, whatever order they arrive in.
8. **Deletion propagates and the tombstone holds.** Record, FTS entry,
   vector, artifacts, core memory, ingestion hash — then re-ingesting the
   same source stays deleted.
9. **A migration applies exactly once, inside one transaction**, and a
   failure leaves the database exactly as it was.
10. **Phase 9 evidence is attributable and non-transferable.** Corrections
    are append-only and commit with their audit event; the ledger counts only
    completed, confirmed, confirmation-gated actions for the exact pair, and
    a correction resets only that pair's evidence window.
11. **A standing grant only ever removes a confirmation, and only for its
    exact pair.** The match, the budget it spends, and the action it
    authorizes commit in one transaction or none of them do; a non-match, a
    suspended grant, and an exhausted budget all produce the action the
    system would have produced without Phase 9. Budget is counted from
    `grant_usage` rows, never decremented, so a rolled-back dispatch spends
    nothing.
12. **Initiative authority is closed and delivery is counted, never
    decremented.** A class lifecycle mutation commits with its audit event; a
    message is linked to the exact scheduled-task action that composed it;
    every source reference resolves; and delivery reservation, daily-budget
    use, and its event commit together before provider I/O. Quiet, muted,
    digest-window, and exhausted messages remain in the inbox.

## What to test

Public store operations only: `create_session`, `commit_turn`, `create_task`,
`transition`, `dispatch_action`, `complete_action`, `confirm_action`,
`write_candidate`, `delete`, `claim_next`, `record_correction`. For each:
normal operation, repeated operation, invalid ordering, rollback, uniqueness
and foreign-key constraints.

Crash injection at each transaction boundary, using the store's own
`after_change` / `after_turn_inserts` / `after_old_update` hooks. Assert both
halves are absent after a rollback, and both present after a commit.

**Property-based tests** (`hypothesis`) over the task state machine. Generate
arbitrary sequences — create, claim, retry, cancel, resume, complete, delete,
retry — and assert no impossible state is reachable:

```python
assert not (task.status == "completed" and task.pending_action is not None)
```

Every operation is attempted unconditionally; a refusal is a pass. The store
is supposed to raise rather than corrupt. Mark these `slow`.

The job queue's claiming, priority, and recovery-from-a-dead-worker belong
here. Job *races* under concurrency belong in `crash/` (§20).

Scheduler storage and the firing decision live in `tests/scheduler/`, not
here.

## What not to test

- Private helpers. Start from a public operation or do not start.
- SQLite itself. One test proves foreign keys are on; do not enumerate
  constraint types the database already guarantees.
- Every column of every row. Assert the fields the invariant is about.
- Each field's validation separately when one parametrized test over the
  invalid-value class says the same thing.
- Read helpers that are a single `SELECT` with no filtering logic.
- The same rollback three times for three mutations that share one code
  path. Prove the contract once per contract, not once per caller.

## Budget

**~55 test functions.** Roughly: sessions and turn commit 10, tasks and
actions 18, memory 12, jobs 5, migrations 7, property tests 3.

Fake nothing here except the clock where a timestamp is asserted. The
database, the store, and the migration runner all run for real.
