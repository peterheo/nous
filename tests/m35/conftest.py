"""Fixtures seeding action and correction history for the M35 ledger tests."""

from __future__ import annotations

import json

import pytest

from harness.store import db
from harness.store.tasks import arguments_hash

TASK_ID = "task_00000001"
SESSION_ID = "sess_00000001"
STEP_ID = "step_00000001"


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
        connection.execute(
            "INSERT INTO tasks (task_id, goal, status, session_id, budgets, spent, "
            "deadline_at, created_at, updated_at, version, origin) "
            "VALUES (?, 'fixture', 'completed', ?, '{}', '{}', '2026-07-02T00:00:00Z', "
            "'2026-07-01T00:00:00Z', '2026-07-01T00:00:00Z', 1, 'api')",
            (TASK_ID, SESSION_ID),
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
    """Insert one action row directly, so ledger fixtures stay hand-computable."""
    counter = {"n": 0}

    def _seed(
        *,
        tool_id: str,
        arguments: dict,
        created_at: str,
        status: str = "completed",
        requires_confirmation: bool = True,
        confirmed: bool = True,
    ) -> str:
        counter["n"] += 1
        action_id = f"action_{counter['n']:08d}"
        payload = json.dumps(arguments, separators=(",", ":"), sort_keys=True)
        with db.transaction(database) as connection:
            connection.execute(
                "INSERT INTO actions (action_id, task_id, step_id, tool_id, arguments, "
                "arguments_hash, idempotency_key, requires_confirmation, confirmed_at, "
                "status, created_at, updated_at) "
                "VALUES (?, ?, 'step_00000001', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    action_id,
                    TASK_ID,
                    tool_id,
                    payload,
                    arguments_hash(arguments),
                    action_id,
                    int(requires_confirmation),
                    created_at if (requires_confirmation and confirmed) else None,
                    status,
                    created_at,
                    created_at,
                ),
            )
        return action_id

    return _seed
