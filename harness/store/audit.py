"""Read-only whole-store audit helpers."""

from __future__ import annotations

from contextlib import closing

from harness.store.db import Database


def text_fields(database: Database):
    """Yield ``(table, column, value)`` for every persisted TEXT field."""
    with closing(database.connect()) as connection:
        table_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for table_row in table_rows:
            table = str(table_row["name"])
            if not table.replace("_", "").isalnum():
                continue
            columns = [
                str(row["name"])
                for row in connection.execute(f'PRAGMA table_info("{table}")').fetchall()  # noqa: S608
                if str(row["type"]).upper().startswith("TEXT")
            ]
            if not columns:
                continue
            selected = ",".join(f'"{column}"' for column in columns)
            for row in connection.execute(f'SELECT {selected} FROM "{table}"'):  # noqa: S608
                for column, value in zip(columns, row, strict=True):
                    if isinstance(value, str):
                        yield table, column, value


def text_values(database: Database):
    """Yield every persisted TEXT value without interpreting or copying it."""
    for _table, _column, value in text_fields(database):
        yield value
