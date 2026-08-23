"""Plan and step persistence: the plan revision, its steps, and their identity."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json
from harness.store import events, jobs
from harness.store.db import Database, transaction
from harness.store.task_rows import (
    IllegalTransition,
    Json,
    TaskNotFound,
    get,
    record_event,
)


@dataclass(frozen=True, slots=True)
class Plan:
    plan_id: str
    task_id: str
    version: int
    created_at: str


@dataclass(frozen=True, slots=True)
class PlanStep:
    step_id: str
    plan_id: str
    seq: int
    description: str
    tools: list[str]
    status: str
    completion_criteria: list[Json]


def _plan(row: sqlite3.Row) -> Plan:
    return Plan(**dict(row))


def _step(row: sqlite3.Row) -> PlanStep:
    return PlanStep(
        step_id=row["step_id"],
        plan_id=row["plan_id"],
        seq=row["seq"],
        description=row["description"],
        tools=json.loads(row["tools"]),
        status=row["status"],
        completion_criteria=json.loads(row["completion_criteria"]),
    )


def commit_plan(
    database: Database,
    task_id: str,
    steps: list[Json],
    *,
    trace_id: str,
    revision: bool = False,
) -> Plan:
    plan_id = new_id("plan")
    now = utc_now()
    with transaction(database) as connection:
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if task_row is None:
            raise TaskNotFound(task_id)
        if task_row["status"] not in ({"running"} if revision else {"planning"}):
            raise IllegalTransition("task is not ready to commit this plan")
        version = connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM plans WHERE task_id = ?", (task_id,)
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO plans(plan_id, task_id, version, created_at) VALUES (?, ?, ?, ?)",
            (plan_id, task_id, version, now),
        )
        # A revision repairs what is left to do; it does not undo what is done.
        # `commit_plan` marked seq 1 active unconditionally, so every revision
        # sent the task back to its first step even when that step's work was
        # already complete and carried over by lineage — costing two
        # `step_not_active` refusals and two redundant re-fetches in
        # `task_5c3dc0b5` (2026-07-29). Carry-over uses exactly the identity
        # `equivalent_step_ids` documents (description plus the unordered tool
        # set), so editing either still starts a step genuinely clean.
        finished = _completed_step_identities(connection, task_id) if revision else set()
        statuses = [
            "completed" if step_identity(value) in finished else "pending" for value in steps
        ]
        first_open = next(
            (index for index, status in enumerate(statuses) if status == "pending"), None
        )
        if first_open is not None:
            statuses[first_open] = "active"
        for seq, (value, status) in enumerate(zip(steps, statuses, strict=True), 1):
            connection.execute(
                "INSERT INTO plan_steps(step_id, plan_id, seq, description, tools, status, "
                "completion_criteria) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("step"),
                    plan_id,
                    seq,
                    value["description"],
                    canonical_json(value["tools"]),
                    status,
                    canonical_json(value["completion_criteria"]),
                ),
            )
        new_status = task_row["status"] if revision else "running"
        spent = json.loads(task_row["spent"])
        if revision:
            spent["revisions"] = int(spent.get("revisions", 0)) + 1
            # A committed revision is a fresh, bounded start (max_plan_revisions
            # caps it), so the failure streak that provoked it does not carry
            # over; total `failures` still accumulates for audit.
            spent["consecutive_failures"] = 0
        connection.execute(
            "UPDATE tasks SET plan_id = ?, status = ?, spent = ?, version = version + 1, "
            "updated_at = ? WHERE task_id = ?",
            (plan_id, new_status, canonical_json(spent), now, task_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task_row["session_id"],
            task_id=task_id,
            event_type="plan_revised" if revision else "plan_committed",
            payload={
                "plan_id": plan_id,
                "version": version,
            },
        )
        if not revision:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=task_row["session_id"],
                task_id=task_id,
                event_type="task_transition",
                payload={"from": "planning", "to": "running"},
            )
    return Plan(plan_id, task_id, version, now)


def reject_plan(
    database: Database,
    task_id: str,
    *,
    trace_id: str,
    rule_id: str,
    detail: Json | None = None,
) -> None:
    record_event(
        database,
        task_id,
        trace_id=trace_id,
        event_type="plan_rejected",
        payload={"rule_id": rule_id, **(detail or {})},
    )


def get_plan(database: Database, plan_id: str | None) -> Plan | None:
    if plan_id is None:
        return None
    with closing(database.connect()) as connection:
        row = connection.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    return _plan(row) if row else None


def get_steps(database: Database, plan_id: str | None) -> list[PlanStep]:
    if plan_id is None:
        return []
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM plan_steps WHERE plan_id = ? ORDER BY seq", (plan_id,)
        ).fetchall()
    return [_step(row) for row in rows]


def active_step(database: Database, task_id: str) -> PlanStep | None:
    task = get(database, task_id)
    return next(
        (step for step in get_steps(database, task.plan_id) if step.status == "active"), None
    )


def equivalent_step_ids(database: Database, step_id: str) -> list[str]:
    """Step ids across the task describing the same work as ``step_id``.

    A revision mints a fresh `step_id` for every step it writes, including the
    ones it leaves untouched, so work already done for an unchanged step becomes
    invisible to its replacement. `step_id` is a primary key and `actions`
    references it, so the identity cannot be reused and the rows must not be
    repointed — the lineage is resolved at read time instead, leaving every plan
    version exactly as it was committed.

    Identity is the work — description and tools — and deliberately not the
    completion criteria. Criteria say how a step is checked, not what it does,
    and the only repair for an evidence path that cannot resolve is a revision
    that rewrites the criterion. Keying on criteria too made that repair discard
    the very receipt proving the step was done, so the replacement step was
    unobservable for a new reason and the model revised again until the budget
    died (task_fab3ee26, 2026-07-27). Tool order is not part of the identity:
    tools are an allow-set for the step, and a revision that serializes the
    same set in another order must not orphan its receipts (task_523f0522,
    2026-07-27). Editing a step's description or its tool set still starts it
    genuinely clean.
    """
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT s.description, s.tools, p.task_id "
            "FROM plan_steps s JOIN plans p ON p.plan_id = s.plan_id WHERE s.step_id = ?",
            (step_id,),
        ).fetchone()
        if row is None:
            return [step_id]
        rows = connection.execute(
            "SELECT s.step_id, s.tools FROM plan_steps s JOIN plans p ON p.plan_id = s.plan_id "
            "WHERE p.task_id = ? AND s.description = ? ORDER BY p.version",
            (row["task_id"], row["description"]),
        ).fetchall()
    tool_identity = _tool_identity(json.loads(row["tools"]))
    return [
        value["step_id"]
        for value in rows
        if _tool_identity(json.loads(value["tools"])) == tool_identity
    ]


def _tool_identity(tool_ids: list[str]) -> str:
    """Canonical identity for the unordered allow-set attached to a step."""
    return canonical_json(sorted(set(tool_ids)))


def step_identity(step: Json) -> tuple[str, str]:
    """The identity `equivalent_step_ids` matches on, for a step not yet committed.

    Built from the same columns and the same canonical JSON that `commit_plan`
    writes, so a proposed step and a stored one compare equal exactly when the
    stored one would inherit the other's lineage.
    """
    assert isinstance(step, dict)
    return (str(step["description"]), _tool_identity(step["tools"]))


def step_shape(step: Json) -> tuple[str, str, str]:
    """Everything a revision could change about one proposed step.

    `step_identity` deliberately omits the completion criteria so lineage
    survives a criterion-only repair. "Did this revision change anything at
    all" is the opposite question and needs the criteria too, so the two must
    stay separate: widening `step_identity` to match this would orphan the
    receipts a criterion-only repair exists to keep (task_fab3ee26).
    """
    assert isinstance(step, dict)
    description, tool_identity = step_identity(step)
    return (
        description,
        tool_identity,
        canonical_json(sorted(step["completion_criteria"], key=canonical_json)),
    )


def plan_shape(database: Database, plan_id: str | None) -> list[tuple[str, str, str]]:
    """The ordered shape of a committed plan, comparable against proposed steps.

    Built from the same canonical JSON `commit_plan` wrote, so a proposed plan
    compares equal exactly when committing it would change nothing.
    """
    return [
        (step.description, _tool_identity(step.tools), canonical_json(step.completion_criteria))
        for step in get_steps(database, plan_id)
    ]


def _completed_step_identities(
    connection: sqlite3.Connection, task_id: str
) -> set[tuple[str, str]]:
    rows = connection.execute(
        "SELECT s.description, s.tools FROM plan_steps s "
        "JOIN plans p ON p.plan_id = s.plan_id "
        "WHERE p.task_id = ? AND s.status = 'completed'",
        (task_id,),
    ).fetchall()
    return {(row["description"], _tool_identity(json.loads(row["tools"]))) for row in rows}


def completed_step_identities(database: Database, task_id: str) -> set[tuple[str, str]]:
    """Work of every step this task has already completed, in any plan version."""
    with closing(database.connect()) as connection:
        return _completed_step_identities(connection, task_id)


def complete_step(
    database: Database,
    task_id: str,
    step_id: str,
    *,
    trace_id: str,
    claimed_criteria: list[int] | None = None,
) -> PlanStep:
    with transaction(database) as connection:
        task_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        row = connection.execute(
            "SELECT * FROM plan_steps WHERE step_id = ? AND plan_id = ?",
            (step_id, task_row["plan_id"]),
        ).fetchone()
        if row is None or row["status"] != "active":
            raise ValueError("step is not active")
        criteria = json.loads(row["completion_criteria"])
        for index in claimed_criteria or []:
            criteria[index] = {**criteria[index], "claimed": True}
        connection.execute(
            "UPDATE plan_steps SET status = 'completed', completion_criteria = ? WHERE step_id = ?",
            (canonical_json(criteria), step_id),
        )
        next_row = connection.execute(
            "SELECT step_id FROM plan_steps WHERE plan_id = ? AND seq > ? AND status = 'pending' "
            "ORDER BY seq LIMIT 1",
            (task_row["plan_id"], row["seq"]),
        ).fetchone()
        if next_row:
            connection.execute(
                "UPDATE plan_steps SET status = 'active' WHERE step_id = ?", (next_row["step_id"],)
            )
        connection.execute(
            "UPDATE tasks SET version = version + 1, updated_at = ? WHERE task_id = ?",
            (utc_now(), task_id),
        )
        spent = json.loads(task_row["spent"])
        spent["consecutive_failures"] = 0
        connection.execute(
            "UPDATE tasks SET spent = ? WHERE task_id = ?", (canonical_json(spent), task_id)
        )
        updated = connection.execute(
            "SELECT * FROM plan_steps WHERE step_id = ?", (step_id,)
        ).fetchone()
    return _step(updated)


def enqueue_step(
    database: Database,
    task_id: str,
    *,
    trace_id: str,
    run_after: str | None = None,
) -> str | None:
    """Enqueue one P1 step unless one is already queued or running."""
    with transaction(database) as connection:
        existing = connection.execute(
            "SELECT 1 FROM jobs WHERE kind = 'agent_step' AND status = 'queued' "
            "AND json_extract(payload, '$.task_id') = ? LIMIT 1",
            (task_id,),
        ).fetchone()
        if existing is not None:
            return None
        return jobs.enqueue_in_transaction(
            connection,
            kind="agent_step",
            payload={"task_id": task_id, "trace_id": trace_id},
            priority=1,
            run_after=run_after,
        )
