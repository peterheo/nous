# Progress

## M1 — Store + turn commit

Implemented validated TOML configuration with all shipped defaults, spec-format IDs and UTC
timestamps, WAL/foreign-key SQLite connections, transactional numbered migrations, append-only
events, session CRUD, and the atomic user/assistant turn commit with optimistic concurrency,
event emission, and extraction-job enqueueing. Acceptance coverage verifies rollback after an
injected mid-transaction failure, a single optimistic retry followed by failure, stale-version
reload, strictly increasing event sequence numbers, idempotent migrations, database pragmas, and
configuration defaults.
