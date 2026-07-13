from __future__ import annotations

import pytest

from harness.agent import recover
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, events, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


def _plan(path: str, content: str):
    return {
        "steps": [
            {
                "description": "Write the file",
                "tools": ["write_file"],
                "completion_criteria": [
                    {
                        "text": "Content is present",
                        "verification": "deterministic",
                        "validator": f'file_contains("{path}","{content}")',
                    }
                ],
            }
        ]
    }


@pytest.mark.asyncio
async def test_overwrite_waits_for_exact_confirmation(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "out.txt"
    target.write_text("old", encoding="utf-8")
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(PLAN_SCHEMA_NAME, _plan("out.txt", "new"))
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
        goal="Update out.txt",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    await run_iteration(
        database, fake, registry, gateway, task_id=task.task_id, context_settings=ContextSettings()
    )
    await run_iteration(
        database, fake, registry, gateway, task_id=task.task_id, context_settings=ContextSettings()
    )

    waiting = tasks.get(database, task.task_id)
    action = tasks.get_action(database, waiting.pending_action_id)
    assert waiting.status == "waiting_for_user"
    assert target.read_text(encoding="utf-8") == "old"
    assert action.prior_state["content"] == "old"
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_deadbeef")
    await run_iteration(
        database, fake, registry, gateway, task_id=task.task_id, context_settings=ContextSettings()
    )
    assert target.read_text(encoding="utf-8") == "new"
    assert tasks.get_action(database, action.action_id).status == "completed"
    event_types = {event.type for event in events.list_events(database)}
    assert {"confirmation_requested", "confirmation_granted"} <= event_types


def test_pending_write_reconciles_from_intent_hash_without_reexecution(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task = tasks.create(
        database,
        goal="Write",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_deadbeef",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")
    tasks.commit_plan(
        database, task.task_id, _plan("new.txt", "done")["steps"], trace_id="trace_deadbeef"
    )
    task = tasks.get(database, task.task_id)
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="write_file",
        arguments={"path": "new.txt", "content": "done"},
        idempotency_key=f"{task.task_id}:1:1:1",
        intent_hash=tasks.content_hash("done"),
        prior_state={"exists": False},
        trace_id="trace_deadbeef",
    )
    (workspace / "new.txt").write_text("done", encoding="utf-8")
    recover.reconcile(database, workspace=workspace)
    assert tasks.get_action(database, action.action_id).status == "completed"
    assert tasks.get(database, task.task_id).status == "running"
    assert tasks.get_action(database, action.action_id).receipt["output"]["reconciled"] is True
    assert any(event.type == "task_reconciled" for event in events.list_events(database))


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["../outside.txt", "/tmp/outside.txt"])
async def test_write_file_reuses_workspace_escape_policy(tmp_path, path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, build_registry(write_file_max_bytes=262144), workspace)
    result = await gateway.execute(
        "write_file",
        {"path": path, "content": "denied"},
        allowed_tools={"write_file"},
        trace_id="trace_deadbeef",
        session_id=None,
    )
    assert result.ok is False and result.error == "path_denied"


@pytest.mark.asyncio
async def test_write_file_enforces_utf8_byte_cap_at_gateway(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = ToolGateway(database, build_registry(write_file_max_bytes=8), workspace)
    result = await gateway.execute(
        "write_file",
        {"path": "large.txt", "content": "😀😀😀"},
        allowed_tools={"write_file"},
        trace_id="trace_deadbeef",
        session_id=None,
    )
    assert result.ok is False and result.error == "invalid_arguments"
    assert not (workspace / "large.txt").exists()
