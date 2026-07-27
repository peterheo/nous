"""Regression: an unresolvable evidence path must name the paths that resolve.

task_e3d5d58e ("what's the weather for Friday?", 2026-07-27). The planner wrote
``latest.output.mcp_result.text`` for an ``mcp.exa.get_contents`` step. The fetch
succeeded and the content was sitting in the receipt at
``output.mcp_result.results.0.text``, but the criterion addressed a path that
cannot resolve, so the step refused twice and the plan was revised away.

The refusal detail was the bare string ``observational evidence``, which says
neither that the path failed to resolve nor which paths would. That is the same
defect class as the unobserved-step remedy (62e2553): a recovery message that
names what was rejected without naming the legal alternative burns the budget.

`evaluate_observational` therefore distinguishes "the path does not resolve"
from "the path resolved to null/false" — only the first is repaired by writing a
different path — and `evaluate_criteria` renders the first with the receipt's
own resolvable paths.
"""

from __future__ import annotations

import pytest

from harness.agent import validators
from harness.agent.execution import evaluate_criteria
from harness.config import AgentSettings
from harness.store import db, tasks

# Verbatim envelope from the failed task's get_contents receipt.
MCP_RECEIPT = {
    "error": None,
    "ok": True,
    "output": {
        "mcp_result": {
            "results": [{"text": "Tue, May 5 Hi: 87 Lo: 64", "url": "https://x.test"}],
            "truncated": False,
        }
    },
    "tool_id": "mcp.exa.get_contents",
}


def _criterion(evidence: str, text: str = "Page content is fetched") -> dict[str, object]:
    return {"text": text, "verification": "observational", "evidence": evidence}


def _step(evidence: str) -> dict[str, object]:
    return {
        "description": "Fetch the forecast page",
        "tools": ["mcp.exa.get_contents"],
        "completion_criteria": [_criterion(evidence)],
    }


def test_resolvable_paths_offer_the_index_form_the_planner_missed():
    paths = validators.resolvable_paths(MCP_RECEIPT)

    assert "latest.output.mcp_result.results.0.text" in paths
    assert "latest.output.mcp_result.results" in paths
    assert "latest.ok" in paths
    # The path that was actually written is, correctly, not offered.
    assert "latest.output.mcp_result.text" not in paths


def test_resolvable_paths_skip_values_that_could_never_satisfy_a_criterion():
    """A criterion fails on null/false, so offering those paths would mislead."""
    paths = validators.resolvable_paths(
        {"ok": False, "error": None, "output": {"body": {"count": 0, "ready": True}}}
    )

    assert "latest.output.body.ready" in paths
    assert "latest.ok" not in paths
    assert "latest.error" not in paths


def test_resolvable_paths_are_bounded_for_a_hostile_receipt():
    receipt = {"ok": True, "output": {str(index): "value" for index in range(500)}}
    paths = validators.resolvable_paths(receipt)

    assert len(paths) <= validators.MAX_RESOLVABLE_PATHS


@pytest.fixture
def observed(tmp_path):
    """A task whose active step carries the MCP receipt the live task had."""
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="what's the weather for Friday?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_evidence",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_evidence")
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [_step("latest.output.mcp_result.text")],
        trace_id="trace_evidence",
    )
    step = tasks.get_steps(database, plan.plan_id)[0]
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="mcp.exa.get_contents",
        arguments={"url": "https://x.test"},
        idempotency_key="key_fetch",
        trace_id="trace_evidence",
    )
    tasks.complete_action(
        database,
        action.action_id,
        receipt=MCP_RECEIPT,
        ok=True,
        trace_id="trace_evidence",
    )
    return database, task, step


def test_the_refusal_names_the_bad_path_and_a_resolvable_one(observed, tmp_path):
    database, task, step = observed

    failures, _ = evaluate_criteria(database, task.task_id, step, tmp_path)

    assert len(failures) == 1
    detail = failures[0]["detail"]
    assert "latest.output.mcp_result.text" in detail
    assert "latest.output.mcp_result.results.0.text" in detail
    assert "does not resolve" in detail


def test_rewriting_only_the_criterion_keeps_the_observation(observed, tmp_path):
    """The repair the refusal describes must actually resolve the step.

    Lineage keyed on the whole step text made this impossible: rewriting the
    criterion is the only way to fix a dead evidence path, and doing so orphaned
    the receipt that proved the step was done. The replacement step was then
    unobserved for a new reason, and the model revised until `max_plan_revisions`
    ran out having made one tool call (task_fab3ee26, 2026-07-27).
    """
    database, task, _ = observed
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [_step("latest.output.mcp_result.results.0.text")],
        trace_id="trace_evidence",
        revision=True,
    )
    step = tasks.get_steps(database, plan.plan_id)[0]

    failures, _ = evaluate_criteria(database, task.task_id, step, tmp_path)

    assert failures == []


def test_the_refusal_does_not_read_as_a_standing_order(observed, tmp_path):
    """It persists in `recent_observations`, so an imperative re-fires forever."""
    database, task, step = observed

    failures, _ = evaluate_criteria(database, task.task_id, step, tmp_path)

    detail = failures[0]["detail"]
    assert "Return revise_plan" not in detail


def test_a_path_that_resolves_to_false_is_reported_as_a_different_failure(observed, tmp_path):
    """Repairing the path is the wrong advice when the path already resolves."""
    database, task, _ = observed
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [_step("latest.output.mcp_result.truncated")],
        trace_id="trace_evidence",
        revision=True,
    )
    step = tasks.get_steps(database, plan.plan_id)[0]

    failures, _ = evaluate_criteria(database, task.task_id, step, tmp_path)

    assert len(failures) == 1
    assert "does not resolve" not in failures[0]["detail"]
