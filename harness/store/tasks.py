"""Durable task lifecycle: creation, transitions, budgets, and session queries.

Plan persistence lives in plans.py; action dispatch and settlement in actions.py.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from harness.ids import new_id, utc_now
from harness.serialization import canonical_json
from harness.store import events, jobs
from harness.store.db import Database, transaction

Json = dict[str, Any]
InjectionHook = Callable[[sqlite3.Connection], None]


class StandingGrantPath(Protocol):
    """The Phase 9 standing path, as `dispatch_action` needs to see it.

    Stated structurally rather than imported so the task store keeps no
    dependency on grant machinery: a dispatch works identically with the hooks
    absent, which is what `[grants].enabled = false` passes.
    """

    def resolve(
        self,
        connection: sqlite3.Connection,
        *,
        tool_id: str,
        arguments: Any,
        task_id: str | None = ...,
        session_id: str | None = ...,
        trace_id: str,
    ) -> str | None: ...

    def record(
        self,
        connection: sqlite3.Connection,
        *,
        grant_id: str,
        action_id: str,
        tool_id: str,
        task_id: str | None = ...,
        session_id: str | None = ...,
        trace_id: str,
    ) -> None: ...


# Runs after the transition event exists, so a hook can cite its id while
# staying inside the transition's own transaction.
TransitionEventHook = Callable[[sqlite3.Connection, events.Event], None]

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})
WAITING_STATUSES = frozenset({"waiting_for_user", "waiting_for_external_condition", "paused"})
# Phase 4 §0.3 widens this table in three places against the Phase 3 §6.1
# listing: `queued`/`planning` gain `expired`, because §6.1's own prose expires
# *any* non-terminal task at a boundary and startup reconciliation reaches a
# task that never left the queue; and `waiting_for_tool` gains
# `waiting_for_user`, because that is where a pending fire-and-forget action
# leaves a task when §6.6 ambiguity routing hands the send to the operator.
# `running` gains `waiting_for_external_condition` for the same §6.6 park: a
# confirmed action leaves the task running with the action still pending, and
# that is the path every verifiable external tool takes, since only
# `confirmation_policy == "always"` tools are verified at all.
# Those three exits were previously performed by hand-rolled SQL that never
# consulted this table, which is why it could disagree with the running system
# for as long as it did.
LEGAL_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"planning", "cancelled", "expired"}),
    "planning": frozenset({"running", "failed", "cancelled", "waiting_for_user", "expired"}),
    "running": frozenset(
        {
            "waiting_for_tool",
            "waiting_for_user",
            "waiting_for_external_condition",
            "paused",
            "completed",
            "failed",
            "cancelled",
            "expired",
        }
    ),
    "waiting_for_tool": frozenset(
        {
            "running",
            "waiting_for_external_condition",
            "waiting_for_user",
            "failed",
            "cancelled",
            "expired",
        }
    ),
    "waiting_for_user": frozenset({"running", "cancelled", "expired"}),
    "paused": frozenset({"running", "cancelled", "expired"}),
    "waiting_for_external_condition": frozenset(
        {"running", "waiting_for_user", "failed", "cancelled", "expired"}
    ),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "expired": frozenset(),
}


class TaskNotFound(LookupError):  # noqa: N818
    pass


class IllegalTransition(ValueError):  # noqa: N818
    pass


class VersionConflict(RuntimeError):  # noqa: N818
    pass


@dataclass(frozen=True, slots=True)
class Task:
    task_id: str
    goal: str
    status: str
    session_id: str | None
    plan_id: str | None
    pending_action_id: str | None
    budgets: Json
    spent: Json
    result: str | None
    deadline_at: str
    created_at: str
    updated_at: str
    version: int
    origin: str
    # The operator-registered project this task's file tools resolve against
    # (Phase 13 §6.2). Set once at creation by an operator act and never by
    # the model; NULL means `[workspace].root`, which is every task that
    # predates Phase 13.
    project_id: str | None = None


def content_hash(value: str | bytes) -> str:
    data = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(data).hexdigest()


def _task(row: sqlite3.Row) -> Task:
    return Task(
        task_id=row["task_id"],
        goal=row["goal"],
        status=row["status"],
        session_id=row["session_id"],
        plan_id=row["plan_id"],
        pending_action_id=row["pending_action_id"],
        budgets=json.loads(row["budgets"]),
        spent=json.loads(row["spent"]),
        result=row["result"],
        deadline_at=row["deadline_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        version=row["version"],
        origin=row["origin"],
        project_id=row["project_id"],
    )


def _deadline(seconds: int) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def create(
    database: Database,
    *,
    goal: str,
    budgets: Json,
    session_id: str | None = None,
    project_id: str | None = None,
    trace_id: str,
    enqueue: bool = True,
) -> Task:
    if not goal.strip():
        raise ValueError("task goal must not be empty")
    task_id = new_id("task")
    now = utc_now()
    deadline_at = _deadline(int(budgets["task_deadline_s"]))
    spent = {
        "steps": 0,
        "tool_calls": 0,
        "failures": 0,
        "consecutive_failures": 0,
        "revisions": 0,
    }
    with transaction(database) as connection:
        if session_id is not None:
            exists = connection.execute(
                "SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if exists is None:
                raise ValueError("unknown session")
            # Task sessions commit no turns, so this is their only activity
            # signal and the one that orders `sessions.most_recent`. Deliberately
            # not a version bump: `version` is the turn-commit optimistic lock
            # (§5.1) and moving it here would fail an unrelated in-flight chat.
            connection.execute(
                "UPDATE sessions SET last_active_at = ? WHERE session_id = ?",
                (now, session_id),
            )
        if project_id is not None:
            # An enabled project only. A task may not be bound to a row the
            # operator has disabled, and the binding is checked here so no
            # caller can create one that the gateway would then honour.
            project = connection.execute(
                "SELECT 1 FROM code_projects WHERE project_id = ? AND enabled = 1",
                (project_id,),
            ).fetchone()
            if project is None:
                raise ValueError("unknown or disabled project")
        connection.execute(
            "INSERT INTO tasks(task_id, goal, status, session_id, project_id, budgets, spent, "
            "deadline_at, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                goal.strip(),
                session_id,
                project_id,
                canonical_json(budgets),
                canonical_json(spent),
                deadline_at,
                now,
                now,
            ),
        )
        event = events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="task_created",
            payload={"deadline_at": deadline_at},
        )
        if enqueue:
            jobs.enqueue_in_transaction(
                connection,
                kind="agent_step",
                payload={"task_id": task_id, "trace_id": trace_id},
                priority=1,
            )
            jobs.enqueue_in_transaction(
                connection,
                kind="extract",
                payload={
                    "source_kind": "task_goal",
                    "source_event_id": event.event_id,
                    "session_id": session_id,
                    "task_id": task_id,
                    "trace_id": trace_id,
                },
            )
    return get(database, task_id)


def get(database: Database, task_id: str) -> Task:
    with closing(database.connect()) as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        raise TaskNotFound(task_id)
    return _task(row)


def list_all(database: Database, *, status: str | None = None) -> list[Task]:
    if status is not None and status not in LEGAL_TRANSITIONS:
        raise ValueError("unknown task status")
    with closing(database.connect()) as connection:
        if status is None:
            rows = connection.execute("SELECT * FROM tasks ORDER BY created_at, task_id").fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at, task_id", (status,)
            ).fetchall()
    return [_task(row) for row in rows]


def count_in_flight_for_session(database: Database, session_id: str) -> int:
    """How much durable work one conversation has in the queue *right now*.

    Counts every non-terminal task in the session, not only chat-originated
    ones: the bound that matters is what this conversation is currently making
    the worker carry, and a caller who can also reach `POST /task` gains
    nothing by being counted twice.

    Settled work is excluded deliberately. Counting it made the origination
    cap one-way — a conversation that lives long enough spent its allowance
    once and never recovered it, which starves exactly the long-lived shape a
    hands-free mobile session holds open, and made the refusal's "wait for
    that work to finish" false. The bound is on concurrency, not on history.
    """
    placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM tasks "  # noqa: S608
            f"WHERE session_id = ? AND status NOT IN ({placeholders})",
            (session_id, *sorted(TERMINAL_STATUSES)),
        ).fetchone()
    return int(row["total"])


def session_tasks(database: Database, session_id: str, *, limit: int = 3) -> list[Task]:
    """Recent tasks started from one conversation, newest first.

    Chat's window onto work it started. Unlike `prior_session_context`, which
    is anchored to a running task and terminal-only, this includes unfinished
    ones: "still working on it" is the honest answer to a follow-up, and
    without it the turn cannot distinguish running from failed.
    """
    if limit <= 0:
        return []
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM tasks WHERE session_id = ? "
            "ORDER BY created_at DESC, task_id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [_task(row) for row in rows]


def prior_session_context(database: Database, task_id: str, *, limit: int = 3) -> list[Json]:
    """Return bounded terminal task and successful-action context from the same session."""
    if limit <= 0:
        return []
    task = get(database, task_id)
    if task.session_id is None:
        return []
    placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT task_id, goal, status, result, created_at FROM tasks "
            "WHERE session_id = ? AND task_id != ? AND created_at < ? "
            f"AND status IN ({placeholders}) ORDER BY created_at DESC, task_id DESC LIMIT ?",  # noqa: S608
            (
                task.session_id,
                task.task_id,
                task.created_at,
                *sorted(TERMINAL_STATUSES),
                limit,
            ),
        ).fetchall()
        values: list[Json] = []
        for row in reversed(rows):
            value = dict(row)
            action_rows = connection.execute(
                "SELECT action_id, tool_id, arguments, receipt, updated_at FROM actions "
                "WHERE task_id = ? AND status = 'completed' AND receipt IS NOT NULL "
                "ORDER BY updated_at DESC, rowid DESC LIMIT 3",
                (row["task_id"],),
            ).fetchall()
            action_context: list[Json] = []
            for action_row in reversed(action_rows):
                receipt = json.loads(action_row["receipt"])
                item: Json = {
                    "action_id": action_row["action_id"],
                    "tool_id": action_row["tool_id"],
                    "arguments": json.loads(action_row["arguments"]),
                    "receipt": receipt,
                    "updated_at": action_row["updated_at"],
                }
                # MCP/search receipts can be large. Stable identifiers and exact call arguments
                # are the important follow-up references, so retain those and discard bulky
                # output before this context can consume an agent prompt.
                if len(canonical_json(item)) > 6_000:
                    item["receipt"] = {
                        "error": receipt.get("error"),
                        "ok": receipt.get("ok"),
                        "output_omitted": True,
                        "tool_id": receipt.get("tool_id"),
                    }
                action_context.append(item)
            if action_context:
                value["actions"] = action_context
            values.append(value)
    return values


def _require_legal(current: str, to_status: str) -> None:
    """Refuse a status change LEGAL_TRANSITIONS does not list.

    There is no bypass. Three exits used to need one, because they were
    hand-rolled SQL performing transitions the table did not list -- §6.1
    expiry from `queued`/`planning`, and §6.6 ambiguity routing out of
    `waiting_for_tool`. Phase 4 §0.3 put those three in the table, so the table
    is now the whole answer to "is this legal" rather than one of two.
    """
    if to_status not in LEGAL_TRANSITIONS.get(current, frozenset()):
        raise IllegalTransition(f"illegal task transition: {current} -> {to_status}")


def _apply_transition(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    to_status: str,
    *,
    trace_id: str,
    result: str | None = None,
    after_update: InjectionHook | None = None,
) -> None:
    """Move one task to `to_status`: legality, row update, and the audit event.

    The mechanics of a status change live here so every exit performs them
    identically — the version bump and `updated_at` are not optional, and a
    `task_transition` event is what every surface reads to reconstruct a task's
    history. Every caller reaching here is performing a real change of status;
    the one exit that can be handed the status a task already holds — the
    reconciliation re-park — bumps the row itself rather than coming through
    here, because `waiting → waiting` is not a transition and should not appear
    in the audit trail as one.
    """
    current = row["status"]
    _require_legal(current, to_status)
    task_id = row["task_id"]
    assignments = ["status = ?", "updated_at = ?", "version = version + 1"]
    values: list[Any] = [to_status, utc_now()]
    if result is not None:
        assignments.append("result = ?")
        values.append(result)
    values.append(task_id)
    connection.execute(
        f"UPDATE tasks SET {', '.join(assignments)} WHERE task_id = ?",  # noqa: S608
        values,
    )
    if after_update is not None:
        after_update(connection)
    events.append(
        connection,
        trace_id=trace_id,
        session_id=row["session_id"],
        task_id=task_id,
        event_type="task_transition",
        payload={"from": current, "to": to_status},
    )


def _transition_once(
    database: Database,
    *,
    task_id: str,
    expected_version: int,
    to_status: str,
    trace_id: str,
    spent: Json | None,
    result: str | None,
    after_update: InjectionHook | None,
    after_event: TransitionEventHook | None = None,
) -> Task:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(task_id)
        current = row["status"]
        _require_legal(current, to_status)
        values: list[Any] = [to_status, now]
        assignments = ["status = ?", "updated_at = ?", "version = version + 1"]
        if spent is not None:
            assignments.append("spent = ?")
            values.append(canonical_json(spent))
        if result is not None:
            assignments.append("result = ?")
            values.append(result)
        values.extend([task_id, expected_version])
        updated = connection.execute(
            f"UPDATE tasks SET {', '.join(assignments)} "  # noqa: S608 - fixed assignments
            "WHERE task_id = ? AND version = ?",
            values,
        )
        if updated.rowcount != 1:
            raise VersionConflict(task_id)
        if after_update is not None:
            after_update(connection)
        transition_event = events.append(
            connection,
            trace_id=trace_id,
            session_id=row["session_id"],
            task_id=task_id,
            event_type="task_transition",
            payload={"from": current, "to": to_status},
        )
        if after_event is not None:
            after_event(connection, transition_event)
        updated_row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
    return _task(updated_row)


def transition(
    database: Database,
    task_id: str,
    to_status: str,
    *,
    trace_id: str,
    expected_version: int | None = None,
    spent: Json | None = None,
    result: str | None = None,
    after_update: InjectionHook | None = None,
    after_event: TransitionEventHook | None = None,
) -> Task:
    version = get(database, task_id).version if expected_version is None else expected_version
    for attempt in range(2):
        try:
            return _transition_once(
                database,
                task_id=task_id,
                expected_version=version,
                to_status=to_status,
                trace_id=trace_id,
                spent=spent,
                result=result,
                after_update=after_update,
                after_event=after_event,
            )
        except VersionConflict:
            if attempt:
                raise
            version = get(database, task_id).version
    raise AssertionError("unreachable")


def _abandons_in_flight_tool(status: str) -> bool:
    """Whether a task in this status discards the result of a tool still running.

    Cancellation and expiry are the two exits that can race a tool already in
    the network — the same pair `_settle_pending_action_on_exit` leaves the
    pointer standing for. When such a tool finally returns, the task is
    terminal, the result is unwanted, and the receipt MUST NOT be stored.
    """
    return status in {"cancelled", "expired"}


def _settle_pending_action_on_exit(
    connection: sqlite3.Connection,
    task_id: str,
    *,
    pending_action_id: str | None,
    status: str,
) -> None:
    """Settle the in-flight action as a task leaves for a terminal state.

    A tool already in the network is not killed: the pointer survives so its
    completion boundary can discard the result, and nothing new can dispatch
    because the task is already terminal. An action waiting only for user
    confirmation never started, so it is cancelled here — leaving it `pending`
    under a terminal task strands it, because no completion boundary is coming
    and a terminal task dispatches nothing.

    Both `cancel` and `force_expire` route through this. They encoded the same
    distinction separately once and only `cancel` ever learned it, which
    `tests/store/test_task_properties.py` found as an `expired` task still
    holding a pointer. One site owns it now.
    """
    if pending_action_id is None or status == "waiting_for_tool":
        return
    connection.execute(
        "UPDATE actions SET status = 'cancelled', updated_at = ? "
        "WHERE action_id = ? AND status = 'pending'",
        (utc_now(), pending_action_id),
    )
    connection.execute("UPDATE tasks SET pending_action_id = NULL WHERE task_id = ?", (task_id,))


def force_expire(database: Database, task_id: str, *, trace_id: str, result: str) -> Task:
    """Expire any non-terminal task at a boundary, as required by §6.1."""
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(task_id)
        if row["status"] in TERMINAL_STATUSES:
            return _task(row)
        _apply_transition(
            connection,
            row,
            "expired",
            trace_id=trace_id,
            result=result,
            after_update=lambda connection: _settle_pending_action_on_exit(
                connection,
                task_id,
                pending_action_id=row["pending_action_id"],
                status=row["status"],
            ),
        )
        updated = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _task(updated)


def update_runtime(
    database: Database,
    task_id: str,
    *,
    trace_id: str,
    spent: Json | None = None,
    result: str | None = None,
    event_type: str | None = None,
    payload: Json | None = None,
) -> Task:
    """Atomically update non-transition runtime state and optionally emit an event."""
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(task_id)
        assignments = ["updated_at = ?", "version = version + 1"]
        values: list[Any] = [utc_now()]
        if spent is not None:
            assignments.append("spent = ?")
            values.append(canonical_json(spent))
        if result is not None:
            assignments.append("result = ?")
            values.append(result)
        values.append(task_id)
        connection.execute(
            f"UPDATE tasks SET {', '.join(assignments)} WHERE task_id = ?",
            values,  # noqa: S608
        )
        if event_type:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=row["session_id"],
                task_id=task_id,
                event_type=event_type,
                payload=payload,
            )
        updated = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _task(updated)


def record_strike(
    database: Database,
    task_id: str,
    *,
    trace_id: str,
    event_type: str,
    payload: Json,
) -> Task:
    """Atomically increment both failure counters and record their cause."""
    with transaction(database) as connection:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(task_id)
        spent = json.loads(row["spent"])
        spent["failures"] = int(spent.get("failures", 0)) + 1
        spent["consecutive_failures"] = int(spent.get("consecutive_failures", 0)) + 1
        connection.execute(
            "UPDATE tasks SET spent = ?, updated_at = ?, version = version + 1 WHERE task_id = ?",
            (canonical_json(spent), utc_now(), task_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=row["session_id"],
            task_id=task_id,
            event_type=event_type,
            payload=payload,
        )
        updated = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _task(updated)


def record_event(
    database: Database,
    task_id: str,
    *,
    trace_id: str,
    event_type: str,
    payload: Json | None = None,
) -> None:
    task = get(database, task_id)
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=task.session_id,
            task_id=task_id,
            event_type=event_type,
            payload=payload,
        )


def is_past_deadline(task: Task) -> bool:
    return datetime.fromisoformat(task.deadline_at.replace("Z", "+00:00")) <= datetime.now(UTC)


def partial_result(database: Database, task_id: str, reason: str) -> str:
    """The report for a task that stopped before finishing.

    `performed_effects` is the part that must never be dropped: every action
    the operator confirmed and which then completed. A task that stops still
    owes an account of what it already did — `task_5c3dc0b5` (2026-07-29)
    created a real calendar event, exhausted `max_steps` trying to prove it,
    and reported only "budget exhausted", repeating the false-report failure
    recorded for `task_9271cd17` the day before.

    Confirmed-and-completed is the honest available signal, and deliberately
    not narrowed to mutations: `side_effect_level` is `external` for every MCP
    tool, reads included, so no read/write distinction exists to filter on. An
    approved call that went through is reported whether or not it changed
    anything.
    """
    task = get(database, task_id)
    steps = get_steps(database, task.plan_id)
    completed = [step.description for step in steps if step.status == "completed"]
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT action_id, tool_id FROM actions WHERE task_id = ? AND status = 'completed' "
            "AND requires_confirmation = 1 AND confirmed_at IS NOT NULL ORDER BY created_at",
            (task_id,),
        ).fetchall()
    return canonical_json(
        {
            "reason": reason,
            "completed_steps": completed,
            "performed_effects": [
                {"action_id": row["action_id"], "tool_id": row["tool_id"]} for row in rows
            ],
            "spent": task.spent,
        }
    )


def task_detail(database: Database, task_id: str) -> Json:
    task = get(database, task_id)
    plan = get_plan(database, task.plan_id)
    retrieval_events = [
        value
        for value in (
            events.latest_for_task(database, task_id, "memory_retrieval_completed"),
            events.latest_for_task(database, task_id, "degraded_retrieval"),
        )
        if value is not None and value.payload.get("scope", "agent") == "agent"
    ]
    latest_retrieval = max(retrieval_events, key=lambda value: value.event_seq, default=None)
    memory_retrieval = None
    if latest_retrieval is not None:
        if latest_retrieval.type == "memory_retrieval_completed":
            payload = dict(latest_retrieval.payload)
            degraded_reason = payload.pop("degraded_reason", None)
            memory_retrieval = {
                "status": "degraded" if degraded_reason else "completed",
                **payload,
                **({"reason": degraded_reason} if degraded_reason else {}),
            }
        else:
            memory_retrieval = {
                "status": "degraded",
                "reason": latest_retrieval.payload.get("reason", "error"),
            }
    return {
        "task": task,
        "plan": plan,
        "steps": get_steps(database, task.plan_id),
        "actions": list_actions(database, task_id),
        "external_calls": list_external_calls(database, task_id),
        "memory_retrieval": memory_retrieval,
    }


# Re-export plan and action persistence so callers using
# `from harness.store import tasks` keep working unchanged.
from harness.store.actions import (  # noqa: E402, F401
    Action,
    ActionNotFound,
    ExternalCall,
    action_attempt,
    arguments_hash,
    cancel,
    complete_action,
    complete_action_batch,
    confirm_action,
    deny_decision,
    dispatch_action,
    dispatch_action_batch,
    get_action,
    get_external_call,
    identical_observation_run,
    list_action_batch,
    list_actions,
    list_external_calls,
    park_for_guidance,
    park_for_reconciliation,
    recent_observations,
    recent_tool_receipts,
    record_send_attempt,
    reply,
    route_external_ambiguity,
    step_tool_dispatches,
    tool_action_count,
)
from harness.store.plans import (  # noqa: E402, F401
    Plan,
    PlanStep,
    active_step,
    commit_plan,
    complete_step,
    completed_step_identities,
    enqueue_step,
    equivalent_step_ids,
    get_plan,
    get_steps,
    plan_shape,
    reject_plan,
    step_identity,
    step_shape,
)
