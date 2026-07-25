"""Fixtures seeding a completed task with tool receipts for answer distillation."""

from __future__ import annotations

import json

import pytest

from harness.store import db
from harness.store.tasks import arguments_hash

TASK_ID = "task_00000001"
SESSION_ID = "sess_00000001"
STEP_ID = "step_00000001"
OTHER_TASK_ID = "task_00000002"

GOAL = "Report the harness's own health using only the nous-status tools."
ANSWER = "Disk has 41231454208 bytes free at 62.5 percent used; nothing is degraded."


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    with db.transaction(database) as connection:
        connection.execute(
            "INSERT INTO sessions (session_id, created_at, last_active_at, version) "
            "VALUES (?, '2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z', 1)",
            (SESSION_ID,),
        )
        for task_id, goal in ((TASK_ID, GOAL), (OTHER_TASK_ID, "unrelated task")):
            connection.execute(
                "INSERT INTO tasks (task_id, goal, status, session_id, budgets, spent, "
                "deadline_at, result, created_at, updated_at, version, origin) "
                "VALUES (?, ?, 'completed', ?, '{}', '{}', '2026-07-02T00:00:00Z', ?, "
                "'2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z', 1, 'api')",
                (task_id, goal, SESSION_ID, ANSWER),
            )
        connection.execute(
            "INSERT INTO plans (plan_id, task_id, version, created_at) "
            "VALUES ('plan_00000001', ?, 1, '2026-07-01T00:00:00Z')",
            (TASK_ID,),
        )
        connection.execute(
            "INSERT INTO plan_steps (step_id, plan_id, seq, description, tools, status, "
            "completion_criteria) VALUES (?, 'plan_00000001', 1, 'fixture step', '[]', "
            "'completed', '[]')",
            (STEP_ID,),
        )
    return database


@pytest.fixture
def seed_action(database):
    """Insert one action with a receipt, so field extraction stays hand-checkable."""
    counter = {"n": 0}

    def _seed(
        *,
        tool_id: str = "mcp.nous-status.disk_usage",
        arguments: dict | None = None,
        receipt: dict | None = None,
        status: str = "completed",
        task_id: str = TASK_ID,
        created_at: str = "2026-07-01T12:00:00Z",
    ) -> str:
        counter["n"] += 1
        action_id = f"action_{counter['n']:08d}"
        arguments = {} if arguments is None else arguments
        payload = json.dumps(arguments, separators=(",", ":"), sort_keys=True)
        encoded = (
            None if receipt is None else json.dumps(receipt, separators=(",", ":"), sort_keys=True)
        )
        with db.transaction(database) as connection:
            connection.execute(
                "INSERT INTO actions (action_id, task_id, step_id, tool_id, arguments, "
                "arguments_hash, idempotency_key, requires_confirmation, confirmed_at, "
                "status, receipt, created_at, updated_at) "
                "VALUES (?, ?, 'step_00000001', ?, ?, ?, ?, 0, NULL, ?, ?, ?, ?)",
                (
                    action_id,
                    task_id,
                    tool_id,
                    payload,
                    arguments_hash(arguments),
                    action_id,
                    status,
                    encoded,
                    created_at,
                    created_at,
                ),
            )
        return action_id

    return _seed


@pytest.fixture
def completed_task_event(database):
    """Append the terminal event a distillation job cites as its source."""

    def _append(task_id: str = TASK_ID) -> str:
        from harness.store import events

        with db.transaction(database) as connection:
            event = events.append(
                connection,
                trace_id="trace_fixture",
                session_id=SESSION_ID,
                task_id=task_id,
                event_type="task_transition",
                payload={"from": "executing", "to": "completed"},
            )
        return event.event_id

    return _append


def disk_receipt(free_bytes: int = 41231454208, percent: float = 62.5) -> dict:
    """A nous-status style receipt: MCP-wrapped, numeric and datetime fields."""
    return {
        "ok": True,
        "output": {
            "mcp_result": {
                "free_bytes": free_bytes,
                "used_percent": percent,
                "degraded": False,
                "checked_at": "2026-07-01T12:00:00+00:00",
                "mount": "/data",
            }
        },
    }
