"""Shared setup for the task and action tests.

``test_task_rows.py``, ``test_actions.py``, and ``test_task_lifecycle.py``
split the state machine and the action-dispatch contract into three files;
this module holds what they all need — the budget snapshot, the standing
disclosure fixture, the transition-table routes, and the task/running/step
fixtures and dispatch helpers that stand a task up to the point each test
actually starts from.
"""

from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.store import tasks

BUDGETS = AgentSettings().budget_snapshot()
DISCLOSURE = {
    "tool_id": "web_fetch",
    "provider": "firecrawl",
    "host": "api.example.test",
    "data_categories": ["url"],
    "opt_in_source": "config",
}
ROUTES = {
    "queued": [],
    "planning": ["planning"],
    "running": ["planning", "running"],
    "waiting_for_user": ["planning", "waiting_for_user"],
    "paused": ["planning", "running", "paused"],
}


@pytest.fixture
def task(database, trace_id):
    return tasks.create(database, goal="Inspect notes", budgets=BUDGETS, trace_id=trace_id)


@pytest.fixture
def running(database, task, trace_id):
    """A task with a committed plan, in ``running``, ready to dispatch.

    Actions carry a foreign key to a real plan step, so a plan must exist
    before any action can be recorded.
    """
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch the page", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=trace_id,
    )
    return tasks.get(database, task.task_id)


@pytest.fixture
def step_id(database, running):
    return tasks.active_step(database, running.task_id).step_id


def dispatch(database, task_id, trace_id, step_id, **kwargs):
    kwargs.setdefault("step_id", step_id)
    kwargs.setdefault("tool_id", "web_fetch")
    kwargs.setdefault("arguments", {"url": "https://example.test/a"})
    kwargs.setdefault("idempotency_key", "idem_one")
    return tasks.dispatch_action(database, task_id=task_id, trace_id=trace_id, **kwargs)


def confirmed(database, task_id, trace_id, step_id, **kwargs):
    """Dispatch a confirmation-gated action and grant the confirmation."""
    action = dispatch(
        database,
        task_id,
        trace_id,
        step_id,
        requires_confirmation=True,
        external_disclosure=dict(DISCLOSURE),
        **kwargs,
    )
    tasks.confirm_action(database, task_id, action.action_id, trace_id=trace_id)
    return action
