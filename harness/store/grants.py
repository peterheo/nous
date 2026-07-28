"""Corrections evidence, and read-only access to the empty grant table.

Corrections are the durable, attributable signal the trust ledger subtracts
(BUILD_SPEC_PHASE9 §1, §6.2). They are append-only: nothing in the harness
edits or deletes a correction, because the ledger's honesty depends on the
record not being revisable.

`standing_grants` has no writer in M35 by design — grant creation, matching,
budgets, and forfeiture are M36, whose entry gate is closed.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]
CORRECTION_KINDS = ("undo", "edit", "flag", "revoke_context")


@dataclass(frozen=True, slots=True)
class Correction:
    correction_id: str
    action_id: str
    kind: str
    created_at: str


@dataclass(frozen=True, slots=True)
class StandingGrant:
    grant_id: str
    tool_id: str
    shape: dict
    shape_sha256: str
    daily_budget: int
    status: str
    evidence_snapshot: dict
    granted_at: str
    suspended_reason: str | None


def _correction(row: sqlite3.Row) -> Correction:
    return Correction(
        correction_id=row["correction_id"],
        action_id=row["action_id"],
        kind=row["kind"],
        created_at=row["created_at"],
    )


def record_correction(
    database: Database,
    *,
    action_id: str,
    kind: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> Correction:
    """Record one correction and its audit event in a single transaction.

    The event payload carries ids and the tool, never argument values: a
    correction is evidence about a dispatch, not a copy of it.
    """
    if kind not in CORRECTION_KINDS:
        raise ValueError(f"unknown correction kind: {kind}")
    correction_id = new_id("corr")
    now = utc_now()
    with transaction(database) as connection:
        action = connection.execute(
            "SELECT task_id, tool_id FROM actions WHERE action_id = ?", (action_id,)
        ).fetchone()
        if action is None:
            raise LookupError(action_id)
        connection.execute(
            "INSERT INTO corrections (correction_id, action_id, kind, created_at) "
            "VALUES (?, ?, ?, ?)",
            (correction_id, action_id, kind, now),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="correction_recorded",
            task_id=action["task_id"],
            payload={
                "action_id": action_id,
                "tool_id": action["tool_id"],
                "kind": kind,
                "correction_id": correction_id,
            },
        )
    return Correction(correction_id=correction_id, action_id=action_id, kind=kind, created_at=now)


def list_corrections(database: Database, *, action_id: str | None = None) -> list[Correction]:
    with closing(database.connect()) as connection:
        if action_id is None:
            rows = connection.execute(
                "SELECT * FROM corrections ORDER BY created_at, correction_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM corrections WHERE action_id = ? ORDER BY created_at, correction_id",
                (action_id,),
            ).fetchall()
    return [_correction(row) for row in rows]


def list_grants(database: Database) -> list[StandingGrant]:
    """Return every standing grant. Empty until M36 ships a writer."""
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM standing_grants ORDER BY granted_at, grant_id"
        ).fetchall()
    return [
        StandingGrant(
            grant_id=row["grant_id"],
            tool_id=row["tool_id"],
            shape=json.loads(row["shape"]),
            shape_sha256=row["shape_sha256"],
            daily_budget=row["daily_budget"],
            status=row["status"],
            evidence_snapshot=json.loads(row["evidence_snapshot"]),
            granted_at=row["granted_at"],
            suspended_reason=row["suspended_reason"],
        )
        for row in rows
    ]
