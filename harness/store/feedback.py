"""The operator's fix list: interactions marked wrong, and what to do about it.

One row per thing the operator flagged while using the system, filed from
whichever interface they were in at the time (DECISIONS.md 2026-08-16). Three
properties are worth stating once rather than at each call site.

*A feedback row is not a correction.* Phase 9's `corrections` is trust evidence
the ledger subtracts at read time; this is a note about what to repair. Filing
here is consequence-free by design, because a feedback loop that costs standing
authority is one nobody uses. `correction_id` is set only when the operator
deliberately escalates a row through the grants machinery, and that path lives
in `harness/store/grants.py`, not here.

*The target is validated, not merely constrained.* `(target_kind, target_id)` is
polymorphic, so the parent row is SELECTed and `LookupError` raised — the same
trade `record_correction` makes. An unknown target never becomes a row.

*Nothing here reaches the model.* Feedback is read by the operator CLI and the
generated fix list, never assembled into context, never retrieved, never
ingested. The audit event carries ids and the category; the note itself stays in
this table alone.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]

TARGET_KINDS = ("turn", "action", "task", "session")
# A closed set, kept short enough to pick from at the moment of annoyance. A new
# one is a migration, which is the right cost: an open vocabulary here would
# turn the fix list into prose nobody can sort.
CATEGORIES = (
    "wrong_answer",
    "wrong_tool",
    "bad_wording",
    "missed_context",
    "crash",
    "other",
)
STATUSES = ("open", "triaged", "fixed", "wontfix")
OPEN_STATUS = "open"
TERMINAL_STATUSES = ("fixed", "wontfix")
SOURCES = ("chat", "mobile", "cli", "api")


@dataclass(frozen=True, slots=True)
class Feedback:
    feedback_id: str
    target_kind: str
    target_id: str
    session_id: str | None
    task_id: str | None
    category: str
    note: str
    status: str
    source: str
    correction_id: str | None
    trace_id: str
    created_at: str
    resolved_at: str | None
    resolution: str | None


def _feedback(row: sqlite3.Row) -> Feedback:
    return Feedback(**dict(row))


def _resolve_target(
    connection: sqlite3.Connection, *, target_kind: str, target_id: str
) -> tuple[str | None, str | None]:
    """Confirm the target exists and return the (session_id, task_id) it sits in.

    The context columns are derived here rather than taken from the caller: an
    interface that reported its own session could report the wrong one, and the
    fix list is only useful if a row can be traced back to what produced it.
    """
    if target_kind == "turn":
        row = connection.execute(
            "SELECT session_id FROM turns WHERE turn_id = ?", (target_id,)
        ).fetchone()
        if row is None:
            raise LookupError(target_id)
        return row["session_id"], None
    if target_kind == "action":
        row = connection.execute(
            "SELECT task_id FROM actions WHERE action_id = ?", (target_id,)
        ).fetchone()
        if row is None:
            raise LookupError(target_id)
        task_id = row["task_id"]
        session = connection.execute(
            "SELECT session_id FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        return (session["session_id"] if session is not None else None), task_id
    if target_kind == "task":
        row = connection.execute(
            "SELECT session_id FROM tasks WHERE task_id = ?", (target_id,)
        ).fetchone()
        if row is None:
            raise LookupError(target_id)
        return row["session_id"], target_id
    row = connection.execute(
        "SELECT session_id FROM sessions WHERE session_id = ?", (target_id,)
    ).fetchone()
    if row is None:
        raise LookupError(target_id)
    return target_id, None


def record(
    database: Database,
    *,
    target_kind: str,
    target_id: str,
    category: str,
    note: str,
    source: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> Feedback:
    """File one piece of feedback and its audit event in a single transaction.

    The event payload names the row and what it is about, never the note: the
    note is the operator's own prose and one durable home for it is enough.
    """
    if target_kind not in TARGET_KINDS:
        raise ValueError(f"unknown target kind: {target_kind}")
    if category not in CATEGORIES:
        raise ValueError(f"unknown category: {category}")
    if source not in SOURCES:
        raise ValueError(f"unknown source: {source}")
    if not note.strip():
        raise ValueError("feedback note must not be empty")
    feedback_id = new_id("fb")
    now = utc_now()
    with transaction(database) as connection:
        session_id, task_id = _resolve_target(
            connection, target_kind=target_kind, target_id=target_id
        )
        connection.execute(
            "INSERT INTO feedback (feedback_id, target_kind, target_id, session_id, "
            "task_id, category, note, status, source, correction_id, trace_id, "
            "created_at, resolved_at, resolution) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, NULL)",
            (
                feedback_id,
                target_kind,
                target_id,
                session_id,
                task_id,
                category,
                note,
                OPEN_STATUS,
                source,
                trace_id,
                now,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="feedback_recorded",
            session_id=session_id,
            task_id=task_id,
            payload={
                "feedback_id": feedback_id,
                "target_kind": target_kind,
                "target_id": target_id,
                "category": category,
                "source": source,
            },
        )
    return Feedback(
        feedback_id=feedback_id,
        target_kind=target_kind,
        target_id=target_id,
        session_id=session_id,
        task_id=task_id,
        category=category,
        note=note,
        status=OPEN_STATUS,
        source=source,
        correction_id=None,
        trace_id=trace_id,
        created_at=now,
        resolved_at=None,
        resolution=None,
    )


def get(database: Database, feedback_id: str) -> Feedback:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM feedback WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
    if row is None:
        raise LookupError(feedback_id)
    return _feedback(row)


def list_feedback(
    database: Database,
    *,
    status: str | None = None,
    category: str | None = None,
    limit: int = 200,
) -> list[Feedback]:
    """Newest first, because the fix list is read from the top."""
    if status is not None and status not in STATUSES:
        raise ValueError(f"unknown status: {status}")
    if category is not None and category not in CATEGORIES:
        raise ValueError(f"unknown category: {category}")
    clauses: list[str] = []
    parameters: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        parameters.append(status)
    if category is not None:
        clauses.append("category = ?")
        parameters.append(category)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    parameters.append(limit)
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM feedback{where} ORDER BY created_at DESC, feedback_id DESC LIMIT ?",
            tuple(parameters),
        ).fetchall()
    return [_feedback(row) for row in rows]


def resolve(
    database: Database,
    *,
    feedback_id: str,
    status: str,
    resolution: str | None,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> Feedback:
    """Move a row through its status lifecycle, recording when it settled.

    Any status is reachable from any other: a row marked fixed that turns out
    not to be is reopened, not duplicated. `resolved_at` tracks the settling
    rather than the row, so reopening clears it.
    """
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status}")
    now = utc_now()
    resolved_at = now if status in TERMINAL_STATUSES else None
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM feedback WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
        if row is None:
            raise LookupError(feedback_id)
        connection.execute(
            "UPDATE feedback SET status = ?, resolution = ?, resolved_at = ? WHERE feedback_id = ?",
            (status, resolution, resolved_at, feedback_id),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="feedback_resolved",
            session_id=row["session_id"],
            task_id=row["task_id"],
            payload={
                "feedback_id": feedback_id,
                "from_status": row["status"],
                "status": status,
            },
        )
    return get(database, feedback_id)


def link_correction_in_transaction(
    connection: sqlite3.Connection, *, feedback_id: str, correction_id: str
) -> None:
    """Attach an escalated correction, inside the caller's transaction.

    Composes with `grants.record_correction_in_transaction` so the correction,
    the forfeiture it triggers, and this link commit together or not at all —
    Phase 9 §5.1 requires the first two to be atomic, and a link written
    afterwards could survive a crash that lost them.
    """
    connection.execute(
        "UPDATE feedback SET correction_id = ? WHERE feedback_id = ?",
        (correction_id, feedback_id),
    )
