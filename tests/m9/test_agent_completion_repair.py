from __future__ import annotations

import pytest

from harness.agent import validators
from harness.agent.execution import build_decision_instruction
from harness.agent.loop import run_iteration
from harness.agent.schema import (
    DECISION_SCHEMA_NAME,
    PLAN_SCHEMA_NAME,
    decision_repair_guidance,
)
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


@pytest.fixture
def runtime(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    return database, workspace, registry, ToolGateway(database, registry, workspace)


@pytest.mark.asyncio
async def test_premature_finish_after_satisfied_tool_step_repairs_to_complete_step(runtime):
    database, workspace, registry, gateway = runtime
    (workspace / "note.txt").write_text("hello", encoding="utf-8")
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Read the note",
                    "tools": ["read_file"],
                    "completion_criteria": [
                        {
                            "text": "Read succeeded",
                            "verification": "observational",
                            "evidence": "latest.ok",
                        }
                    ],
                }
            ]
        },
    )
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "note.txt"}},
            {"decision": "finish", "result": "The note says hello."},
            {"decision": "complete_step"},
            {"decision": "finish", "result": "The note says hello."},
        ],
    )
    task = tasks.create(
        database,
        goal="Read note.txt",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_finish_repair",
        enqueue=False,
    )

    for _ in range(4):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_finish_repair",
        )

    completed = tasks.get(database, task.task_id)
    assert completed.status == "completed"
    assert completed.result == "The note says hello."
    assert len(tasks.list_actions(database, task.task_id)) == 1
    repair_prompt = fake.structured_calls[3][1][-1]["content"]
    assert decision_repair_guidance("active_step_satisfied_requires_complete_step") in repair_prompt


@pytest.mark.asyncio
async def test_completed_but_insufficient_lookup_repairs_to_revised_plan(runtime):
    database, workspace, registry, gateway = runtime
    (workspace / "weather-search.txt").write_text(
        "Falls Church weather result links; no current temperature.", encoding="utf-8"
    )
    (workspace / "weather-details.txt").write_text(
        "Falls Church: 82 F, partly cloudy.", encoding="utf-8"
    )
    fake = FakeLLM()
    fake.add_structured_sequence(
        PLAN_SCHEMA_NAME,
        [
            {
                "steps": [
                    {
                        "description": "Look up today's Falls Church weather",
                        "tools": ["read_file"],
                        "completion_criteria": [
                            {
                                "text": "The lookup succeeded",
                                "verification": "observational",
                                "evidence": "latest.ok",
                            }
                        ],
                    }
                ]
            },
            {
                "steps": [
                    {
                        "description": "Read a source with current weather details",
                        "tools": ["read_file"],
                        "completion_criteria": [
                            {
                                "text": "Detailed weather source read successfully",
                                "verification": "observational",
                                "evidence": "latest.ok",
                            }
                        ],
                    }
                ]
            },
        ],
    )
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            {
                "decision": "call_tool",
                "tool_id": "read_file",
                "arguments": {"path": "weather-search.txt"},
            },
            {"decision": "complete_step"},
            {
                "decision": "fail",
                "message": "The search output lacks the current temperature.",
            },
            {"decision": "revise_plan"},
            {
                "decision": "call_tool",
                "tool_id": "read_file",
                "arguments": {"path": "weather-details.txt"},
            },
            {"decision": "complete_step"},
            {"decision": "finish", "result": "Falls Church is 82 F and partly cloudy."},
        ],
    )
    task = tasks.create(
        database,
        goal="What's the weather today in Falls Church?",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_weather_repair",
        enqueue=False,
    )

    for _ in range(7):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_weather_repair",
        )

    completed = tasks.get(database, task.task_id)
    assert completed.status == "completed"
    assert completed.result == "Falls Church is 82 F and partly cloudy."
    assert completed.spent["revisions"] == 1
    assert [action.arguments["path"] for action in tasks.list_actions(database, task.task_id)] == [
        "weather-search.txt",
        "weather-details.txt",
    ]
    plan_calls = [messages for name, messages in fake.structured_calls if name == PLAN_SCHEMA_NAME]
    assert "Search-result snippets may be insufficient" in plan_calls[0][-1]["content"]
    decision_calls = [
        messages for name, messages in fake.structured_calls if name == DECISION_SCHEMA_NAME
    ]
    assert "semantically sufficient" in decision_calls[1][-1]["content"]
    assert (
        decision_repair_guidance("all_steps_complete_requires_finish_or_revise")
        in decision_calls[3][-1]["content"]
    )


def test_latest_observation_is_scoped_to_its_plan_step(runtime):
    database, _workspace, _registry, _gateway = runtime
    task = tasks.create(
        database,
        goal="Read two values",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_scoped_latest",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_scoped_latest")
    plan = tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "First read",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "First succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
            {
                "description": "Second read",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "Second succeeded",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
        ],
        trace_id="trace_scoped_latest",
    )
    first, second = tasks.get_steps(database, plan.plan_id)
    first_action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=first.step_id,
        tool_id="read_file",
        arguments={"path": "first.txt"},
        idempotency_key="first",
        trace_id="trace_scoped_latest",
    )
    tasks.complete_action(
        database,
        first_action.action_id,
        receipt={"ok": True},
        ok=True,
        trace_id="trace_scoped_latest",
    )
    tasks.complete_step(database, task.task_id, first.step_id, trace_id="trace_scoped_latest")
    second_action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=second.step_id,
        tool_id="read_file",
        arguments={"path": "second.txt"},
        idempotency_key="second",
        trace_id="trace_scoped_latest",
    )
    tasks.complete_action(
        database,
        second_action.action_id,
        receipt={"ok": False},
        ok=False,
        trace_id="trace_scoped_latest",
    )

    first_result = validators.evaluate_observational(
        database,
        task_id=task.task_id,
        evidence="latest.ok",
        step_id=first.step_id,
    )
    second_result = validators.evaluate_observational(
        database,
        task_id=task.task_id,
        evidence="latest.ok",
        step_id=second.step_id,
    )

    assert first_result.passed is True
    assert second_result.passed is False


def test_ready_step_instruction_advances_to_a_planned_fallback_stage():
    instruction = build_decision_instruction(
        all_steps_complete=False,
        active_step_ready=True,
    )

    assert "later plan step" in instruction
    assert "complete_step" in instruction
