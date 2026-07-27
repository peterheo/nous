"""Regression: a plan revision must not orphan work already done.

task_bf69565a ("what's the weather for tomorrow?", 2026-07-27) died on this. Its
one `web_search` succeeded with 8 results under plan v1's seq1. The model then
revised the plan to add a fetch step, which minted fresh step ids for every step
including the byte-identical seq1. `latest` resolves per step, so the
replacement seq1 had no observation and could never complete; the model, whose
own context still showed the successful search, kept calling `complete_step`.
Two refusals triggered a revision, which minted new step ids again, and the task
died on `max_plan_revisions` having called exactly one tool.

The signature goes back to 2026-07-20 (task_c4cfe838, task_d6bb38d3) — the same
`repeated completion refusal` death.
"""

from __future__ import annotations

import pytest

from harness.agent import validators
from harness.agent.execution import evaluate_criteria
from harness.config import AgentSettings
from harness.store import db, tasks

RECEIPT = {
    "ok": True,
    "error": None,
    "output": {"status_code": 200, "body": {"results": [{"title": "Falls Church weather"}]}},
}
SEARCH_STEP = {
    "description": "Search for the weather forecast for Falls Church, Virginia for tomorrow.",
    "tools": ["web_search"],
    "completion_criteria": [
        {
            "text": "The search returned results.",
            "verification": "observational",
            "evidence": "latest.output.body.results",
        }
    ],
}
FETCH_STEP = {
    "description": "Fetch the forecast page.",
    "tools": ["web_fetch"],
    "completion_criteria": [
        {
            "text": "The fetch returned content.",
            "verification": "observational",
            "evidence": "latest.output.body",
        }
    ],
}


