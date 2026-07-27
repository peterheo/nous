"""Regression: corrected plan feedback must not keep requesting revisions.

task_9f3fba1f ("what's the weather for Friday?", 2026-07-27) repaired an
initial P2 rejection and committed a valid plan. The old ``plan_rejected``
event remained in ``recent_observations``, so execution saw its imperative
repair text on every iteration and committed three byte-identical revisions
before making its first tool call. The eventual successful ``web_search`` had
no revision budget left for a genuine fallback.
"""

from __future__ import annotations

from harness.config import AgentSettings
from harness.store import db, tasks

STEP = {
    "description": "Get the current time",
    "tools": ["get_current_time"],
    "completion_criteria": [
        {
            "text": "A timestamp was returned",
            "verification": "observational",
            "evidence": "latest.output.iso8601",
        }
    ],
}


def _plan_rejections(database, task_id):
    return [
        value
        for value in tasks.recent_observations(database, task_id)
        if value.get("type") == "plan_rejected"
    ]


def test_successful_plan_commit_retires_the_rejection_it_corrected(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="What time is it?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_repaired_plan",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_repaired_plan")
    tasks.reject_plan(
        database,
        task.task_id,
        trace_id="trace_repaired_plan",
        rule_id="P2_EVIDENCE_REQUIRED",
        detail={"requirement": "Correct the evidence path and return a corrected plan."},
    )

    assert _plan_rejections(database, task.task_id)

    tasks.commit_plan(
        database,
        task.task_id,
        [STEP],
        trace_id="trace_repaired_plan",
    )

    assert _plan_rejections(database, task.task_id) == []


def test_new_rejection_after_a_commit_remains_visible_until_revision_succeeds(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="What time is it?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_revised_plan",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_revised_plan")
    tasks.commit_plan(database, task.task_id, [STEP], trace_id="trace_revised_plan")
    tasks.reject_plan(
        database,
        task.task_id,
        trace_id="trace_revised_plan",
        rule_id="P2_EVIDENCE_REQUIRED",
        detail={"requirement": "Correct the revised plan."},
    )

    assert _plan_rejections(database, task.task_id)

    tasks.commit_plan(
        database,
        task.task_id,
        [STEP],
        trace_id="trace_revised_plan",
        revision=True,
    )

    assert _plan_rejections(database, task.task_id) == []
