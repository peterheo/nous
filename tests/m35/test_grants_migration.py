"""M35 acceptance: migration 0012 applies and rolls back cleanly."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing

import pytest

from harness.store import db

MIGRATIONS = db._MIGRATIONS
GRANTS_MIGRATION = MIGRATIONS / "0012_grants.sql"
GRANTS_VERSION = 12


@pytest.fixture
def pre_grants_database(tmp_path, monkeypatch):
    """A database migrated through 0011 only — a copy of the production schema."""
    staged = tmp_path / "migrations"
    staged.mkdir()
    for migration in sorted(MIGRATIONS.glob("*.sql")):
        if int(migration.stem.partition("_")[0]) < GRANTS_VERSION:
            shutil.copy(migration, staged / migration.name)
    database = db.Database(tmp_path / "harness.db")
    monkeypatch.setattr(db, "_MIGRATIONS", staged)
    db.initialize(database, vector_dimension=8)
    monkeypatch.setattr(db, "_MIGRATIONS", MIGRATIONS)
    return database


def _tables(database: db.Database) -> set[str]:
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row["name"] for row in rows}


def test_migration_applies_on_production_schema_copy(pre_grants_database):
    database = pre_grants_database
    assert "corrections" not in _tables(database)

    db.initialize(database, vector_dimension=8)

    assert {"corrections", "standing_grants"} <= _tables(database)


def test_migration_rolls_back_cleanly_on_failure(pre_grants_database, monkeypatch):
    database = pre_grants_database
    original = db._statements
    statements = list(original(GRANTS_MIGRATION.read_text(encoding="utf-8")))

    def poisoned(sql: str):
        parsed = list(original(sql))
        if parsed == statements:
            return [*parsed, "INSERT INTO no_such_table VALUES (1);"]
        return parsed

    monkeypatch.setattr(db, "_statements", poisoned)
    with pytest.raises(sqlite3.OperationalError):
        db.initialize(database, vector_dimension=8)
    monkeypatch.undo()

    assert "corrections" not in _tables(database)
    with closing(database.connect()) as connection:
        applied = connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = ?", (GRANTS_VERSION,)
        ).fetchone()
    assert applied is None

    db.initialize(database, vector_dimension=8)
    assert "corrections" in _tables(database)


def test_migration_is_idempotent(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    db.initialize(database, vector_dimension=8)
    with closing(database.connect()) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = ?", (GRANTS_VERSION,)
        ).fetchone()[0]
    assert count == 1


@pytest.mark.parametrize(
    ("column", "value"),
    [("kind", "approve"), ("kind", "")],
)
def test_correction_kind_check_constraint(tmp_path, column, value):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    with db.transaction(database) as connection:
        connection.execute(
            "INSERT INTO sessions (session_id, created_at, last_active_at, version) "
            "VALUES ('sess_1', '2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z', 1)"
        )
        connection.execute(
            "INSERT INTO tasks (task_id, goal, status, session_id, budgets, spent, "
            "deadline_at, created_at, updated_at, version, origin) VALUES ('task_1', 'g', "
            "'completed', 'sess_1', '{}', '{}', '2026-07-02T00:00:00Z', "
            "'2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z', 1, 'api')"
        )
        connection.execute(
            "INSERT INTO plans (plan_id, task_id, version, created_at) "
            "VALUES ('plan_1', 'task_1', 1, '2026-07-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO plan_steps (step_id, plan_id, seq, description, tools, status, "
            "completion_criteria) VALUES ('step_1', 'plan_1', 1, 'd', '[]', 'completed', '[]')"
        )
        connection.execute(
            "INSERT INTO actions (action_id, task_id, step_id, tool_id, arguments, "
            "arguments_hash, idempotency_key, requires_confirmation, status, created_at, "
            "updated_at) VALUES ('action_1', 'task_1', 'step_1', 't', '{}', 'h', 'k', 1, "
            "'completed', '2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(database) as connection:
            connection.execute(
                f"INSERT INTO corrections (correction_id, action_id, {column}, created_at) "  # noqa: S608
                "VALUES ('corr_1', 'action_1', ?, '2026-07-01T00:00:00Z')",
                (value,),
            )


def test_standing_grants_ships_empty_with_no_writer(tmp_path):
    """The table lands now (one §5 migration); every writer is M36."""
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    with closing(database.connect()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM standing_grants").fetchone()[0] == 0

    from harness.store import grants

    assert not hasattr(grants, "create_grant")
    assert not hasattr(grants, "suspend_grant")
