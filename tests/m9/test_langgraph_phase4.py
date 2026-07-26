"""LangGraph migration Phase 4: parallel non-model context retrieval."""

from __future__ import annotations

import asyncio
import threading

import pytest

from harness.agent import graph as graph_module
from harness.agent.checkpoint import GRAPH_CHECKPOINT_SCHEMA_VERSION
from harness.agent.graph import _build_graph
from harness.agent.loop import run_iteration
from harness.agent.schema import DECISION_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.llm.fake import FakeLLM
from harness.store import core, db, tasks
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway


def _running_task(database):
    task = tasks.create(
        database,
        goal="Answer with assembled context",
        budgets=AgentSettings().budget_snapshot(),
        trace_id="trace_phase4_setup",
        enqueue=False,
    )
    tasks.transition(database, task.task_id, "planning", trace_id="trace_phase4_setup")
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Answer",
                "tools": [],
                "completion_criteria": [{"text": "Answer supplied", "verification": "asserted"}],
            }
        ],
        trace_id="trace_phase4_setup",
    )
    return tasks.get(database, task.task_id)


def test_phase4_graph_exposes_the_parallel_context_stage():
    assert GRAPH_CHECKPOINT_SCHEMA_VERSION == 2
    graph = _build_graph().get_graph()
    assert "retrieve_context_parallel" in graph.nodes
    assert any(
        edge.source == "load_context" and edge.target == "retrieve_context_parallel"
        for edge in graph.edges
    )
    assert {
        edge.target
        for edge in graph.edges
        if edge.source == "retrieve_context_parallel" and edge.data in {"plan", "running"}
    } == {"plan_task", "load_observations"}


@pytest.mark.asyncio
async def test_non_model_context_reads_overlap_and_merge_in_fixed_order(tmp_path, monkeypatch):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    task = _running_task(database)
    fake = FakeLLM()
    fake.queue_structured(DECISION_SCHEMA_NAME, {"decision": "complete_step"})

    semantic_started = threading.Event()
    core_started = threading.Event()
    recent_started = threading.Event()
    semantic_calls = 0

    async def semantic(*args, **kwargs):
        nonlocal semantic_calls
        del args, kwargs
        semantic_calls += 1
        semantic_started.set()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2
        while not (core_started.is_set() and recent_started.is_set()):
            if loop.time() >= deadline:
                raise AssertionError("non-model context reads did not overlap semantic retrieval")
            await asyncio.sleep(0.005)
        return [ContextItem("retrieved_memory", "mem_phase4", "retrieved fact")]

    def served(*args, **kwargs):
        del args, kwargs
        assert semantic_started.wait(2)
        core_started.set()
        return core.CoreMemory(
            version=1,
            content="pinned fact",
            diff=None,
            created_by="user",
            pending_review=False,
            created_at="2026-07-26T00:00:00Z",
        )

    def recent(*args, **kwargs):
        del args, kwargs
        assert semantic_started.wait(2)
        recent_started.set()
        return [{"kind": "event", "type": "test_observation", "payload": {"ok": True}}]

    monkeypatch.setattr(graph_module, "retrieve_for_task", semantic)
    monkeypatch.setattr(graph_module.core, "served", served)
    monkeypatch.setattr(graph_module.tasks, "recent_observations", recent)
    monkeypatch.setattr(graph_module.sessions, "partition_of", lambda *args, **kwargs: "personal")

    await run_iteration(
        database,
        fake,
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        memory_settings=MemorySettings(),
        trace_id="trace_phase4_parallel",
    )

    assert semantic_calls == 1
    assert semantic_started.is_set() and core_started.is_set() and recent_started.is_set()
    _, messages = fake.structured_calls[-1]
    contents = [message["content"] for message in messages]
    assert "pinned fact" in contents[0]
    retrieval_index = next(
        index for index, content in enumerate(contents) if "retrieved fact" in content
    )
    observation_index = next(
        index for index, content in enumerate(contents) if "test_observation" in content
    )
    assert retrieval_index < observation_index


@pytest.mark.asyncio
async def test_parallel_context_failure_reraises_exact_error_before_step_spend(
    tmp_path, monkeypatch
):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(write_file_max_bytes=262144)
    gateway = ToolGateway(database, registry, workspace)
    task = _running_task(database)
    failure = RuntimeError("core retrieval failed")
    recent_settled = threading.Event()

    def fail_core(*args, **kwargs):
        del args, kwargs
        raise failure

    def recent(*args, **kwargs):
        del args, kwargs
        recent_settled.set()
        return []

    monkeypatch.setattr(graph_module.core, "served", fail_core)
    monkeypatch.setattr(graph_module.tasks, "recent_observations", recent)

    with pytest.raises(RuntimeError, match="core retrieval failed") as raised:
        await run_iteration(
            database,
            FakeLLM(),
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id="trace_phase4_failure",
        )

    assert raised.value is failure
    assert recent_settled.is_set()
    assert tasks.get(database, task.task_id).spent["steps"] == 0
