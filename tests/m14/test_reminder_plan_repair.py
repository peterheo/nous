from __future__ import annotations

import pytest

from harness.agent import plan as plan_module
from harness.agent.plan import PlanRejected, produce, validate_plan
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
    register_external_tools(
        registry, search_host="api.example.com", reminder_host="api.example.com"
    )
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_evidence",
    ["latest.time", "latest.output.date and latest.output.weekday"],
)
async def test_plan_repairs_invalid_receipt_evidence_path(tmp_path, invalid_evidence):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    registry = build_registry()
    task = tasks.create(
        database,
        goal="Get the current local time.",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")

    def time_plan(evidence: str):
        return {
            "steps": [
                {
                    "description": "Get the current local time",
                    "tools": ["get_current_time"],
                    "completion_criteria": [
                        {
                            "text": "The tool returns a local timestamp",
                            "verification": "observational",
                            "evidence": evidence,
                        }
                    ],
                }
            ]
        }

    fake = FakeLLM()
    fake.add_structured_sequence(
        PLAN_SCHEMA_NAME,
        [time_plan(invalid_evidence), time_plan("latest.output.iso8601")],
    )

    committed = await produce(
        database,
        fake,
        registry,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id="trace_deadbeef",
    )

    criterion = tasks.get_steps(database, committed.plan_id)[0].completion_criteria[0]
    assert criterion["evidence"] == "latest.output.iso8601"
    repair_instruction = fake.structured_calls[1][1][-1]["content"]
    assert "P2_EVIDENCE_PATH" in repair_instruction
    assert "latest.output.<field>" in repair_instruction
    rejected = [event for event in events.list_events(database) if event.type == "plan_rejected"]
    assert rejected[-1].payload["invalid_evidence"] == invalid_evidence


def _observational_plan(criterion: dict) -> list[dict]:
    return [
        {
            "description": "Get the current local time",
            "tools": ["get_current_time"],
            "completion_criteria": [criterion],
        }
    ]


def _validate(steps: list[dict], tmp_path) -> None:
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    task = tasks.create(
        database,
        goal="Get the current local time.",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    validate_plan(
        steps,
        task=task,
        registry=build_registry(),
        allowed_tools={"get_current_time"},
    )


def test_conjoined_evidence_rejection_asks_for_one_path_per_criterion(tmp_path):
    """The live heartbeat glued two documented examples with "and".

    task_af4d4db8 (2026-07-25) wrote
    "latest.output.iso8601 and latest.output.weekday" — the rejection named the
    field syntax but never said a criterion holds exactly one path, so the
    retry dropped evidence entirely and died on P2_EVIDENCE_REQUIRED.
    """
    steps = _observational_plan(
        {
            "text": "The tool returns a local timestamp",
            "verification": "observational",
            "evidence": "latest.output.iso8601 and latest.output.weekday",
        }
    )

    with pytest.raises(PlanRejected) as caught:
        _validate(steps, tmp_path)

    assert caught.value.detail["invalid_evidence"] == (
        "latest.output.iso8601 and latest.output.weekday"
    )
    requirement = caught.value.detail["requirement"]
    assert "exactly one" in requirement
    # The retry must be told where the second fact goes, or it drops evidence.
    assert "separate criterion" in requirement


def test_missing_evidence_rejection_is_actionable(tmp_path):
    """P2_EVIDENCE_REQUIRED carried an empty detail, so the repair prompt read
    "rejected by P2_EVIDENCE_REQUIRED: {}" and the planner had nothing to act on."""
    steps = _observational_plan(
        {"text": "The tool returns a local timestamp", "verification": "observational"}
    )

    with pytest.raises(PlanRejected) as caught:
        _validate(steps, tmp_path)

    requirement = caught.value.detail["requirement"]
    assert "evidence" in requirement
    assert "latest.ok" in requirement


def test_plan_instruction_requires_one_evidence_path_per_criterion():
    instruction = plan_module.build_plan_instruction(["get_current_time"])

    assert "exactly one" in instruction
    assert "separate criterion" in instruction
