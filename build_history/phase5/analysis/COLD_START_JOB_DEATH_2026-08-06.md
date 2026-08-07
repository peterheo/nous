# Cold-start job death and the task it stranded (2026-08-06)

Opened from an operator question — "what are the dead jobs" — against a
persistent `degraded` health reading. Three dead jobs, two unrelated incidents.

## Incident 1 — `task_a86c2e43`, 2026-08-06 17:32

`job_c383985b` (agent_step) and `job_a77082ad` (extract).

```
17:32:14  llama-gen.service starts    (ActiveEnterTimestamp 13:32:14 EDT, NRestarts=0)
17:32:46  first "all slots are idle"  → 32s to begin serving
17:32:34  task created                 ← 20s in, 12s before the server answers
17:32:35  degraded_retrieval: judge_error      503
17:32:36  job_failed  503  → requeued, claimed on the next 250ms poll
17:32:36  job_dead    503                       both attempts spent in ~1.5s
          task left in `planning`, no job to advance it
20:01:21  container restart → startup reconcile expires it, 2h29m later
```

The model server was never down. It was loading, and llama.cpp answers 503
while it does.

### Fault 1 — retries share one outage

`jobs.fail` re-queued with no `run_after`, so the retry was claimable
immediately. With `max_attempts = 2` that is two attempts inside ~1.5s. Any
unavailability longer than about two seconds is therefore fatal, and a cold
start is always longer.

The `backoff` at `worker.py:319` is the idle-poll backoff for a crashing loop.
It does not space job retries and never did.

### Fault 2 — a dead job strands its task

A dead `agent_step` is never claimed again, so `run_and_reschedule` is not
called and nothing advances or ends the task.

`reconcile` covers the two other orphaning paths — process restart, and an
in-process retry after a worker died mid-dispatch, whose comment at
`loop.py:66` says it exists so a task is not "stranded until the next process
restart". It does **not** cover this one, and would not have helped: on a live
task it acts only when the deadline has passed, and the job dies seconds in
while the deadline is 30 minutes out. Confirmed by writing the test against
`reconcile` first and watching the task stay in `planning`.

## Incident 2 — `task_708c892e`, 2026-08-01 02:20

`job_b5c3ae6b`, and **not** a 503:

```
400 Bad Request  from  peter-sys:11235/v1/chat/completions
```

A 400 is our request being rejected, after 12 steps, 4 tool calls and 2
revisions — the shape of a prompt that outgrew the then-smaller `n_ctx`, before
the 2026-08-01 raise to 32768. The task is already `failed`, so requeueing the
job would do nothing. Left dead deliberately; not repaired here.

## Repairs

Both repairs, decided before code per CLAUDE.md.

1. **Retry spacing.** `jobs.fail` gains `retry_backoff_s` and defers a requeued
   job by `retry_backoff_s * 2 ** (attempts - 1)`. The `run_after` column and
   the `claim_next` predicate already existed, so this corrects the existing
   requeue rather than adding a path. A dead job is never deferred. Shipped
   config: `max_attempts = 4`, `retry_backoff_s = 8.0` → 8s, 16s, 32s, spanning
   56s against a measured 32s cold start. Provisional: one measurement, one
   model, one host.
2. **Ending a task with no driver.** The worker ends the task when its
   `agent_step` job dies, reusing the checkpoint-then-`force_expire` mechanism
   reconciliation already used. `expire_past_deadline` is renamed
   `expire_with_partial_result`, since its trigger is no longer only a
   deadline. `force_expire` is the instrument because §6.1 makes it the one
   transition legal from any non-terminal state, and `planning → failed` is not
   legal from every state a dead job can leave. The partial result still
   reports every confirmed effect, so ending promptly still owes the operator a
   full account.

Nothing was removed.

## Coverage

Red first, all four.

- `tests/store/test_jobs.py::test_a_retry_is_deferred_so_attempts_do_not_share_one_outage`
- `tests/store/test_jobs.py::test_a_dead_job_is_not_deferred`
- `tests/crash/test_worker_races.py::test_a_task_whose_driving_job_dies_does_not_stay_alive_forever`
  — a worker whose agent step raises; reproduced the stranded `planning` task
  exactly before the fix.
- `tests/crash/test_worker_races.py::test_the_configured_retry_backoff_reaches_the_queue`
  — `retry_backoff_s` defaults to 0 in the store so the existing cap-then-die
  tests need no clock, and that default is exactly how this repair could be
  correct in the store and absent in production. Asserts the wiring and that
  the shipped span covers the measured cold start.

Offline suite 584 passed, 6 deselected. `ruff check` and `ruff format --check`
clean.

## Note on the tree

`ruff format .` over the whole repo also reformatted five files belonging to
in-progress Phase 11 work — `harness/store/initiative.py`,
`harness/initiative/classes.py`, `harness/eval/initiative_gates.py`,
`tests/store/test_initiative.py`, `tests/integration/test_request_flow.py`.
Four are untracked, so the reformat is not revertible through git. The changes
are ruff's canonical output and semantically inert, and the release ceremony
requires `ruff format --check .` to pass anyway — but it was not this repair's
call to make, and it is recorded rather than left to be discovered.
