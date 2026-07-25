"""Acceptance: migration 13 widens artifact_type without losing calendar rows.

Rebuilding a table to widen a CHECK is the one step in this change that could
destroy data, so it is tested against a database that already holds a calendar
artifact rather than against an empty one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.store import db


def _artifact_types(database):
    with database.connect() as connection:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'memory_artifacts'"
        ).fetchone()
    return row["sql"]


def test_both_artifact_types_are_accepted(database):
    schema = _artifact_types(database)

    assert "'calendar_event'" in schema
    assert "'answer_claim'" in schema


def _apply_through(database, last_version: int) -> None:
    """Apply the numbered migrations up to and including ``last_version``."""
    migrations = sorted((Path(db.__file__).parent / "migrations").glob("*.sql"))
    with db.transaction(database) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
    for migration in migrations:
        version = int(migration.stem.partition("_")[0])
        if version > last_version:
            break
        with db.transaction(database) as connection:
            connection.executescript(migration.read_text())
            connection.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, "2026-07-01T00:00:00Z"),
            )


def test_an_existing_calendar_artifact_survives_the_rebuild(tmp_path):
    """Apply migrations up to 12, seed a calendar row, then migrate to 13."""
    database = db.Database(tmp_path / "rebuild.db")
    _apply_through(database, 12)
    with db.transaction(database) as connection:
        connection.execute(
            "INSERT INTO memories (memory_id, type, subject_key, value, source_type, "
            "confidence, valid_from, created_at) VALUES ('mem_x', 'episodic', "
            "'calendar.event.abc', 'Verified Calendar event', 'tool_observation', "
            "'explicit', '2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z')"
        )
        connection.execute(
            "INSERT INTO memory_artifacts (memory_id, artifact_key, artifact_type, tool_id, "
            "metadata, distiller_version, observed_at, created_at, updated_at) VALUES "
            "('mem_x', 'gcal:event:abc', 'calendar_event', 'mcp.gcal.create_event', '{}', 1, "
            "'2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z')"
        )

    db.initialize(database, vector_dimension=8)

    with database.connect() as connection:
        rows = connection.execute("SELECT * FROM memory_artifacts").fetchall()
        indexes = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'memory_artifacts'"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["artifact_key"] == "gcal:event:abc"
    assert rows[0]["artifact_type"] == "calendar_event"
    assert rows[0]["tool_id"] == "mcp.gcal.create_event"
    assert {row["name"] for row in indexes} >= {
        "idx_memory_artifacts_type",
        "idx_memory_artifacts_tool",
    }


def test_the_scratch_table_does_not_survive(database):
    with database.connect() as connection:
        leftovers = connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'memory_artifacts_pre_answers'"
        ).fetchall()

    assert leftovers == []


@pytest.mark.parametrize("artifact_type", ["reminder", "answer", ""])
def test_unknown_artifact_types_are_still_refused(database, artifact_type):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(database) as connection:
            connection.execute(
                "INSERT INTO memories (memory_id, type, subject_key, value, source_type, "
                "confidence, valid_from, created_at) VALUES ('mem_y', 'episodic', 'k', 'v', "
                "'assistant_claim', 'explicit', '2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z')"
            )
            connection.execute(
                "INSERT INTO memory_artifacts (memory_id, artifact_key, artifact_type, tool_id, "
                "metadata, distiller_version, observed_at, created_at, updated_at) VALUES "
                "('mem_y', 'k', ?, 't', '{}', 1, '2026-07-01T00:00:00Z', "
                "'2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z')",
                (artifact_type,),
            )
