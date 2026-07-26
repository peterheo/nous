from __future__ import annotations

import asyncio
import os
import socket

import pytest

from harness.agent import graph as graph_module
from harness.agent.graph import _build_graph
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings
from harness.llm.fake import FakeLLM
from harness.store import db, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


def test_stage2_graph_exposes_the_ratified_control_flow():
    graph = _build_graph().get_graph()
    assert {
        "load_task",
        "budget_guard",
        "load_context",
        "plan_task",
        "select_step",
        "prepare_decision",
        "decide",
        "dispatch_decision",
        "tool_admission",
        "dispatch_action",
        "evaluate_completion",
        "complete_task",
        "revise_plan",
        "fail_task",
        "error",
    } <= set(graph.nodes)


@pytest.mark.asyncio
async def test_error_edge_reraises_the_exact_failure_after_partial_writes(tmp_path, monkeypatch):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    task = tasks.create(
        database,
        goal="Fail while planning",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_langgraph_error",
        enqueue=False,
    )
    failure = RuntimeError("planner exploded")

    async def explode(*args, **kwargs):
        del args, kwargs
        raise failure

    monkeypatch.setattr(graph_module.plan, "produce", explode)
    with pytest.raises(RuntimeError, match="planner exploded") as raised:
        await run_iteration(
            database,
            FakeLLM(),
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_langgraph_error",
        )

    assert raised.value is failure
    assert tasks.get(database, task.task_id).status == "planning"


@pytest.mark.asyncio
async def test_cancellation_bypasses_the_error_edge(tmp_path, monkeypatch):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    task = tasks.create(
        database,
        goal="Cancel while planning",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_langgraph_cancel",
        enqueue=False,
    )

    async def cancel(*args, **kwargs):
        del args, kwargs
        raise asyncio.CancelledError

    monkeypatch.setattr(graph_module.plan, "produce", cancel)
    with pytest.raises(asyncio.CancelledError):
        await run_iteration(
            database,
            FakeLLM(),
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_langgraph_cancel",
        )


@pytest.mark.asyncio
async def test_full_graph_iteration_never_opens_a_tracing_socket(tmp_path, monkeypatch):
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGCHAIN_TRACING_V2"] == "false"

    attempted: list[object] = []

    def refuse_socket(self, address):
        del self
        attempted.append(address)
        raise AssertionError(f"unexpected network connection: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", refuse_socket)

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
                    "description": "Answer directly",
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
        goal="Give a short answer",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_langgraph_no_egress",
        enqueue=False,
    )

    for _ in range(2):
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_langgraph_no_egress",
        )

    assert attempted == []
    assert tasks.get_steps(database, tasks.get(database, task.task_id).plan_id)[0].status == (
        "completed"
    )
