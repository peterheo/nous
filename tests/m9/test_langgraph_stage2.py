"""Stage 2 acceptance: durable checkpoints and confirmation interrupts."""

from __future__ import annotations

from contextlib import closing

import pytest

from harness.agent.checkpoint import (
    GRAPH_CHECKPOINT_SCHEMA_VERSION,
    CheckpointCompatibilityError,
    CheckpointResumeError,
    NousSQLiteSaver,
)
from harness.agent.graph import _build_graph, iteration_graph
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, tasks
from harness.store.db import transaction
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


async def _interrupt_overwrite(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "out.txt"
    target.write_text("old", encoding="utf-8")
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Overwrite the file",
                    "tools": ["write_file"],
                    "completion_criteria": [
                        {
                            "text": "New content is present",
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
        goal="Update out.txt",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_stage2_plan",
        enqueue=False,
    )
    for trace_id in ("trace_stage2_plan", "trace_stage2_interrupt"):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id=trace_id,
        )
    waiting = tasks.get(database, task.task_id)
    action = tasks.get_action(database, waiting.pending_action_id)
    assert waiting.status == "waiting_for_user"
    assert target.read_text(encoding="utf-8") == "old"
    return database, registry, gateway, fake, task, action, target


def test_stage2_migration_keeps_graph_state_separate_from_audit_checkpoints(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    with closing(database.connect()) as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        version = connection.execute(
            "SELECT COUNT(*) AS count FROM schema_migrations WHERE version = 14"
        ).fetchone()["count"]
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(graph_checkpoints)").fetchall()
        }
    assert {"checkpoints", "graph_checkpoints", "graph_checkpoint_writes"} <= tables
    assert version == 1
    assert {
        "task_id",
        "checkpoint_ns",
        "checkpoint_id",
        "schema_version",
        "checkpoint",
        "metadata",
    } <= columns


@pytest.mark.asyncio
async def test_confirmation_interrupt_survives_graph_reconstruction_without_double_spend(
    tmp_path,
):
    database, registry, gateway, fake, task, action, target = await _interrupt_overwrite(tmp_path)
    before = tasks.get(database, task.task_id)
    assert before.spent["steps"] == 1

    graph = iteration_graph(database)
    config = {"configurable": {"thread_id": task.task_id}}
    snapshot = await graph.aget_state(config)
    assert [item.value for item in snapshot.interrupts] == [
        {
            "action_id": action.action_id,
            "tool_id": "write_file",
            "disclosure": None,
        }
    ]
    saver = NousSQLiteSaver(database)
    listed = [item async for item in saver.alist(config, limit=2)]
    assert len(listed) == 2
    exact = await saver.aget_tuple(listed[0].config)
    assert exact is not None
    assert exact.checkpoint["id"] == listed[0].checkpoint["id"]
    older = [item async for item in saver.alist(config, before=listed[0].config, limit=1)]
    assert len(older) == 1
    assert older[0].checkpoint["id"] != listed[0].checkpoint["id"]
    with closing(database.connect()) as connection:
        graph_rows = connection.execute(
            "SELECT COUNT(*) AS count FROM graph_checkpoints WHERE task_id = ?",
            (task.task_id,),
        ).fetchone()["count"]
        interrupt_rows = connection.execute(
            "SELECT COUNT(*) AS count FROM graph_checkpoint_writes "
            "WHERE task_id = ? AND channel = '__interrupt__'",
            (task.task_id,),
        ).fetchone()["count"]
        audit_rows = connection.execute(
            "SELECT COUNT(*) AS count FROM checkpoints "
            "WHERE task_id = ? AND reason = 'waiting_for_user'",
            (task.task_id,),
        ).fetchone()["count"]
    assert graph_rows > 1
    assert interrupt_rows == 1
    assert audit_rows == 1

    tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_stage2_confirm")
    iteration_graph.cache_clear()  # Simulate a process restart before the queued resume job.
    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id="trace_stage2_resume",
    )

    assert target.read_text(encoding="utf-8") == "new"
    assert tasks.get_action(database, action.action_id).status == "completed"
    assert len(tasks.list_actions(database, task.task_id)) == 1
    assert tasks.get(database, task.task_id).spent["steps"] == 1


@pytest.mark.asyncio
async def test_incompatible_checkpoint_fails_closed_before_confirmed_effect(tmp_path):
    database, registry, gateway, fake, task, action, target = await _interrupt_overwrite(tmp_path)
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_stage2_confirm")
    with transaction(database) as connection:
        connection.execute(
            "UPDATE graph_checkpoints SET schema_version = ? WHERE task_id = ?",
            (GRAPH_CHECKPOINT_SCHEMA_VERSION + 1, task.task_id),
        )
    iteration_graph.cache_clear()

    with pytest.raises(CheckpointCompatibilityError, match="resume refused"):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_stage2_bad_schema",
        )
    assert target.read_text(encoding="utf-8") == "old"
    assert tasks.get_action(database, action.action_id).status == "pending"


@pytest.mark.asyncio
async def test_incompatible_boundary_checkpoint_reconstructs_from_durable_task_rows(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    fake = FakeLLM()
    fake.queue_structured(
        PLAN_SCHEMA_NAME,
        {
            "steps": [
                {
                    "description": "Answer",
                    "tools": [],
                    "completion_criteria": [
                        {"text": "Answer supplied", "verification": "asserted"}
                    ],
                }
            ]
        },
    )
    fake.queue_structured(DECISION_SCHEMA_NAME, {"decision": "complete_step"})
    task = tasks.create(
        database,
        goal="Answer without tools",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_stage2_boundary",
        enqueue=False,
    )
    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id="trace_stage2_plan",
    )
    with transaction(database) as connection:
        connection.execute(
            "UPDATE graph_checkpoints SET schema_version = ? WHERE task_id = ?",
            (GRAPH_CHECKPOINT_SCHEMA_VERSION + 1, task.task_id),
        )
    iteration_graph.cache_clear()

    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id="trace_stage2_reconstruct",
    )

    step = tasks.get_steps(database, tasks.get(database, task.task_id).plan_id)[0]
    assert step.status == "completed"
    with closing(database.connect()) as connection:
        versions = {
            row["schema_version"]
            for row in connection.execute(
                "SELECT schema_version FROM graph_checkpoints WHERE task_id = ?",
                (task.task_id,),
            ).fetchall()
        }
    assert versions == {GRAPH_CHECKPOINT_SCHEMA_VERSION}


@pytest.mark.asyncio
async def test_missing_interrupt_fails_closed_before_confirmed_effect(tmp_path):
    database, registry, gateway, fake, task, action, target = await _interrupt_overwrite(tmp_path)
    tasks.confirm_action(database, task.task_id, action.action_id, trace_id="trace_stage2_confirm")
    await NousSQLiteSaver(database).adelete_thread(task.task_id)
    iteration_graph.cache_clear()

    with pytest.raises(CheckpointResumeError, match="no matching graph interrupt"):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_stage2_missing",
        )
    assert target.read_text(encoding="utf-8") == "old"
    assert tasks.get_action(database, action.action_id).status == "pending"


def test_stage2_graph_deletes_the_procedural_confirmation_resume_node():
    graph = _build_graph().get_graph()
    assert "resume_confirmed_action" not in graph.nodes
