"""M31 acceptance: migration 0009 applies and rolls back cleanly."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing

import pytest

from harness.store import db

MIGRATIONS = db._MIGRATIONS
LIFECYCLE_MIGRATION = MIGRATIONS / "0009_lifecycle.sql"
LIFECYCLE_VERSION = 9


@pytest.fixture
def pre_lifecycle_database(tmp_path, monkeypatch):
    """A database migrated through 0008 only — a copy of the production schema."""
    staged = tmp_path / "migrations"
    staged.mkdir()
    for migration in sorted(MIGRATIONS.glob("*.sql")):
        # Everything from 0009 on is Phase 8 and builds on this migration
        # (0010 alters a table 0009 creates), so the staged copy stops before it.
        if int(migration.stem.partition("_")[0]) < LIFECYCLE_VERSION:
            shutil.copy(migration, staged / migration.name)
    database = db.Database(tmp_path / "harness.db")
    monkeypatch.setattr(db, "_MIGRATIONS", staged)
    db.initialize(database, vector_dimension=8)
    monkeypatch.setattr(db, "_MIGRATIONS", MIGRATIONS)
    return database


def _columns(database: db.Database, table: str) -> dict[str, sqlite3.Row]:
    with closing(database.connect()) as connection:
        rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"]: row for row in rows}


def _tables(database: db.Database) -> set[str]:
    with closing(database.connect()) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row["name"] for row in rows}


def _seed_memory(database: db.Database, memory_id: str = "mem_00000001") -> None:
    with db.transaction(database) as connection:
        connection.execute(
            "INSERT INTO memories (memory_id, type, subject_key, value, source_type, "
            "confidence, valid_from, created_at) "
            "VALUES (?, 'semantic', 'profile.test', 'value', 'user_statement', "
            "'explicit', '2026-07-24T00:00:00Z', '2026-07-24T00:00:00Z')",
            (memory_id,),
        )


def test_migration_applies_on_production_schema_copy(pre_lifecycle_database):
    database = pre_lifecycle_database
    _seed_memory(database)
    assert "validity_class" not in _columns(database, "memories")

    db.initialize(database, vector_dimension=8)

    columns = _columns(database, "memories")
    for name in ("validity_class", "lifecycle_valid_until", "lifecycle_status", "partition"):
        assert name in columns, f"missing column {name}"
    assert {"contradiction_digests", "contradiction_items"} <= _tables(database)

    # The pre-existing row picked up the shipped defaults.
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT validity_class, lifecycle_valid_until, lifecycle_status, partition "
            "FROM memories WHERE memory_id = 'mem_00000001'"
        ).fetchone()
    assert row["validity_class"] == "durable"
    assert row["lifecycle_valid_until"] is None
    assert row["lifecycle_status"] == "active"
    assert row["partition"] == "personal"


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("validity_class", "eternal"),
        ("lifecycle_status", "expired"),
        ("partition", "secret"),
    ],
)
def test_migration_check_constraints_reject_unknown_values(tmp_path, column, value):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(database) as connection:
            connection.execute(
                f"INSERT INTO memories (memory_id, type, subject_key, value, source_type, "  # noqa: S608
                f"confidence, valid_from, created_at, {column}) "
                "VALUES ('mem_bad00001', 'semantic', 'k', 'v', 'user_statement', "
                "'explicit', '2026-07-24T00:00:00Z', '2026-07-24T00:00:00Z', ?)",
                (value,),
            )


def test_migration_rolls_back_cleanly_on_failure(pre_lifecycle_database, monkeypatch):
    database = pre_lifecycle_database
    _seed_memory(database)

    original = db._statements
    statements = list(original(LIFECYCLE_MIGRATION.read_text(encoding="utf-8")))

    def poisoned(sql: str):
        parsed = list(original(sql))
        if parsed == statements:
            return [*parsed, "INSERT INTO no_such_table VALUES (1);"]
        return parsed

    monkeypatch.setattr(db, "_statements", poisoned)
    with pytest.raises(sqlite3.OperationalError):
        db.initialize(database, vector_dimension=8)
    monkeypatch.undo()

    # The whole migration rolled back: no columns, no version row.
    assert "validity_class" not in _columns(database, "memories")
    assert "contradiction_digests" not in _tables(database)
    with closing(database.connect()) as connection:
        applied = connection.execute("SELECT 1 FROM schema_migrations WHERE version = 9").fetchone()
    assert applied is None

    # And it applies cleanly afterwards; the seeded row is intact throughout.
    db.initialize(database, vector_dimension=8)
    assert "validity_class" in _columns(database, "memories")
    with closing(database.connect()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 1


def test_migration_is_idempotent(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    db.initialize(database, vector_dimension=8)
    with closing(database.connect()) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 9"
        ).fetchone()[0]
    assert count == 1
