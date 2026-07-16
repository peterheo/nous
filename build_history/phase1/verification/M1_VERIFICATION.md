# M1 Verification — Store + turn commit

- **Verified:** 2026-07-11 (retroactively, after M2–M6 were verified)
- **Commits verified:** `c31e240`, `4bf8048`, `b188d1a`, `3805a24`
- **Suite state:** `pytest -q tests/m1` → 7 passed; full suite green at time of writing
- **Verdict:** complete and correct

## Scope note

M1 was implemented and committed before the verification pass that covered
M2–M6, so this report is retroactive and lighter than the others: the M1
acceptance tests were re-run and mapped to the spec criteria, but the store
code was not re-reviewed line by line in isolation. It was, however, read
incidentally and repeatedly during the M2–M6 verifications, all of which
build on this layer.

## Acceptance criteria (BUILD_SPEC §8, M1)

| Criterion | Evidence |
|---|---|
| Turn-commit atomicity: injected exception between turn insert and session update leaves NO partial rows | `tests/m1/test_store.py::test_turn_commit_is_atomic_when_failure_is_injected` |
| Optimistic version conflict retries once, then errors | `test_version_conflict_retries_once_then_raises`, `test_stale_expected_version_is_reloaded_once` |
| Events are strictly increasing | `test_events_are_strictly_increasing` |

Additional M1 coverage beyond the letter of the criteria: migration
idempotency and shipped config defaults
(`test_migration_is_idempotent_and_config_defaults_ship`), missing
`config.toml` raising instead of silently defaulting
(`test_missing_config_file_raises`), and the migration runner rejecting
pragma statements (`test_migration_statements_reject_pragmas`).

## Indirect evidence from later verifications

- M2's `test_storage_failure_returns_500_with_trace_id_and_commits_nothing`
  re-exercises the turn-commit rollback through the HTTP surface.
- M4's supersession and M6's deletion crash-injection tests reuse the same
  transaction helper and injection-hook pattern, and both demonstrated clean
  rollback of multi-statement transactions.
- The FTS triggers and schema from migration 0001 were confirmed correct
  during the M4 verification (supersession FTS sync) and the M6 verification
  (deletion trigger interplay).

## Findings

None new. Pre-existing deviations are recorded in DECISIONS.md (WAL pragma
established by the connection rather than the migration, legacy `src/` test
relocation, 32-bit ID entropy risk accepted).

## Revisions made during verification

None.
