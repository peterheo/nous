# M4 Verification — Memory store + extraction

- **Verified:** 2026-07-11
- **Commit verified:** `ab6c5cc M4: memory extraction and idle worker`
- **Suite state at verification:** 46 passed (14 M4 cases); `ruff check` and `ruff format --check` clean
- **Verdict:** complete and correct; one housekeeping revision (`c5fd7b9`)

## Method

Line-by-line review of `harness/store/memories.py`,
`harness/memory/{extraction,secrets}.py`, `harness/store/jobs.py`,
`harness/jobs/worker.py`, and the M4 changes to `harness/api/app.py` and
`harness/store/sessions.py`, checked against BUILD_SPEC §5.1 (supersession
contract), §6.4 (extraction post-processing order), §6.6 (job worker), and
design doc §5.7 (trust ladder) and §18.2 (extraction prompt, byte-compared).
Migration 0001's FTS triggers were confirmed to keep `memories_fts` in sync
inside the supersession transaction.

## Acceptance criteria (BUILD_SPEC §8, M4)

| Criterion | Evidence |
|---|---|
| Supersession transaction test passes | `test_supersession_is_atomic_and_updates_fts` — crash injected after the old-row update proves full rollback (old row current, FTS intact, vec row intact, no stray jobs); success path updates all four surfaces in one transaction |
| Non-verbatim source_span rejected | `test_non_verbatim_source_span_is_rejected` — span must be a verbatim substring of the **user** turn; assistant text is context only, never provenance |
| All secret fixtures rejected with events, none stored | `test_all_secret_fixtures_are_rejected_without_leaking` — six parametrized fixtures (AWS key, private-key header, bearer, JWT, `password=`, high-entropy); zero rows stored, one `secret_rejected` event each, pattern name only, secret value absent from payload |
| Pinned and higher-trust rows not superseded (conflict event) | `test_pinned_memory_is_not_superseded`, `test_higher_trust_memory_is_not_superseded`, `test_inferred_candidate_cannot_supersede_explicit_user_fact` |
| Tombstoned subject not re-extracted from an identical old span | `test_tombstoned_span_is_not_reextracted` |

## Additional checks

- §6.4 deterministic post-processing order followed exactly: verbatim →
  secrets → tombstone → supersession → enqueue `embed`.
- Secret scan also covers `subject_key` and `source_span`, so a credential
  cannot be smuggled through a metadata field (hardening beyond the spec,
  documented in DECISIONS.md).
- Tombstone lookup happens **inside** the write transaction — race-free
  against concurrent deletion.
- Exact-duplicate candidates are idempotent no-ops, making a retried
  partially-completed extraction job safe (no self-supersession chain).
- Worker: extract-only claims, priority/created_at ordering with
  `run_after`, idle gate checked before claiming (running jobs never
  aborted), `running` jobs requeued at startup, `attempts >= max_attempts`
  → `dead` + event (`test_worker_retries_once_then_marks_failed_extraction_dead`),
  graceful cancel releases without consuming an attempt.
- Turn commit now carries `trace_id` and `source_event_id` in the extract
  payload while remaining one transaction.

## Findings

1. **Fixed.** `M4_IMPLEMENTATION.md` was untracked — same omission as M3.
   Committed (after confirming content matches the built system) as
   `c5fd7b9`, with user approval.

## Revisions made during verification

Only the documentation commit above; no code changes were needed.
