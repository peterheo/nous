# CLAUDE.md — `tests/crash/`

Idempotency, crash recovery, and worker concurrency. One question, repeatedly:

> Can this state lead to a duplicate side effect?

For transactional tools the answer must be no. For genuinely ambiguous calls
the acceptable outcomes are *reconcile* or *ask the user* — never blind replay.
§20 worker/concurrency lives here, not in `store/`.

## Invariants

1. **No crash point produces a duplicate external side effect.**
2. **An ambiguous send is parked for an explicit decision**, with a result
   saying it will not retry automatically. It is never replayed.
3. **A restart resumes from the last checkpoint** without re-executing a
   completed action.
4. **Recovery is atomic for a batch.** A crash before finalization leaves a
   recognizable batch; startup recovery fails all members together.
5. **Only one worker wins a claim.** No job is lost, and no job stays
   permanently claimed by a dead process.
6. **Interruption is not failure.** A released job does not move one strike
   closer to dead.
7. **A cancellation arriving mid-execution discards the result** rather than
   killing an in-flight tool — and the pointer stays until that tool's own
   completion boundary clears it.

## What to test

**The crash matrix**, one table-driven test over these boundaries for one
representative external action, restarting after each:

```text
before intent commit · after intent commit · before send · during send ·
after send · before receipt persist · after receipt persist ·
before task checkpoint
```

Assert the recovered state and that the side-effect count did not increase.
Run once against a transactional tool and once against a fire-and-forget one.

**Worker races** — two claimants on one job; a worker dying after claim; a
reclaim at startup; a cancel during execution; a priority job behind a backlog.
Assert one side effect, no lost job, no permanently claimed dead job, priority
order respected.

Use the store's own injection hooks, with a `Crash` exception distinct from any
harness error.

## What not to test

- Rollback of a single transaction (`store/`); here the unit is *crash,
  restart, then what*.
- Every tool at every crash point. One transactional and one fire-and-forget
  representative covers the classes.
- Real process kills or subprocess restarts.
- Thread-level interleavings the single-worker design cannot produce.
- Recovery messages' exact prose. Assert the message names the legal
  alternative, not its wording.

## Budget

**~25 test functions.** Crash matrix 8 (each parametrized over the
boundaries), restart and resume 6, batch recovery 4, worker races 7.

Fake: the network, the model, the clock, and the process boundary. The store,
the worker, and the queue are real.
