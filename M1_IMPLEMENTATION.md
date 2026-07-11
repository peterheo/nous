# M1 Implementation: Store and Turn Commit

## Purpose

Milestone M1 establishes the durable storage foundation for the local assistant. It implements
configuration loading, identifiers and timestamps, SQLite initialization and migrations,
append-only events, session persistence, and the atomic conversational turn commit required by
`BUILD_SPEC.md`.

The implementation lives under `harness/` and does not depend on the older `src/` architecture.

## Summary of Changes

### Project configuration

`pyproject.toml` was updated to describe the local assistant harness, require Python 3.12, package
the new `harness` namespace, and contain only dependencies from the build specification's
allowlist. Ruff now targets Python 3.12.

The pre-existing `src/` tree is excluded from Ruff because it belongs to an older architecture,
contains features beyond the current build's stop lines, and had uncommitted user changes. It was
left intact rather than destructively rewritten or deleted.

### Runtime settings

`config.toml` contains every default specified in `BUILD_SPEC.md`, including server, model,
embedding, context-budget, memory, job, consolidation, and workspace settings.

`harness/config.py` defines immutable Pydantic models for those sections and rejects unknown
configuration fields. `load()` reads TOML with the Python standard library and resolves the bearer
token from the configured environment-variable name. The token is excluded from model
representations and serialization so it is not accidentally logged or persisted.

`load()` requires the configuration file to exist and raises `FileNotFoundError` otherwise.
An earlier revision silently fell back to built-in defaults for a missing file, which would have
hidden a missing or misplaced `config.toml` — and made tests of the shipped defaults vacuous,
since they would pass against the built-in defaults alone.

The module also provides the required token estimate:

```python
estimate_tokens(text) = max(1, len(text) // 4)
```

This deliberately avoids an exact tokenizer dependency because the build specification treats the
estimate as a safety margin and explicitly places exact tokenizer integration out of scope.

### IDs and timestamps

`harness/ids.py` provides two shared helpers:

- `new_id(prefix)` returns lowercase IDs such as `sess_a3f91b02`, using
  `secrets.token_hex(4)` as required.
- `utc_now()` returns an ISO-8601 UTC timestamp ending in `Z`.

Prefix validation prevents malformed or inconsistently cased IDs from entering persistent state.

The 32-bit ID entropy mandated by the specification carries a documented birthday-collision risk
at large row counts; the risk assessment and its acceptance are recorded in `DECISIONS.md`. A
collision would abort its transaction atomically rather than corrupt state.

### SQLite database and migrations

`harness/store/db.py` introduces a small `Database` value object and the public storage primitives:

- Every connection enables `foreign_keys=ON` and WAL journal mode.
- `transaction()` uses `BEGIN IMMEDIATE` and guarantees commit-or-rollback behavior.
- `initialize()` discovers numbered SQL files, applies them in order, and records each applied
  version in `schema_migrations`.
- Migration files are executed statement by statement inside a single transaction.
- Migration files must contain only schema statements; the runner rejects pragmas. SQLite cannot
  change the journal mode inside the migration transaction, so a pragma there would either fail or
  silently do nothing — connection settings belong in `connect()`, which sets WAL persistently for
  the database file. This is a recorded deviation from the specification's migration listing (see
  `DECISIONS.md`).
- Read and write connection lifetimes are explicitly closed.

`harness/store/migrations/0001_init.sql` creates the complete initial schema from the build
specification: sessions, turns, events, memories, tombstones, summaries, core memory, and jobs. It
also creates the FTS5 memory table and insert, update, and delete triggers that keep it synchronized
with `memories`.

The sqlite-vec virtual table is intentionally not created in M1. Vector-table startup and embedding
wiring belong to milestone M5.

### Append-only events

`harness/store/events.py` defines the typed `Event` representation and two public operations:

- `append()` inserts an event using the caller's existing transaction. This is important because
  state changes and their audit records must commit or roll back together.
- `list_events()` returns events in authoritative `event_seq` order.

SQLite's `AUTOINCREMENT` primary key provides a strictly increasing event sequence. Event payloads
are serialized as compact, deterministically ordered JSON for stable inspection and tests.

### Sessions and atomic turn commit

`harness/store/sessions.py` implements typed session and turn records, session creation and lookup,
turn listing, and the M1 transaction contract.

