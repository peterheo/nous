# Verification — Checkpoint retirement and the unified dispatch contract

- **Verified:** 2026-08-08 against the running deployment on peter-sys
- **Commit verified:** `4f4d2f2 refactoring work`
- **Spec amendments:** `BUILD_SPEC_PHASE3.md` §5 and §5.1, ratified by the
  operator 2026-08-07 before any code was written (DECISIONS.md)
- **Full offline suite:** 615 passed, 6 deselected; `ruff check` and
  `ruff format --check` clean
- **Verdict:** complete; migration `0019` applied to live data without loss

## Method

Migration `0019` was applied twice to a copy of the live database before the
deploy, then to the live database by the container's startup migration runner.
Row counts and integrity were compared on both sides of the change. The
running image was then interrogated directly to confirm the retired symbols
are gone and the unified ones are present, rather than inferring it from the
build succeeding.

Pre-migration snapshot taken with the SQLite backup API inside the container to
`/data/harness.db.pre-0019` (900 `checkpoints` rows, `integrity_check ok`),
alongside the 2026-08-08T03:30:00Z daily backup present on both disks.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| `checkpoints` table removed from live data | `select 1 from sqlite_master where name='checkpoints'` → absent |
| `tasks.checkpoint_id` removed | `pragma table_info(tasks)` no longer lists it |
| No data lost to the migration | tasks 170, actions 372, plans 241, events 9031, memories 324, sessions 63 — all non-zero and consistent with pre-deploy counts plus live activity |
| Database intact | `pragma integrity_check` → `ok`; `pragma foreign_key_check` → 0 rows |
| Audit history preserved | 900 historical `checkpoint_written` rows still in `events`; the amendment deliberately does not rewrite an append-only record |
| Retired symbols gone from the running image | `hasattr(tasks, "write_checkpoint")` → False |
| Unified contracts live | `tasks._dispatch` and `tasks._settle_actions` both present |
| Harness serves after the change | `/health` 200 OK; worker `alive=True`, `crashes=0`, WAL 0 bytes |

## Carried forward

`/health` still reports `degraded` after the deploy, and correctly: three jobs
have been `dead` since 2026-08-06T17:32 from a llama.cpp cold-start 503 under
the pre-backoff retry policy (2 undelayed attempts). The retry fault itself is
already repaired in `[jobs]` (`max_attempts = 4`, `retry_backoff_s = 8.0`).
What remains is that a dead job whose task has since gone terminal can never
leave `dead` — both tasks here are terminal (`task_a86c2e43` expired,
`task_708c892e` failed) — so the health predicate is pinned by residue rather
than by anything actionable. The `jobs` CLI has `list`, `show`, and `requeue`
only. Open for a remove/repair/augment decision; not addressed here.

The revision guard `P5_REVISION_CHANGES_NOTHING` (`a13119e`) is confirmed
present in the running image. It was committed ~3 hours after the previously
deployed image was built, which is why `task_a9974544` spent its whole
`max_plan_revisions` on 2026-08-08T04:00 re-committing one plan three times.
That path is now deployed but has not yet been observed refusing a live
revision.
