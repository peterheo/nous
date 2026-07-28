"""The migration runner (invariant 9).

Every test here either stages its own migration set or re-initializes a
populated database, which is exactly the condition under which the session
schema template in ``tests/conftest.py`` falls through to the real runner.
The runner is therefore exercised end to end here.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from harness.store import db, sessions
from tests.support.crash import Crash

MIGRATIONS = Path(db.__file__).with_name("migrations")


def applied_versions(database: db.Database) -> list[int]:
    with closing(database.connect()) as connection:
        return [
            row["version"]
            for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]


def table_names(database: db.Database) -> set[str]:
    with closing(database.connect()) as connection:
        return {
            row["name"]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


@pytest.fixture
def staged(monkeypatch, tmp_path):
    """Point the runner at a directory of test-authored migrations."""
    directory = tmp_path / "migrations"
    directory.mkdir()
    monkeypatch.setattr(db, "_MIGRATIONS", directory)
    return directory


def test_the_shipped_set_applies_in_order_exactly_once(tmp_path):
    database = db.Database(tmp_path / "fresh.db")

    db.initialize(database, vector_dimension=8)
    first = applied_versions(database)
    db.initialize(database, vector_dimension=8)

    expected = [int(path.stem.split("_")[0]) for path in sorted(MIGRATIONS.glob("*.sql"))]
    assert first == expected == applied_versions(database)
    assert len(set(expected)) == len(expected), "duplicate migration number"
    assert expected == sorted(expected), "migration numbers must be monotonic"


def test_the_database_enforces_wal_and_foreign_keys(database):
    with closing(database.connect()) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1

    with pytest.raises(sqlite3.IntegrityError), closing(database.connect()) as connection:
        connection.execute(
            "INSERT INTO turns(turn_id, session_id, seq, role, content, token_estimate, "
            "created_at) VALUES ('turn_x', 'sess_does_not_exist', 1, 'user', 'hi', 1, 'now')"
        )


def test_reinitializing_a_populated_database_preserves_its_contents(database):
    session = sessions.create(database)

    db.initialize(database, vector_dimension=8)

    assert sessions.get(database, session.session_id).session_id == session.session_id


def test_a_failing_migration_rolls_back_its_file_but_keeps_earlier_ones(staged, tmp_path):
    """Each file is its own transaction: version 1 stays applied, and
    nothing from the failed file survives."""
    (staged / "0001_first.sql").write_text("CREATE TABLE first(id TEXT);\n", encoding="utf-8")
    (staged / "0002_broken.sql").write_text(
        "CREATE TABLE second(id TEXT);\nCREATE TABLE second(id TEXT);\n", encoding="utf-8"
    )
    database = db.Database(tmp_path / "staged.db")

    with pytest.raises(sqlite3.OperationalError):
        db.initialize(database, vector_dimension=8)

    assert applied_versions(database) == [1]
    assert "first" in table_names(database)
    assert "second" not in table_names(database)


def test_an_applied_migration_is_never_reapplied_even_if_its_content_changes(staged, tmp_path):
    (staged / "0001_first.sql").write_text("CREATE TABLE first(id TEXT);\n", encoding="utf-8")
    database = db.Database(tmp_path / "staged.db")
    db.initialize(database, vector_dimension=8)

    (staged / "0001_first.sql").write_text("CREATE TABLE second(id TEXT);\n", encoding="utf-8")
    db.initialize(database, vector_dimension=8)

    assert "second" not in table_names(database)
    assert applied_versions(database) == [1]


@pytest.mark.parametrize(
    ("filename", "content", "match"),
    [
        ("nonumber.sql", "CREATE TABLE t(id TEXT);\n", "invalid migration filename"),
        ("0001.sql", "CREATE TABLE t(id TEXT);\n", "invalid migration filename"),
        # A pragma cannot take effect inside the migration transaction, so
        # accepting one would silently do nothing.
        ("0001_pragma.sql", "PRAGMA journal_mode=DELETE;\n", "must not contain pragmas"),
        ("0001_cut.sql", "CREATE TABLE t(id TEXT)", "incomplete SQL migration"),
    ],
)
def test_a_malformed_migration_is_refused(staged, tmp_path, filename, content, match):
    (staged / filename).write_text(content, encoding="utf-8")
    database = db.Database(tmp_path / "staged.db")

    with pytest.raises(ValueError, match=match):
        db.initialize(database, vector_dimension=8)


def test_the_vector_index_pins_its_dimension_until_deliberately_rebuilt(tmp_path):
    """Silently accepting a mismatch would compare vectors produced by two
    different embedding models."""
    database = db.Database(tmp_path / "vec.db")
    db.initialize(database, vector_dimension=8)
    assert "memories_vec" in table_names(database)

    with pytest.raises(ValueError, match="does not match configured dimension"):
        db.initialize(database, vector_dimension=16)

    db.rebuild_vector(database, 16)
    db.initialize_vector(database, 16)

    with pytest.raises(ValueError, match="must be positive"):
        db.initialize_vector(database, 0)


def test_the_transaction_helper_commits_on_success_and_rolls_back_on_any_exception(database):
    with db.transaction(database) as connection:
        connection.execute(
            "INSERT INTO sessions(session_id, created_at, last_active_at) "
            "VALUES ('sess_commit', 'now', 'now')"
        )

    with pytest.raises(Crash), db.transaction(database) as connection:
        connection.execute(
            "INSERT INTO sessions(session_id, created_at, last_active_at) "
            "VALUES ('sess_rollback', 'now', 'now')"
        )
        raise Crash("injected")

    with closing(database.connect()) as connection:
        assert connection.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
