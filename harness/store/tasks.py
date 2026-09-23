"""Facade over the task family. `task_rows` owns the tasks table, `actions`
owns actions and external calls, `plans` owns plans and steps; callers say
`tasks.<anything>` and get one namespace. Nothing is defined here except
`snapshot`, which composes all three.
"""

from __future__ import annotations

import hashlib  # noqa: F401
import json  # noqa: F401
import sqlite3  # noqa: F401
from collections.abc import Callable  # noqa: F401
from contextlib import closing
from dataclasses import dataclass  # noqa: F401
from datetime import UTC, datetime, timedelta  # noqa: F401
from typing import Any, Protocol  # noqa: F401

from harness.ids import new_id, utc_now  # noqa: F401
from harness.serialization import canonical_json
from harness.store import events, jobs  # noqa: F401
from harness.store.actions import (  # noqa: F401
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
from harness.store.db import Database, transaction  # noqa: F401
from harness.store.plans import (  # noqa: F401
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
from harness.store.task_rows import (  # noqa: F401
    LEGAL_TRANSITIONS,
    TERMINAL_STATUSES,
    WAITING_STATUSES,
    IllegalTransition,
    InjectionHook,
    Json,
    StandingGrantPath,
    Task,
    TaskNotFound,
    TransitionEventHook,
    VersionConflict,
    _abandons_in_flight_tool,
    _apply_transition,
    _deadline,
    _require_legal,
    _settle_pending_action_on_exit,
    _task,
    _transition_once,
    content_hash,
    count_in_flight_for_session,
    create,
    force_expire,
    get,
    is_past_deadline,
    list_all,
    prior_session_context,
    record_event,
    record_strike,
    session_tasks,
    status_counts,
    transition,
    update_runtime,
)


def partial_result(database: Database, task_id: str, reason: str) -> str:
    """The report for a task that stopped before finishing.

    `performed_effects` is the part that must never be dropped: every action
    the operator confirmed and which then completed. A task that stops still
    owes an account of what it already did — `task_5c3dc0b5` (2026-07-29)
    created a real calendar event, exhausted `max_steps` trying to prove it,
    and reported only "budget exhausted", repeating the false-report failure
    recorded for `task_9271cd17` the day before.

    Confirmed-and-completed is the honest available signal for the operator's
    own approvals, and deliberately not narrowed to mutations: `side_effect_level`
    is `external` for every MCP tool, reads included, so no read/write
    distinction exists to filter on. An approved call that went through is
    reported whether or not it changed anything.

    That filter alone predates the 2026-08-27 auto-accept direction
    (`agent/nodes/dispatch.py` `prepare_dispatch`): most external calls now
    dispatch with `requires_confirmation = 0` and are disclosed and recorded
    in `external_calls` instead of confirmed by a human. `task_c8354b1a`
    (2026-09-23) created Vikunja reminder 31 through exactly such a call and
    reported `performed_effects []`, because the confirmed-only query dropped
    it silently. A completed action now counts as a performed effect if it
    was operator-confirmed OR has an `external_calls` row — either is
    evidence something actually happened outside the task.
    """
    task = get(database, task_id)
    steps = get_steps(database, task.plan_id)
    completed = [step.description for step in steps if step.status == "completed"]
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT actions.action_id, actions.tool_id FROM actions "
            "LEFT JOIN external_calls ON external_calls.action_id = actions.action_id "
            "WHERE actions.task_id = ? AND actions.status = 'completed' "
            "AND ((actions.requires_confirmation = 1 AND actions.confirmed_at IS NOT NULL) "
            "OR external_calls.action_id IS NOT NULL) "
            "ORDER BY actions.created_at",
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
