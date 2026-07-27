"""Regression: a plan revision must not reach done-ness by deleting the work.

task_e3d5d58e ("what's the weather for Friday?", 2026-07-27) completed with an
answer that carried no forecast. Its plan v2 was search → fetch → report. The
fetch step's evidence path could not resolve, so two refusals triggered a
revision, and the revision returned a *single* step: the search step it had
already completed, byte-identical. `equivalent_step_ids` (62e2553) then resolved
that step's lineage onto the earlier receipt, so it completed immediately, every
step was complete, and the task finished — having dropped both the fetch that
would have obtained the forecast and the step that would have reported it.

The revision is the last place this is catchable. Once it commits, nothing
downstream can tell "the plan is finished" from "the plan was emptied".
"""

from __future__ import annotations

import pytest

from harness.agent.plan import PlanRejected, validate_plan
from harness.config import AgentSettings
from harness.store import db, tasks
from harness.tools.builtin import build_registry

# The live plan's tools were web_search/web_fetch, which the builtin registry
# does not carry; the rule under test is about step identity, not about which
# tools a step names, so two registered read-only tools stand in for them.
SEARCH_STEP = {
    "description": "Establish the date Friday refers to.",
    "tools": ["get_current_time"],
    "completion_criteria": [
        {
            "text": "A timestamp was returned",
            "verification": "observational",
            "evidence": "latest.output.iso8601",
        }
    ],
}
FETCH_STEP = {
    "description": "Work out how many days ahead that is.",
    "tools": ["calculate"],
    "completion_criteria": [
        {
            "text": "The offset was computed",
            "verification": "observational",
            "evidence": "latest.output.result",
        }
    ],
}


@pytest.fixture
def revising(tmp_path):
    """A task that has completed its search step and is now revising."""
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="what's the weather for Friday?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_revision",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_revision")
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [SEARCH_STEP, FETCH_STEP],
        trace_id="trace_revision",
    )
    step = tasks.get_steps(database, plan.plan_id)[0]
    tasks.complete_step(database, task.task_id, step.step_id, trace_id="trace_revision")
    return database, tasks.get(database, task.task_id), build_registry(write_file_max_bytes=1024)


def test_completed_identities_track_the_step_text_not_the_step_id(revising):
    database, task, _ = revising

    identities = tasks.completed_step_identities(database, task.task_id)

    assert len(identities) == 1
    assert tasks.step_identity(SEARCH_STEP) in identities
    assert tasks.step_identity(FETCH_STEP) not in identities


def test_a_revision_of_only_completed_steps_is_rejected(revising):
    """The exact shape of the live plan v3."""
    database, task, registry = revising

    with pytest.raises(PlanRejected) as raised:
        validate_plan(
            [SEARCH_STEP],
            task=task,
            registry=registry,
            completed_identities=tasks.completed_step_identities(database, task.task_id),
        )

    assert raised.value.rule_id == "P5_REVISION_PROGRESS"
    # The rejection must name the legal alternative, not just the violation.
    requirement = raised.value.detail["requirement"]
    assert "at least one step" in requirement
    assert "add" in requirement


def test_a_revision_that_keeps_the_completed_step_and_adds_work_is_accepted(revising):
    database, task, registry = revising

    validate_plan(
        [SEARCH_STEP, FETCH_STEP],
        task=task,
        registry=registry,
        completed_identities=tasks.completed_step_identities(database, task.task_id),
    )


def test_an_edited_step_counts_as_new_work(revising):
    """Identity is the whole step text, so a genuinely different step qualifies."""
    database, task, registry = revising
    rewritten = dict(SEARCH_STEP, description="Establish the date, in the user's timezone.")

    validate_plan(
        [rewritten],
        task=task,
        registry=registry,
        completed_identities=tasks.completed_step_identities(database, task.task_id),
    )


def test_an_initial_plan_is_never_subject_to_the_rule(revising):
    """`completed_identities` is None for a first plan; repeating a step is legal."""
    _, task, registry = revising

    validate_plan([SEARCH_STEP], task=task, registry=registry)
