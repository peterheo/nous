from __future__ import annotations

import pytest

from harness.agent.plan import produce
from harness.agent.schema import PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.external import register_external_tools


@pytest.mark.asyncio
async def test_reminder_plan_repairs_asserted_step_before_side_effect(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    registry = build_registry(allowed_hosts=("api.example.com",))
    register_external_tools(registry, provider_host="api.example.com")
    task = tasks.create(
        database,
        goal="Create a reminder named Nous end-to-end test for 3 minutes from now.",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")

    bad_plan = {
        "steps": [
            {
                "description": "Determine the reminder time",
                "tools": [],
                "completion_criteria": [{"text": "Time determined", "verification": "asserted"}],
            },
            {
                "description": "Create the reminder",
                "tools": ["create_reminder"],
                "completion_criteria": [
                    {
                        "text": "Provider confirms the reminder",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            },
        ]
    }
    repaired_plan = {
        "steps": [
            {
                "description": "Create the reminder at the requested relative time",
                "tools": ["create_reminder"],
                "completion_criteria": [
                    {
                        "text": "Provider confirms the reminder",
                        "verification": "observational",
                        "evidence": "latest.ok",
                    }
                ],
            }
        ]
    }
    fake = FakeLLM()
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [bad_plan, repaired_plan])

    committed = await produce(
        database,
        fake,
        registry,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id="trace_deadbeef",
    )

    assert committed.version == 1
    assert tasks.get_steps(database, committed.plan_id)[0].tools == ["create_reminder"]
    first_instruction = fake.structured_calls[0][1][-1]["content"]
    repair_instruction = fake.structured_calls[1][1][-1]["content"]
    assert "Every step through the final side-effect step" in first_instruction
    assert "P3_SIDE_EFFECT_VERIFIABILITY" in repair_instruction
    assert "latest.ok" in repair_instruction
    rejected = [event for event in events.list_events(database) if event.type == "plan_rejected"]
    assert rejected[-1].payload["rule_id"] == "P3_SIDE_EFFECT_VERIFIABILITY"
    assert "requirement" in rejected[-1].payload