A successful `commit_turn()` performs all of the following in one transaction:

1. Loads the session state.
2. Inserts the user turn.
3. Inserts the assistant turn.
4. Updates the session's turn count, latest committed turn, last-active timestamp, and optimistic
   version.
5. Appends a `turn_committed` event.
6. Enqueues the background `extract` job for the committed turn pair.

The session update includes `WHERE version = ?`. If no row is updated, the transaction is rolled
back, the latest session version is reloaded, and the complete operation is retried once. A second
conflict raises `VersionConflict`. This avoids partially committed turns while preventing an
unbounded retry loop.

Conversation `turn_count` counts committed user/assistant pairs. Rows in `turns` use consecutive
role-level sequence numbers, so the first pair receives sequence numbers 1 and 2, the second pair 3
and 4, and so on. `latest_committed_turn_id` points to the assistant row because that row represents
the completed response visible at the end of the commit.

An optional `after_turn_inserts` injection hook exists specifically for deterministic crash testing.
It runs inside the transaction after both rows are inserted and before session state is updated. It
is not part of normal runtime behavior.

## Atomicity and Failure Behavior

The transaction boundary ensures that a failure at any point leaves none of the turn commit's
effects visible. In particular, an exception after the turn inserts rolls back:

- both turn rows,
- the session update,
- the event, and
- the extraction job.

The caller therefore sees either the entire committed transition or the original session state;
there is no intermediate durable state for a recovery process to interpret.

## Acceptance Tests

`tests/m1/test_store.py` covers the milestone's required behavior:

- An injected failure between turn insertion and session update leaves no partial rows.
- Persistent optimistic conflicts cause exactly one retry and then raise an error. The test uses
  the injection hook to bump the session version inside each attempt's transaction, so both
  attempts conflict through the real `UPDATE ... WHERE version = ?` path, and the assertions
  confirm that nothing — turns, jobs, events, or the concurrent version bump itself — survives
  the rollbacks. An earlier revision monkeypatched the commit internals and therefore exercised
  only the retry loop, never the database.
- A stale expected version is reloaded once and can commit successfully.
- Turn sequence numbers remain consecutive across commits.
- Event sequence numbers are strictly increasing.
- Migration initialization is idempotent, and migration parsing rejects pragma statements.
- WAL mode and foreign-key enforcement are active.
- Shipped configuration defaults and token estimation match the specification. The test loads
  `config.toml` by an absolute path derived from the repository layout, and a companion test
  asserts that a missing configuration file raises instead of silently defaulting — together they
  prove the shipped file, not the built-in defaults, satisfies the specification.

The harness suite (`tests/m1/`, 7 tests) passes with `ruff check .` clean on Python 3.12, the
runtime the project metadata specifies. Earlier revisions were verified on a Python 3.11
environment that also collected the legacy suite (67–69 total passes); the legacy tests have
since been relocated to `src/tests/` because they depend on packages outside the allowlist (see
`DECISIONS.md`), so the default `pytest -q` run now covers exactly the harness.

## Repository Records

`PROGRESS.md` records the completed milestone. `DECISIONS.md` documents why the legacy `src/` tree
was retained and excluded from linting, why the specification's `PRAGMA journal_mode=WAL;`
migration line is instead handled at the connection level, and the accepted collision risk of the
specification-mandated 32-bit IDs. No dependency deviation from the allowlist was introduced.

The milestone implementation was committed as:

```text
c31e240 M1: add atomic store and turn commit
```

## Post-Review Revisions

A verification review of this milestone produced four findings, all addressed:

1. The persistent version-conflict test was rewritten to conflict through the real SQL path via
   the injection hook instead of monkeypatching the commit function away.
2. `config.load()` now raises `FileNotFoundError` for a missing file, and the configuration test
   loads the shipped `config.toml` by absolute path, so it can no longer pass vacuously against
   built-in defaults.
3. The inert `PRAGMA journal_mode=WAL;` was removed from migration 0001 (it cannot take effect
   inside the migration transaction), the redundant WAL-setup connection in `initialize()` was
   removed, and the migration runner now rejects pragma statements outright.
4. The 32-bit ID birthday-collision risk was assessed and recorded in `DECISIONS.md`; the format
   is specification-mandated and a collision fails atomically, so no code change was made.
