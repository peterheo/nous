# M6 Verification — Summaries + core memory + CLI

- **Verified:** 2026-07-11
- **Commit verified:** `be85bb7 M6: summaries core memory and deletion`
- **Suite state at verification:** 61 passed (7 M6 cases); `ruff check` and `ruff format --check` clean
- **Verdict:** complete and correct; no revisions required

## Method

Line-by-line review of `harness/memory/{summarize,consolidate}.py`,
`harness/store/{core,summaries}.py`, the deletion path in
`harness/store/memories.py`, `harness/store/jobs.py` maintenance
scheduling, the §6.8 endpoints in `harness/api/app.py`, and
`harness/cli/memory.py`, checked against BUILD_SPEC §5.1 (deletion
contract), §6.5, §6.8, and design doc §5.8. Two behaviors were probed
empirically beyond the tests (see below).

## Acceptance criteria (BUILD_SPEC §8, M6)

| Criterion | Evidence |
|---|---|
| Window roll produces a summary without deleting raw turns | `test_window_roll_writes_cumulative_summary_without_deleting_turns` — oldest complete turn pairs summarized; turn list byte-identical before/after; 300-token cap enforced deterministically (1200-char cut), not merely requested |
| Small diff auto-applies; large diff holds at `pending_review` with OLD version serving | `test_small_diff_applies_and_large_diff_keeps_old_version_served` — line-level `SequenceMatcher` fraction; `served()` selects `pending_review = 0` so the serving guarantee is the query itself; approval flip tested |
| User edit creates a version with `created_by='user'` | `test_user_core_edit_creates_user_version` and `test_memory_and_core_http_management` (via `PUT /core-memory`) |
| Deletion propagates (FTS gone, vec gone, tombstone present) in one transaction and survives consolidation | `test_deletion_is_atomic_and_survives_consolidation` — crash injected mid-transaction rolls back value, embedding, and FTS row; after real deletion all three surfaces verified clean plus `memory_deleted` event; subsequent consolidation contains the deleted fact in neither model input nor rebuilt digest |

## Additional checks

- Deletion's FTS mechanics are correct for external-content FTS5: the
  blanking UPDATE fires the sync trigger (removing the original indexed
  text), then an explicit `'delete'` command removes the blank replacement
  row the trigger inserted.
- `delete` enqueues the core rebuild in the same transaction (design §5.8's
  "mark for rebuild"), deduplicated against active consolidations.
- Pinned memory values carried verbatim into the digest
  (`test_pinned_memory_is_carried_verbatim`); consolidation fails for
  bounded retry rather than silently truncating a pin over budget.
- Consolidation triggers after `trigger_after_sessions` new sessions,
  tracked through job payloads (no new schema state); a held review blocks
  further automatic consolidations (documented policy).
- Full §6.8 surface present with CLI wrapping every operation; user
  creations are `user_statement`/`explicit`; PATCH edits supersede with an
  `expected_current_id` race guard, and `allow_pinned_supersession` is
  granted only to the user path — extraction still cannot displace a pin.
- Secrets detector applied to model-generated summaries/digests and to all
  user-supplied memory/core writes, with pattern-only events; core edits
  over the token budget rejected (422).
- Worker schedules and executes due summarize/consolidate jobs behind the
  same idle gate (`test_worker_schedules_due_summary_and_consolidation`);
  chat now injects the served core digest and latest cumulative summary.

## Empirical probes

1. `utc_now()` resolution confirmed at microseconds with consecutive calls
   measurably distinct — the claim-order dependence in the worker test
   (summarize before consolidate, ordered by `created_at`) is sound.
2. The ordering-sensitive worker test was run 10× consecutively: 10/10
   passes.

## Findings (non-blocking, accepted)

1. Theoretical flake: if two `enqueue_in_transaction` calls in one
   transaction ever produced identical microsecond timestamps, claim order
   would fall to the random job-ID tiebreak and the worker-scheduling test
   could fail. This was resolved post-M7 on 2026-07-11 by using SQLite
   `rowid` (insertion order) as the deterministic tiebreak; see
   `DECISIONS.md` and `PROGRESS.md`.
2. `GET /core-memory/pending` is an additive endpoint beyond §6.8, needed
   for CLI review of held candidates; documented in DECISIONS.md and does
   not change serving semantics.

## Revisions made during verification

None. (`M6_IMPLEMENTATION.md` was included in the milestone commit — the
M3/M4 omission did not recur.)
