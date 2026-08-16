# Conditional revision and ordinary-job backoff repair

Date: 2026-08-15

## Outcome

Two existing contracts now hold on the production paths that had bypassed
them:

1. Every worker-managed retry is deferred by `[jobs].retry_backoff_s`, not only
   `agent_step` retries.
2. A conditional-no-result revision keeps the one new no-tool reporting step
   the planner was instructed to add, rather than compacting it into an
   invalid completed-only plan.

The last actionable dead extraction was requeued after deployment and
completed. `/health` and Docker both report healthy.

## Fault A — retry delay stopped at one worker branch

`JobSettings` documents four attempts separated by 8, 16, and 32 seconds so a
retry series spans the measured ~32-second llama.cpp cold start.
`jobs.fail` implements that contract when its caller passes
`retry_backoff_s`. `Worker.run_once` passed it for `agent_step`, but the
ordinary handler branch — `extract`, `embed`, `summarize`, `consolidate`, and
the distillation jobs — omitted it and therefore selected the store default of
zero.

Production evidence:

- `job_a77082ad` (`extract`, 2026-08-06) died on two `503` attempts and remained
  the one actionable dead row.
- `job_fc43a8f5` and `job_8474ce1c` (`extract`, 2026-08-15) each recorded three
  `job_failed` events plus `job_dead` in approximately 40 ms. Four attempts
  were four copies of one outage, not four chances to recover.

**Decision: repair.** The generic failure call now receives the same worker
setting as the agent branch. No second retry policy, job-kind allowlist, flag,
or fallback was added.

The existing crash test was strengthened rather than duplicated. It now runs
an ordinary `extract` job through the real worker with a failing handler and
asserts that the queued row has `run_after` and is not immediately claimable.
This test failed red with `run_after=None` before the one-line wiring repair.

## Fault B — normalization deleted the prescribed plan repair

`task_4f03e4b5` successfully listed Gmail metadata, then tried to complete its
candidate-inspection step without a step-local observation. The completion
guard correctly refused it. The audit then recorded:

1. `P5_REVISION_PROGRESS`
2. `P5_REVISION_CHANGES_NOTHING`
3. `guidance_requested`, task parked in `waiting_for_user`

The first rejection initially looked like a model returning completed work
only. Rejected raw plans are not persisted, so the production audit cannot
settle whether the model omitted the reporting step or returned it. The red
integration reproduction found a deterministic fault that made the recovery
invalid regardless: a revised plan containing the exact new no-tool asserted
reporting step named by `_SIDE_EFFECT_GUIDANCE` had that step removed by
`_compact_terminal_assertions` before `validate_plan`. Even a conforming model
therefore reached `P5_REVISION_PROGRESS` as completed work only.

**Decision: repair.** Terminal claim-only presentation stages are still
compacted when unfinished work precedes them. During a revision, the compactor
preserves the terminal assertion only when every preceding step has a completed
identity from the prior plan. In that shape, removing the final step would
erase all remaining work; keeping it lets the model record the no-match claim
and then finish normally. `P5_REVISION_PROGRESS` and
`P5_REVISION_CHANGES_NOTHING` are unchanged.

The regression reproduces the full sequence with real SQLite and the real
agent graph: list metadata, complete the listing, incorrectly attempt to close
the unobserved inspection, revise to completed listing plus no-tool report,
complete the report, finish. Before the repair the scripted planner was called
again because the new step had been deleted; after it, the task completes and
only `list_directory` was dispatched.

No prompt text changed, so no live model-language probe was required. This was
a deterministic normalization defect behind the prompt boundary.

## Verification and deployment

- Focused red/green: 2 passed.
- Owning files: 57 passed.
- Full offline suite: 691 passed, 10 live tests deselected.
- `ruff check .`: clean.
- `ruff format --check .`: 220 files already formatted.
- Pre-deploy backup:
  `/var/backups/nous/daily/harness-20260815T173124Z.db`, 43,241,472 bytes,
  mirrored to `/mnt/backup-disk/nous-backups`.
- Restore drill from the mirrored copy: `integrity_check: ok`; 13,698 events,
  804 jobs, 269 tasks, 399 memories.
- Current-tree initialization against a disposable copy of that backup:
  `integrity_check: ok`, schema version 21.
- Rebuilt `nous-harness:latest`; recreated only the `nous` service.
- Requeued `job_a77082ad`: `done`, attempt 1.
- Final health: `status=ok`, worker alive, crash count 0, queued 0, running 0,
  dead 2, dead actionable 0, last LLM call successful. Docker reports
  `Up (healthy)`; the official `deploy/check-nous.sh` reports WAL size 0 bytes.

The parked restaurant task was not resumed automatically: doing so could
dispatch new Gmail reads or Calendar writes. Its existing receipts and plan
remain available for an explicit user reply.

## Governance

No migration, config change, prompt change, new capability, or spec amendment.
No `DECISIONS.md` entry: both edits restore already-recorded contracts rather
than choosing new behavior.
