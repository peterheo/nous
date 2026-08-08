# CLAUDE.md — `tests/scheduler/`

Schedules, templates, and the firing decision. Schedulers accumulate
edge cases faster than any other subsystem here, and most of those cases are
about time behaving badly.

**Use a fake clock. Never make a test wait in real time.** A `sleep` in this
directory is a defect.

## Invariants

1. **Exactly-once firing.** One scheduled instant originates at most one
   task, whatever happens — a duplicate scheduler invocation, a retry, a
   replayed job, a crash and restart.
2. **Bounded catch-up.** After downtime, a recent missed fire runs; a stale
   one is recorded and abandoned. A long outage never produces a burst.
3. **Every outcome advances `next_fire_at`.** A suppressed fire that left the
   pointer in the past would be re-evaluated forever.
4. **Every suppression records exactly one reason** — missed, overlap,
   capped, duplicate. The decision is one transaction: it either originates a
   task or says why it did not, never both and never neither.
5. **A template cannot raise its own budget ceiling.** An override is a
   reduction.
6. **A live schedule pins its template against removal.**
7. **Schedule instants are computed in UTC**, so a DST discontinuity has one
   unambiguous answer rather than a missing or doubled hour.

## What to test

The firing decision, once per outcome: fired, duplicate, overlap, capped,
missed, not-due, disabled.

Clock movement, which is where the real bugs are:

```text
catch-up within grace · too-old missed fire · machine down during the slot ·
clock moved backward · clock moved forward across many slots ·
DST spring forward · DST fall back
```

A large forward jump must fire **once**, not once per missed slot. A backward
jump must not re-fire a completed slot.

Template and schedule lifecycle: creation validation (name, goal, purpose,
budget overrides), the due-scan requiring a timezone-aware timestamp, and
enable/disable.

A crash *during* firing belongs in `crash/`. Assert here only that the fire
transaction is atomic with the task it originates.

## What not to test

- Cron parsing exhaustively. A handful of expressions covering the field
  types; the parser is not the invariant.
- Every timezone. UTC computation plus the two DST transitions is the claim.
- Real elapsed time, ever.
- The originated task's own execution. That is `integration/`.
- Both `due_schedules` and `process_fire` for the same condition when one
  gate decides it.

## Budget

**~20 test functions.** Roughly: firing outcomes 7, clock movement and
catch-up 7, template and schedule lifecycle 6, worker entry points 5. The last
set was added on 2026-08-08: `harness/schedule/fire.py` is the only path
`jobs/worker.py` uses and it had 0% coverage, so the store-level catch-up
decision was proven while nothing proved the caller supplied `startup=True`.
Enter through `run_due_once` and `recover_startup` when the claim is about what
the worker does; enter through `process_fire` when the claim is about the
decision itself.

Fake: the clock, and the model behind any originated task. Real: the store,
the cron parser, and the firing transaction.
