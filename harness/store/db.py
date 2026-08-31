"""SQLite connection configuration and transactional migration runner."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

import sqlite_vec

from harness.ids import utc_now

_MIGRATIONS = Path(__file__).with_name("migrations")


@dataclass(frozen=True, slots=True)
class Database:
    path: Path
    extension_path: str

    def __init__(self, path: str | Path) -> None:
        resolved = Path(path)
        # Once per Database, not once per connection: every store call opens a
        # fresh connection, so this was a filesystem syscall on every read.
        resolved.parent.mkdir(parents=True, exist_ok=True)
        object.__setattr__(self, "path", resolved)
        # Same reason: sqlite_vec.load() re-resolves the extension path on every
        # call. Resolve it once and hand connect() the literal path.
        object.__setattr__(self, "extension_path", sqlite_vec.loadable_path())

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.enable_load_extension(True)
        connection.load_extension(self.extension_path)
        connection.enable_load_extension(False)
        connection.execute("PRAGMA foreign_keys=ON")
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


def initialize_vector(database: Database, dimension: int) -> None:
    """Create or validate the sqlite-vec memory index."""
    if dimension <= 0:
        raise ValueError("vector dimension must be positive")
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'memories_vec'"
        ).fetchone()
        if row is None:
            connection.execute(
                f"CREATE VIRTUAL TABLE memories_vec USING "  # noqa: S608 - validated integer
                f"vec0(memory_id TEXT PRIMARY KEY, embedding float[{dimension}])"
            )
        else:
            match = re.search(r"embedding\s+float\[(\d+)\]", row["sql"], re.IGNORECASE)
            if match is None or int(match.group(1)) != dimension:
                raise ValueError(
                    f"memories_vec dimension does not match configured dimension {dimension}"
                )

        wm_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'working_memory_vec'"
        ).fetchone()
        if wm_row is None:
            connection.execute(
                f"CREATE VIRTUAL TABLE working_memory_vec USING "  # noqa: S608 - validated integer
                f"vec0(memory_id TEXT PRIMARY KEY, embedding float[{dimension}])"
            )
        else:
            wm_match = re.search(r"embedding\s+float\[(\d+)\]", wm_row["sql"], re.IGNORECASE)
            if wm_match is None or int(wm_match.group(1)) != dimension:
                raise ValueError(
                    f"working_memory_vec dimension does not match configured dimension {dimension}"
                )


def rebuild_vector(database: Database, dimension: int) -> None:
    """Drop and recreate the vector index for a new embedding dimension.

    Vectors are derived state: after an embedding-model change, drop the
    index and re-embed every current memory (see ``harness.cli.reembed``).
    """
    with transaction(database) as connection:
        connection.execute("DROP TABLE IF EXISTS memories_vec")
        connection.execute("DROP TABLE IF EXISTS working_memory_vec")
    initialize_vector(database, dimension)


def initialize(database: Database, *, vector_dimension: int = 768) -> None:
    """Apply every numbered migration exactly once, in filename order."""
    # WAL mode is persistent database configuration, not a per-connection
    # setting. Establish it once before migration transactions begin.
    with closing(sqlite3.connect(database.path, timeout=5, isolation_level=None)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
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
    initialize_vector(database, vector_dimension)
