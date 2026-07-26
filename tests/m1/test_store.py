from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from harness.config import estimate_tokens, load
from harness.ids import new_id
from harness.store import db, events, sessions

CONFIG_TOML = Path(__file__).resolve().parents[2] / "config.toml"


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    return database


def test_turn_commit_is_atomic_when_failure_is_injected(database):
    session = sessions.create(database)

    def fail_after_turn_inserts(_connection: sqlite3.Connection) -> None:
        raise RuntimeError("injected crash")

    with pytest.raises(RuntimeError, match="injected crash"):
        sessions.commit_turn(
            database,
            session_id=session.session_id,
            expected_version=session.version,
            user_content="hello",
            assistant_content="hi",
            trace_id=new_id("trace"),
            after_turn_inserts=fail_after_turn_inserts,
        )

    assert sessions.list_turns(database, session.session_id) == []
    unchanged = sessions.get(database, session.session_id)
    assert unchanged.turn_count == 0
    assert unchanged.latest_committed_turn_id is None
    assert events.list_events(database) == []
    assert sessions.list_jobs(database) == []


def test_version_conflict_is_not_retried_below_generation_boundary(database):
    session = sessions.create(database)
    attempts = 0

    def bump_version_inside_transaction(connection: sqlite3.Connection) -> None:
        nonlocal attempts
        attempts += 1
        connection.execute(
            "UPDATE sessions SET version = version + 1 WHERE session_id = ?",
            (session.session_id,),
        )

    with pytest.raises(sessions.VersionConflict):
        sessions.commit_turn(
            database,
            session_id=session.session_id,
            expected_version=session.version,
            user_content="hello",
            assistant_content="hi",
            trace_id=new_id("trace"),
            after_turn_inserts=bump_version_inside_transaction,
        )

    assert attempts == 1
    assert sessions.list_turns(database, session.session_id) == []
    assert sessions.get(database, session.session_id).version == session.version
    assert events.list_events(database) == []
    assert sessions.list_jobs(database) == []


def test_stale_expected_version_is_rejected_without_appending(database):
    session = sessions.create(database)
    first = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="one",
        assistant_content="first",
        trace_id=new_id("trace"),
    )

    with pytest.raises(sessions.VersionConflict):
        sessions.commit_turn(
            database,
            session_id=session.session_id,
            expected_version=session.version,
            user_content="two",
            assistant_content="second",
            trace_id=new_id("trace"),
        )

    assert first.session.version == 1
    assert [turn.seq for turn in sessions.list_turns(database, session.session_id)] == [1, 2]


def test_partition_change_increments_session_version(database):
    session = sessions.create(database)

    changed = sessions.set_partition(database, session.session_id, "work", trace_id=new_id("trace"))
    unchanged = sessions.set_partition(
        database, session.session_id, "work", trace_id=new_id("trace")
    )

    assert changed.partition == "work"
    assert changed.version == session.version + 1
    assert unchanged.version == changed.version


def test_events_are_strictly_increasing(database):
    with db.transaction(database) as connection:
        first = events.append(
            connection,
            trace_id=new_id("trace"),
            event_type="first",
        )
        second = events.append(
            connection,
            trace_id=new_id("trace"),
            event_type="second",
        )

    stored = events.list_events(database)
    assert [event.event_seq for event in stored] == [first.event_seq, second.event_seq]
    assert stored[0].event_seq < stored[1].event_seq


def test_migration_is_idempotent_and_config_defaults_ship(database):
    db.initialize(database)
    with database.connect() as connection:
        versions = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        jobs_schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
        ).fetchone()[0]

    settings = load(CONFIG_TOML)
    assert [row[0] for row in versions] == [
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
        15,
    ]
    assert journal_mode == "wal"
    assert foreign_keys == 1
    assert {
        "idx_jobs_queued_claim",
        "idx_jobs_queued_agent_task",
        "idx_events_task_type_latest",
        "idx_events_type_created",
        "idx_events_schedule_fire",
    } <= indexes
    assert "'failed'" not in jobs_schema
    # §4's "defaults the code MUST ship with" binds the CODE defaults; the
    # deployed config.toml is deployment state and may legitimately differ
    # (e.g. the 2026-07-12 embedder migration set dimension = 1024 there).
    from harness.config import EmbeddingSettings, Settings

    assert EmbeddingSettings().dimension == 768
    assert Settings().context.total_budget == 24000
    assert settings.context.total_budget == 24000  # deployed value, still default
    assert settings.embeddings.dimension > 0  # deployed config parses and validates
    assert estimate_tokens("") == 1
    assert estimate_tokens("12345678") == 2


def test_missing_config_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load(tmp_path / "missing.toml")


def test_migration_statements_reject_pragmas():
    sql = "PRAGMA journal_mode=WAL;\nCREATE TABLE example (x);\n"
    with pytest.raises(ValueError, match="must not contain pragmas"):
        list(db._statements(sql))