def _task(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="Hi Nous, what's the weather for tomorrow?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_lineage",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_lineage")
    return database, task


def _search_once(database, task_id, step_id):
    action = tasks.dispatch_action(
        database,
        task_id=task_id,
        step_id=step_id,
        tool_id="web_search",
        arguments={"query": "Falls Church weather tomorrow"},
        idempotency_key=f"idem_{step_id}",
        trace_id="trace_lineage",
    )
    tasks.complete_action(
        database, action.action_id, receipt=RECEIPT, ok=True, trace_id="trace_lineage"
    )


def _seq1_of(database, plan):
    return tasks.get_steps(database, plan.plan_id)[0]


def _evidence(database, task_id, step):
    return validators.evaluate_observational(
        database,
        task_id=task_id,
        evidence=step.completion_criteria[0]["evidence"],
        step_id=step.step_id,
    )


def test_an_unchanged_step_keeps_its_observation_across_a_revision(tmp_path):
    """The exact shape of task_bf69565a: search, revise, then complete seq1."""
    database, task = _task(tmp_path)
    first = tasks.commit_plan(
        database, task.task_id, [SEARCH_STEP, FETCH_STEP], trace_id="trace_lineage"
    )
    original = _seq1_of(database, first)
    _search_once(database, task.task_id, original.step_id)
    assert _evidence(database, task.task_id, original).passed is True

    revised = tasks.commit_plan(
        database,
        task.task_id,
        [SEARCH_STEP, FETCH_STEP, FETCH_STEP],
        trace_id="trace_lineage",
        revision=True,
    )
    replacement = _seq1_of(database, revised)
    assert replacement.step_id != original.step_id
    assert _evidence(database, task.task_id, replacement).passed is True


def test_a_revision_that_edits_the_step_starts_it_clean(tmp_path):
    """Inheritance is keyed on the whole step text, so an edit gets fresh state."""
    database, task = _task(tmp_path)
    first = tasks.commit_plan(database, task.task_id, [SEARCH_STEP], trace_id="trace_lineage")
    _search_once(database, task.task_id, _seq1_of(database, first).step_id)

    edited = dict(SEARCH_STEP, description="Search a different source for the forecast.")
    revised = tasks.commit_plan(
        database, task.task_id, [edited], trace_id="trace_lineage", revision=True
    )
    assert _evidence(database, task.task_id, _seq1_of(database, revised)).passed is False


def test_reordering_the_same_tool_set_keeps_step_lineage(tmp_path):
    """Allowed-tool order is serialization, not a change to the work."""
    database, task = _task(tmp_path)
    original_step = dict(SEARCH_STEP, tools=["web_search", "web_fetch"])
    first = tasks.commit_plan(database, task.task_id, [original_step], trace_id="trace_lineage")
    _search_once(database, task.task_id, _seq1_of(database, first).step_id)

    reordered_step = dict(original_step, tools=["web_fetch", "web_search"])
    revised = tasks.commit_plan(
        database,
        task.task_id,
        [reordered_step],
        trace_id="trace_lineage",
        revision=True,
    )
    replacement = _seq1_of(database, revised)

    assert _evidence(database, task.task_id, replacement).passed is True
    assert tasks.step_identity(original_step) == tasks.step_identity(reordered_step)


def test_a_sibling_step_never_borrows_another_steps_observation(tmp_path):
    """Lineage must widen `latest` across plan versions only, never across steps."""
    database, task = _task(tmp_path)
    plan = tasks.commit_plan(
        database, task.task_id, [SEARCH_STEP, FETCH_STEP], trace_id="trace_lineage"
    )
    steps = tasks.get_steps(database, plan.plan_id)
    _search_once(database, task.task_id, steps[0].step_id)
    assert _evidence(database, task.task_id, steps[1]).passed is False


def test_the_refusal_says_to_call_the_tool_rather_than_naming_the_lookup(tmp_path):
    database, task = _task(tmp_path)
    plan = tasks.commit_plan(database, task.task_id, [SEARCH_STEP], trace_id="trace_lineage")
    step = _seq1_of(database, plan)
    failures, _claims = evaluate_criteria(database, task.task_id, step, tmp_path)
    detail = failures[0]["detail"]
    assert "web_search" in detail
    assert "no tool has run for this step" in detail
    # The bare lookup result is what the model could not act on.
    assert detail != "observation not found"


def test_a_step_with_no_tools_is_told_to_revise_instead(tmp_path):
    database, task = _task(tmp_path)
    toolless = dict(SEARCH_STEP, tools=[])
    plan = tasks.commit_plan(database, task.task_id, [toolless], trace_id="trace_lineage")
    failures, _claims = evaluate_criteria(
        database, task.task_id, _seq1_of(database, plan), tmp_path
    )
    assert "revise_plan" in failures[0]["detail"]


def test_a_named_action_id_that_does_not_exist_keeps_the_old_detail(tmp_path):
    """Only the repairable case changes wording; a bad action id is not that."""
    database, task = _task(tmp_path)
    plan = tasks.commit_plan(database, task.task_id, [SEARCH_STEP], trace_id="trace_lineage")
    result = validators.evaluate_observational(
        database,
        task_id=task.task_id,
        evidence="action_missing.output.body",
        step_id=_seq1_of(database, plan).step_id,
    )
    assert result.detail == "observation not found"


def test_has_step_observation_tracks_the_lineage(tmp_path):
    database, task = _task(tmp_path)
    plan = tasks.commit_plan(database, task.task_id, [SEARCH_STEP], trace_id="trace_lineage")
    step = _seq1_of(database, plan)
    assert (
        validators.has_step_observation(database, task_id=task.task_id, step_id=step.step_id)
        is False
    )
    _search_once(database, task.task_id, step.step_id)
    assert (
        validators.has_step_observation(database, task_id=task.task_id, step_id=step.step_id)
        is True
    )


def test_observations_name_the_step_that_produced_them(tmp_path):
    """The model's view is task-wide; criteria resolve per step. Show the seam."""
    database, task = _task(tmp_path)
    plan = tasks.commit_plan(database, task.task_id, [SEARCH_STEP], trace_id="trace_lineage")
    step = _seq1_of(database, plan)
    _search_once(database, task.task_id, step.step_id)
    actions = [
        value
        for value in tasks.recent_observations(database, task.task_id)
        if value["kind"] == "action"
    ]
    assert actions and actions[0]["step_id"] == step.step_id


@pytest.mark.parametrize("observed", [True, False])
def test_equivalent_step_ids_is_stable_for_a_lone_step(tmp_path, observed):
    database, task = _task(tmp_path)
    plan = tasks.commit_plan(database, task.task_id, [SEARCH_STEP], trace_id="trace_lineage")
    step = _seq1_of(database, plan)
    if observed:
        _search_once(database, task.task_id, step.step_id)
    assert tasks.equivalent_step_ids(database, step.step_id) == [step.step_id]


def test_equivalent_step_ids_of_an_unknown_step_is_itself(tmp_path):
    database, _task_row = _task(tmp_path)
    assert tasks.equivalent_step_ids(database, "step_nonexistent") == ["step_nonexistent"]
