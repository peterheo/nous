# CLAUDE.md — `tests/crash/`

Idempotency, crash recovery, and worker concurrency. This directory answers
one question, repeatedly:

> Can this state lead to a duplicate side effect?

For transactional tools the answer must be no. For genuinely ambiguous calls
the acceptable outcomes are *reconcile* or *ask the user* — never blind
replay.

§20 worker/concurrency lives here rather than in `store/`. It is failure and
interruption behavior, and splitting it from crash recovery would put two
halves of one story in two places.

## Invariants

1. **No crash point produces a duplicate external side effect.**
2. **An ambiguous send is parked for an explicit decision**, with a result
   that says it will not retry automatically. It is never replayed.
3. **A restart resumes from the last checkpoint** without re-executing a
   completed action.
4. **Recovery is atomic for a batch.** A crash before finalization leaves a
   recognizable batch; startup recovery fails all members together so a new
   attempt may retry cleanly.
5. **Only one worker wins a claim.** No job is lost, and no job stays
   permanently claimed by a process that died.
6. **Interruption is not failure.** A released job does not move one strike
   closer to dead.
7. **A cancellation arriving mid-execution discards the result** rather than
   killing an in-flight tool — and the pointer stays until that tool's own
   completion boundary clears it.

## What to test

**The crash matrix**, for one representative external action, injecting a
crash at each boundary and then restarting:

```text
before intent commit · after intent commit · before send · during send ·
after send · before receipt persist · after receipt persist ·
before task checkpoint
```

One table-driven test over these points, asserting the recovered state and
that the side-effect count did not increase, is worth more than eight
hand-written variants. Run it once against a transactional tool and once
against a fire-and-forget one, because their acceptable outcomes differ.

**Worker races** — two claimants on one job; a worker dying after claim; a
reclaim at startup; a cancel arriving during execution; a priority job
arriving behind a backlog. Assert: one side effect, no lost job, no
permanently claimed dead job, priority order respected.

Use the store's own injection hooks. A `Crash` exception distinct from any
harness error, so a genuine failure can never be mistaken for an injected
one.

## What not to test

- Rollback of a single transaction. That is `store/`; here the unit of
  interest is *crash, restart, then what*.
- Every tool at every crash point. One transactional and one fire-and-forget
  representative covers the classes; a third adds runtime, not confidence.
- Real process kills or subprocess restarts. Raising inside the pre-commit
  hook is faithful and three orders of magnitude faster.
- Thread-level interleavings the current single-worker design cannot
  produce. Test the claim contract, not a scheduler you do not control.
- Recovery messages' exact prose. Assert that the message names the legal
  alternative, not its wording.

## Budget

**~25 test functions.** Roughly: crash matrix 8 (each parametrized over the
boundaries), restart and resume 6, batch recovery 4, worker races 7.

Fake: the network, the model, the clock, and the process boundary. The store,
the worker, and the queue are real.
