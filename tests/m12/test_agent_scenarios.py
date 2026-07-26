from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from harness.agent import recover
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


def _runtime(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    return database, workspace, registry, ToolGateway(database, registry, workspace)


def _asserted_step(description: str):
    return {
        "description": description,
        "tools": [],
        "completion_criteria": [{"text": "Recorded", "verification": "asserted"}],
    }


async def _iterate(database, fake, registry, gateway, task_id, count):
    for _ in range(count):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task_id,
            context_settings=ContextSettings(),
            trace_id="trace_deadbeef",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["two_steps", "three_steps"])
async def test_multi_step_completion_scenarios(tmp_path, variant):
    database, _workspace, registry, gateway = _runtime(tmp_path)
    count = 2 if variant == "two_steps" else 3
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME, {"steps": [_asserted_step(f"Step {index}") for index in range(count)]}
    )
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [{"decision": "complete_step"} for _ in range(count)]
        + [{"decision": "finish", "result": variant}],
    )
    task = tasks.create(
        database,
        goal=variant,
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    await _iterate(database, fake, registry, gateway, task.task_id, count + 2)
    assert tasks.get(database, task.task_id).status == "completed"
    with database.connect() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM graph_checkpoints WHERE task_id = ?",
                (task.task_id,),
            ).fetchone()[0]
            == 0
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["missing_then_fallback", "denied_then_fallback"])
async def test_tool_failure_fallback_scenarios(tmp_path, variant):
    database, workspace, registry, gateway = _runtime(tmp_path)
    (workspace / "fallback.txt").write_text("fallback", encoding="utf-8")
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Read a usable file",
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
    first = (
        {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "missing.txt"}}
        if variant == "missing_then_fallback"
        else {
            "decision": "call_tool",
            "tool_id": "write_file",
            "arguments": {"path": "bad.txt", "content": "denied"},
        }
    )
    fake.add_structured_sequence(
        DECISION_SCHEMA_NAME,
        [
            first,
            {
                "decision": "call_tool",
                "tool_id": "read_file",
                "arguments": {"path": "fallback.txt"},
            },
            {"decision": "complete_step"},
            {"decision": "finish", "result": variant},
        ],
    )
    task = tasks.create(
        database,
        goal=variant,
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    await _iterate(database, fake, registry, gateway, task.task_id, 5)
    assert tasks.get(database, task.task_id).status == "completed"
    if variant == "denied_then_fallback":
        assert not (workspace / "bad.txt").exists()
        assert any(event.type == "action_denied" for event in events.list_events(database))


@pytest.mark.asyncio
@pytest.mark.parametrize("overwrite", [False, True])
async def test_confirmation_scenarios(tmp_path, overwrite):
    database, workspace, registry, gateway = _runtime(tmp_path)
    if overwrite:
        (workspace / "out.txt").write_text("old", encoding="utf-8")
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Write output",
                    "tools": ["write_file"],
                    "completion_criteria": [
                        {
                            "text": "Output exists",
                            "verification": "deterministic",
                            "validator": 'file_contains("out.txt","new")',
                        }
                    ],
                }
            ]
        },
    )
    fake.queue_structured(
        DECISION_SCHEMA_NAME,
        {
            "decision": "call_tool",
            "tool_id": "write_file",
            "arguments": {"path": "out.txt", "content": "new"},
        },
    )
    task = tasks.create(
        database,
        goal="write",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    await _iterate(database, fake, registry, gateway, task.task_id, 2)
    current = tasks.get(database, task.task_id)
    if overwrite:
        assert current.status == "waiting_for_user"
        assert (workspace / "out.txt").read_text(encoding="utf-8") == "old"
        tasks.confirm_action(
            database, task.task_id, current.pending_action_id, trace_id="trace_deadbeef"
        )
        await _iterate(database, fake, registry, gateway, task.task_id, 1)
    else:
        assert current.status == "running"
    assert (workspace / "out.txt").read_text(encoding="utf-8") == "new"


@pytest.mark.parametrize("effect_happened", [False, True])
def test_crash_after_side_effect_scenarios(tmp_path, effect_happened):
    database, workspace, _registry, _gateway = _runtime(tmp_path)
    task = tasks.create(
        database,
        goal="write",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")
    step_doc = {
        "description": "Write",
        "tools": ["write_file"],
        "completion_criteria": [
            {"text": "Exists", "verification": "deterministic", "validator": "file_exists(out.txt)"}
        ],
    }
    tasks.commit_plan(database, task.task_id, [step_doc], trace_id="trace_deadbeef")
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="write_file",
        arguments={"path": "out.txt", "content": "new"},
        idempotency_key=f"{task.task_id}:1:1:1",
        intent_hash=tasks.content_hash("new"),
        prior_state={"exists": False},
        trace_id="trace_deadbeef",
    )
    if effect_happened:
        (workspace / "out.txt").write_text("new", encoding="utf-8")
    recover.reconcile(database, workspace=workspace)
    expected = "completed" if effect_happened else "failed"
    assert tasks.get_action(database, action.action_id).status == expected


@pytest.mark.parametrize("running", [False, True])
def test_cancellation_scenarios(tmp_path, running):
    database, _workspace, _registry, _gateway = _runtime(tmp_path)
    task = tasks.create(
        database,
        goal="cancel",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    if running:
        tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")
        tasks.commit_plan(
            database, task.task_id, [_asserted_step("work")], trace_id="trace_deadbeef"
        )
    tasks.cancel(database, task.task_id, trace_id="trace_deadbeef")
    assert tasks.get(database, task.task_id).status == "cancelled"


@pytest.mark.asyncio
async def test_step_budget_exhaustion_scenario(tmp_path):
    database, _workspace, registry, gateway = _runtime(tmp_path)
    fake = FakeLLM()
    fake.queue_structured(PLAN_SCHEMA_NAME, {"steps": [_asserted_step("work")]})
    fake.queue_structured(DECISION_SCHEMA_NAME, {"decision": "finish", "result": "too early"})
    budget = AgentSettings(max_steps=1).budget_snapshot()
    task = tasks.create(
        database, goal="bounded", budgets=budget, trace_id="trace_deadbeef", enqueue=False
    )
    await _iterate(database, fake, registry, gateway, task.task_id, 3)
    failed = tasks.get(database, task.task_id)
    assert failed.status == "failed"
    assert failed.checkpoint_id is not None and failed.result
    assert any(event.type == "budget_exhausted" for event in events.list_events(database))


def test_deadline_exhaustion_scenario(tmp_path):
    database, workspace, _registry, _gateway = _runtime(tmp_path)
    task = tasks.create(
        database,
        goal="deadline",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    with db.transaction(database) as connection:
        connection.execute(
            "UPDATE tasks SET deadline_at = ? WHERE task_id = ?", (past, task.task_id)
        )
    recover.reconcile(database, workspace=workspace)
    expired = tasks.get(database, task.task_id)
    assert expired.status == "expired" and expired.result and expired.checkpoint_id


@pytest.mark.asyncio
async def test_loop_detection_scenario(tmp_path):
    database, workspace, registry, gateway = _runtime(tmp_path)
    (workspace / "same.txt").write_text("same", encoding="utf-8")
    plan_doc = {
        "steps": [
            {
                "description": "Read until useful",
                "tools": ["read_file"],
                "completion_criteria": [
                    {
                        "text": "Expected data found",
                        "verification": "observational",
                        "evidence": "latest.output.missing",
                    }
                ],
            }
        ]
    }
    fake = FakeLLM()
    fake.add_structured_sequence(PLAN_SCHEMA_NAME, [plan_doc, plan_doc])
    repeated = {"decision": "call_tool", "tool_id": "read_file", "arguments": {"path": "same.txt"}}
    fake.add_structured_sequence(DECISION_SCHEMA_NAME, [repeated, repeated, repeated])
    task = tasks.create(
        database,
        goal="detect loop",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    await _iterate(database, fake, registry, gateway, task.task_id, 5)
    assert tasks.get_plan(database, tasks.get(database, task.task_id).plan_id).version == 2
    event_types = {event.type for event in events.list_events(database)}
    assert {"loop_detected", "plan_revised"} <= event_types
