# CLAUDE.md — `tests/scheduler/`

Schedules, templates, and the firing decision. Most of the edge cases here are
about time behaving badly.

**Use a fake clock. Never make a test wait in real time.** A `sleep` in this
directory is a defect.

## Invariants

1. **Exactly-once firing.** One scheduled instant originates at most one task,
   whatever happens — duplicate scheduler invocation, retry, replayed job,
   crash and restart.
2. **Bounded catch-up.** After downtime a recent missed fire runs; a stale one
   is recorded and abandoned. A long outage never produces a burst.
3. **Every outcome advances `next_fire_at`.**
4. **Every suppression records exactly one reason** — missed, overlap, capped,
   duplicate. The decision is one transaction: it either originates a task or
   says why it did not, never both and never neither.
5. **A template cannot raise its own budget ceiling.** An override is a
   reduction.
6. **A live schedule pins its template against removal.**
7. **Schedule instants are computed in UTC**, so a DST discontinuity has one
   unambiguous answer.

## What to test

The firing decision, once per outcome: fired, duplicate, overlap, capped,
missed, not-due, disabled.

Clock movement, where the real bugs are:

```text
catch-up within grace · too-old missed fire · machine down during the slot ·
clock moved backward · clock moved forward across many slots ·
DST spring forward · DST fall back
```

A large forward jump fires **once**, not once per missed slot. A backward jump
does not re-fire a completed slot.

Template and schedule lifecycle: creation validation (name, goal, purpose,
budget overrides), the due-scan requiring a timezone-aware timestamp,
enable/disable.

Enter through `run_due_once` and `recover_startup` when the claim is about what
the worker does; through `process_fire` when the claim is about the decision.

A crash *during* firing belongs in `crash/`. Assert here only that the fire
transaction is atomic with the task it originates.

## What not to test

- Cron parsing exhaustively. A handful of expressions covering the field types.
- Every timezone. UTC computation plus the two DST transitions is the claim.
- Real elapsed time, ever.
- The originated task's own execution (`integration/`).
- Both `due_schedules` and `process_fire` for the same condition when one gate
  decides it.

## Budget

**~25 test functions.** Firing outcomes 7, clock movement and catch-up 7,
template and schedule lifecycle 6, worker entry points 5, fire-entry 5.

Fake: the clock, and the model behind any originated task. Real: the store, the
cron parser, and the firing transaction.
