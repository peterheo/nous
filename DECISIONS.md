# Decisions

## M1

The pre-existing `src/` tree implements an older architecture, includes features beyond the
current stop lines, and contains uncommitted user work. It is retained unchanged to avoid
destroying user changes, excluded from Ruff, and not imported by the new `harness/` package.
The normative implementation follows `BUILD_SPEC.md` alongside it. No dependency deviation was
made; project metadata now contains only the allowlisted runtime and development dependencies.

The `PRAGMA journal_mode=WAL;` line shown at the top of the `BUILD_SPEC.md` §5 migration
listing is not included in `0001_init.sql`. Migrations execute inside `BEGIN IMMEDIATE`, where
SQLite cannot change the journal mode, so the statement could never take effect there — it only
appeared to work because every connection already sets WAL. WAL is established (persistently
for the database file) by `Database.connect()`, which the migration runner also uses, and the
runner now rejects pragma statements in migration files so connection settings cannot silently
drift back into schema files. The `wal` journal mode is asserted by the M1 tests.

The legacy test modules and their `conftest.py` were relocated unchanged from `tests/` to
`src/tests/`, next to the architecture they exercise. The conftest imports `src`, which requires
`llama_cpp` — not on the dependency allowlist — and, sitting at the `tests/` root, it broke
collection of the harness suite in an allowlist-only environment. The old environment masked
this by having extra packages installed. `tests/fixtures/test_cases.json` stays where the legacy
`eval/runner.py` expects it by path. The default `pytest -q` suite now collects only harness
tests and runs offline with allowlisted dependencies, as the specification requires.

Identifiers use `secrets.token_hex(4)` as `BUILD_SPEC.md` requires. Documented risk, accepted
without change: 32 bits of entropy reaches a ~50% birthday-collision probability around 77k
IDs, and turn IDs are primary keys, so a collision would abort that turn commit with an
`IntegrityError` (atomically — no partial state) rather than retry. Acceptable for a
single-user assistant at Phase 1–2 scale; revisit only if the spec revises the ID format.

## M2

No M2 route requests structured control output: the router that sets `candidate_tools` and the
tool gateway both arrive in M3, so `/chat` always uses plain chat. The §6.1 structured-output
failure contract (one retry with the same schema, then plain-chat fallback plus an
`invalid_control_output` event) is implemented in `generate_response` and its acceptance tests
drive that function directly with the fake; M3 wires it to live traffic.

The specification names no database file path. The production app uses `harness.db` in the
working directory; tests inject a temporary-directory database through the `create_app` factory.

`uvicorn harness.api.app:app` (the documented run command) is served by a lazy ASGI wrapper so
importing the module has no side effects (no config read, no database creation) — tests import
`create_app` from the same module. Consequence: binding a non-localhost host with an empty
bearer token is rejected when the first request builds the app, not at process startup; every
request then fails with a 500 (fails closed, nothing is served unauthenticated).

An unknown `session_id` returns 404 (the specification does not assign a status). The bearer
check, when the configured host is not 127.0.0.1, applies to every route including `/health`,
and compares with `hmac.compare_digest`. Empty messages are accepted and committed; the
specification does not forbid them and the CLI treats an empty line as quit.

