"""Read-only project lookups do not self-deadlock inside an open transaction.

`actions._dispatch` calls `enabled_for_task` / `is_bound_to_disabled_project`
while it already holds a `BEGIN IMMEDIATE` transaction. Those reads must not
open a second write transaction of their own, or SQLite refuses the nested
`BEGIN IMMEDIATE` with "database is locked".
"""

from __future__ import annotations

from harness.store import code_projects
from harness.store.db import transaction


def test_reads_inside_open_transaction_do_not_deadlock(database):
    with transaction(database) as connection:
        project = code_projects.enabled_for_task(database, "nonexistent")
        disabled = code_projects.is_bound_to_disabled_project(database, "nonexistent")
        connection.execute("SELECT 1")

    assert project is None
    assert disabled is False
