"""Regression: one step may persist receipts with different envelope shapes.

task_a29ecb59 searched successfully, then fetched detailed content in the same
step. Completion checked every criterion only against the single newest
receipt: after the MCP fetch, the earlier HTTP ``body.results`` path became
unresolvable. Revisions then lost the step lineage and exhausted the budget.

For ``latest`` observational evidence, each path must resolve against the
newest receipt in the step's lineage that actually carries that path. A newer
receipt with another envelope shape must not erase durable evidence.
"""

from __future__ import annotations

import pytest

from harness.agent import validators
from harness.agent.execution import evaluate_criteria
from harness.config import AgentSettings
from harness.store import db, tasks

SEARCH_RECEIPT = {
    "error": None,
    "ok": True,
    "output": {
        "status_code": 200,
        "body": {"results": [{"title": "Forecast result", "url": "https://forecast.test"}]},
    },
    "tool_id": "web_search",
    "truncated": False,
}
FETCH_RECEIPT = {
    "error": None,
    "ok": True,
    "output": {
        "mcp_result": {
            "results": [
                {
                    "text": "Friday: high 86 F, low 66 F.",
                    "url": "https://forecast.test",
                }
            ]
        }
    },
    "tool_id": "mcp.exa.get_contents",
    "truncated": False,
}
STEP = {
    "description": "Search and fetch the Friday forecast.",
    "tools": ["web_search", "mcp.exa.get_contents"],
    "completion_criteria": [
        {
            "text": "Search results are returned.",
            "verification": "observational",
            "evidence": "latest.output.body.results",
        },
        {
            "text": "Forecast content is fetched.",
            "verification": "observational",
            "evidence": "latest.output.mcp_result.results.0.text",
        },
    ],
}


@pytest.fixture
def observed_step(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="What's the weather for Friday?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_multi_receipt",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_multi_receipt")
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [STEP],
        trace_id="trace_multi_receipt",
    )
    step = tasks.get_steps(database, plan.plan_id)[0]
    for tool_id, receipt in (
        ("web_search", SEARCH_RECEIPT),
        ("mcp.exa.get_contents", FETCH_RECEIPT),
    ):
        action = tasks.dispatch_action(
            database,
            task_id=task.task_id,
            step_id=step.step_id,
            tool_id=tool_id,
            arguments={"query" if tool_id == "web_search" else "url": "forecast"},
            idempotency_key=f"key_{tool_id}",
            trace_id="trace_multi_receipt",
        )
        tasks.complete_action(
            database,
            action.action_id,
            receipt=receipt,
            ok=True,
            trace_id="trace_multi_receipt",
        )
    return database, task, step, tmp_path


def test_each_criterion_uses_the_newest_receipt_that_carries_its_path(observed_step):
    database, task, step, workspace = observed_step

    failures, _claims = evaluate_criteria(database, task.task_id, step, workspace)

    assert failures == []


def test_latest_receipt_with_the_same_path_still_wins(observed_step):
    database, task, step, _workspace = observed_step
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="mcp.exa.get_contents",
        arguments={"url": "forecast"},
        idempotency_key="key_failed_fetch",
        trace_id="trace_multi_receipt",
    )
    failed_receipt = dict(FETCH_RECEIPT, ok=False)
    tasks.complete_action(
        database,
        action.action_id,
        receipt=failed_receipt,
        ok=False,
        trace_id="trace_multi_receipt",
    )

    result = validators.evaluate_observational(
        database,
        task_id=task.task_id,
        evidence="latest.ok",
        step_id=step.step_id,
    )

    assert result.passed is False
