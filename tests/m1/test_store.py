from __future__ import annotations

import sqlite3

import pytest

from harness.config import estimate_tokens, load
from harness.ids import new_id
from harness.store import db, events, sessions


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


def test_version_conflict_retries_once_then_raises(database, monkeypatch):
    session = sessions.create(database)
    calls = 0

    def always_conflict(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise sessions.VersionConflict(session.session_id)

    monkeypatch.setattr(sessions, "_commit_turn_once", always_conflict)

    with pytest.raises(sessions.VersionConflict):
        sessions.commit_turn(
            database,
            session_id=session.session_id,
            expected_version=session.version,
            user_content="hello",
            assistant_content="hi",
            trace_id=new_id("trace"),
        )

    assert calls == 2


def test_stale_expected_version_is_reloaded_once(database):
    session = sessions.create(database)
    first = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="one",
        assistant_content="first",
        trace_id=new_id("trace"),
    )

    second = sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="two",
        assistant_content="second",
        trace_id=new_id("trace"),
    )

    assert first.session.version == 1
    assert second.session.version == 2
    assert [turn.seq for turn in sessions.list_turns(database, session.session_id)] == [
        1,
        2,
        3,
        4,
    ]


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

    settings = load("config.toml")
    assert [row[0] for row in versions] == [1]
    assert journal_mode == "wal"
    assert foreign_keys == 1
    assert settings.embeddings.dimension == 768
    assert settings.context.total_budget == 24000
    assert estimate_tokens("") == 1
    assert estimate_tokens("12345678") == 2
