"""Regression: repeated completion refusal must not be answered with a revision.

In task_bf69565a the remedy fed the loop. Two identical `completion_criteria_failed`
refusals triggered `revise_plan`; a revision mints fresh step ids, so the
replacement step was unobserved for exactly the same reason and produced the same
refusal. Three rounds of that exhausted `max_plan_revisions` after one tool call.

A revision is the right answer when the step *has* an observation and the
evidence path is wrong (that is the 2026-07-25 case, covered by
`tests/m9/test_agent_loop.py::test_repeated_completion_refusal_revises_plan`).
It is the wrong answer when no tool has run: there the repair is to call the
tool, and ignoring that is bounded by `max_consecutive_failures`.
"""

from __future__ import annotations

import pytest

from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway

PLAN = {
    "steps": [
        {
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
    ]
}


@pytest.fixture
def runtime(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    return database, registry, ToolGateway(database, registry, workspace)


async def _drive(runtime, decisions, rounds):
    database, registry, gateway = runtime
    fake = FakeLLM()
    fake.queue_structured(PLAN_SCHEMA_NAME, PLAN)
    fake.add_structured_sequence(DECISION_SCHEMA_NAME, decisions)
    task = tasks.create(
        database,
        goal="Get the current time",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_remedy",
        enqueue=False,
    )
    for _ in range(rounds):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_remedy",
        )
    return database, task


@pytest.mark.asyncio
async def test_an_unobserved_step_strikes_instead_of_revising(runtime):
    database, task = await _drive(runtime, [{"decision": "complete_step"}] * 3, 3)
    current = tasks.get(database, task.task_id)
    types = [event.type for event in events.list_events(database)]

    assert current.spent["revisions"] == 0
    assert "plan_revised" not in types
    assert "completion_without_tool_call" in types
    # Bounded: the strike counter moves, so ignoring the instruction cannot loop
    # until the step budget drains.
    assert current.spent["consecutive_failures"] > 0


@pytest.mark.asyncio
async def test_the_refusal_the_model_receives_names_the_tool(runtime):
    database, task = await _drive(runtime, [{"decision": "complete_step"}] * 2, 2)
    refusals = [
        event
        for event in events.list_events(database)
        if event.type == "decision_refused" and event.task_id == task.task_id
    ]
    assert refusals
    detail = refusals[0].payload["failures"][0]["detail"]
    assert "get_current_time" in detail
    assert "does not count for this one" in detail


@pytest.mark.asyncio
async def test_calling_the_tool_then_completing_still_works(runtime):
    """The instruction the refusal gives must actually resolve the step."""
    database, task = await _drive(
        runtime,
        [
            {"decision": "complete_step"},
            {
                "decision": "call_tool",
                "tool_id": "get_current_time",
                "arguments": {"zone": "UTC"},
            },
            {"decision": "complete_step"},
            {"decision": "finish", "result": "The current UTC time was retrieved."},
        ],
        5,
    )
    current = tasks.get(database, task.task_id)
    assert current.status == "completed"
    assert current.spent["revisions"] == 0
