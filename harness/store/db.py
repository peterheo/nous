"""SQLite connection configuration and transactional migration runner."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from harness.ids import utc_now

_MIGRATIONS = Path(__file__).with_name("migrations")


@dataclass(frozen=True, slots=True)
class Database:
    path: Path

    def __init__(self, path: str | Path) -> None:
        object.__setattr__(self, "path", Path(path))

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection


@contextmanager
def transaction(database: Database) -> Iterator[sqlite3.Connection]:
    """Open an immediate transaction and atomically commit or roll it back."""
    connection = database.connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def _statements(sql: str) -> Iterator[str]:
    statement = ""
    for line in sql.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            stripped = statement.strip()
            if stripped:
                if stripped.upper().startswith("PRAGMA"):
                    # Pragmas such as journal_mode cannot take effect inside the
                    # migration transaction; connection settings live in connect().
                    raise ValueError(f"migrations must not contain pragmas: {stripped}")
                yield statement
            statement = ""
    if statement.strip():
        raise ValueError("incomplete SQL migration")


def initialize(database: Database) -> None:
    """Apply every numbered migration exactly once, in filename order."""
    for migration in sorted(_MIGRATIONS.glob("*.sql")):
        version_text, separator, _name = migration.stem.partition("_")
        if not separator or not version_text.isdigit():
            raise ValueError(f"invalid migration filename: {migration.name}")
        version = int(version_text)

        with transaction(database) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            applied = connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
            ).fetchone()
            if applied is not None:
                continue
            for statement in _statements(migration.read_text(encoding="utf-8")):
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (version, utc_now()),
            )
