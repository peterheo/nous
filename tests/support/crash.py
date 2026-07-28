"""Crash injection at real transaction boundaries.

The store exposes an ``after_change`` / ``after_turn_inserts`` /
``after_old_update`` hook on each mutation that must commit atomically with
its audit event. Raising inside that hook is a faithful stand-in for the
process dying mid-transaction: the hook runs after the rows are written and
before ``COMMIT``, so a raise exercises exactly the rollback path a crash
would — and does it three orders of magnitude faster than a real kill.

``Crash`` is a distinct exception type so a test can never mistake a genuine
harness error for its own injected one.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable


class Crash(RuntimeError):  # noqa: N818 - named for what it simulates, not its type
    """The injected failure. Never raised by harness code."""


def crash_now(_connection: sqlite3.Connection) -> None:
    """An ``InjectionHook`` that always dies."""
    raise Crash("injected crash")


def crash_after(count: int) -> Callable[[sqlite3.Connection], None]:
    """An ``InjectionHook`` that dies on the ``count``-th invocation (1-based)."""
    calls = 0

    def hook(_connection: sqlite3.Connection) -> None:
        nonlocal calls
        calls += 1
        if calls == count:
            raise Crash(f"injected crash on call {count}")

    return hook


def concurrent_write(sql: str, parameters: tuple[object, ...] = ()) -> Callable[..., None]:
    """An ``InjectionHook`` that mutates a row inside the open transaction.

    Forces the optimistic-concurrency path: the hook bumps a version the
    caller has already read, so the caller's guarded UPDATE matches no row.
    """

    def hook(connection: sqlite3.Connection) -> None:
        connection.execute(sql, parameters)

    return hook


def table_counts(database, *tables: str) -> dict[str, int]:
    """Row counts for the named tables, for before/after atomicity assertions."""
    with database.connect() as connection:
        return {
            table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in tables
        }
