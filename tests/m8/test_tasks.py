from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import AgentSettings, Settings
from harness.llm.fake import FakeLLM
from harness.store import db, events, tasks


@pytest.fixture
def database(tmp_path):
    value = db.Database(tmp_path / "harness.db")
    db.initialize(value)
    return value


def test_task_lifecycle_snapshots_budgets_and_rejects_illegal_transition(database):
    budget = AgentSettings().budget_snapshot()
    assert budget == {
        "max_steps": 20,
        "max_tool_calls": 30,
        "max_consecutive_failures": 3,
        "max_plan_revisions": 3,
        "task_deadline_s": 1800,
        "max_output_tokens_plan": 900,
        "max_output_tokens_decision": 400,
        "max_output_tokens_finish": 2048,
        "checkpoint_every_read_steps": 5,
        "write_file_max_bytes": 262144,
    }
    task = tasks.create(database, goal="Inspect notes", budgets=budget, trace_id="trace_deadbeef")
    changed = {**budget, "max_steps": 999}
    planning = tasks.transition(database, task.task_id, "planning", trace_id="trace_deadbeef")

    assert planning.version == 1
    assert planning.budgets["max_steps"] == 20
    assert changed["max_steps"] == 999
    with pytest.raises(tasks.IllegalTransition):
        tasks.transition(database, task.task_id, "completed", trace_id="trace_deadbeef")
    assert [event.type for event in events.list_events(database)][:2] == [
        "task_created",
        "task_transition",
    ]


def test_agent_disabled_returns_403(database):
    settings = Settings()
    client = TestClient(create_app(settings=settings, database=database, llm=FakeLLM()))
    response = client.post("/task", json={"goal": "Do something"})
    assert response.status_code == 403


def test_task_api_create_get_list_cancel(database):
    settings = Settings(agent=AgentSettings(enabled=True))
    client = TestClient(create_app(settings=settings, database=database, llm=FakeLLM()))
    created = client.post("/task", json={"goal": "Inspect notes"})
    task_id = created.json()["task_id"]

    assert created.status_code == 200
    assert client.get(f"/task/{task_id}").json()["task"]["status"] == "queued"
    assert len(client.get("/tasks", params={"status": "queued"}).json()) == 1
    assert client.post(f"/task/{task_id}/cancel").json()["status"] == "cancelled"


def test_task_session_and_memory_retrieval_status_are_exposed(database):
    settings = Settings(agent=AgentSettings(enabled=True))
    client = TestClient(create_app(settings=settings, database=database, llm=FakeLLM()))
    session_response = client.post("/task-session")
    session_id = session_response.json()["session_id"]
    created = client.post(
        "/task", json={"goal": "Recall my location", "session_id": session_id}
    ).json()
    tasks.record_event(
        database,
        created["task_id"],
        trace_id="trace_memory",
        event_type="memory_retrieval_completed",
        payload={
            "candidate_memory_ids": ["mem_candidate"],
            "admitted_memory_ids": [],
            "rejected_memory_ids": ["mem_candidate"],
        },
    )

    detail = client.get(f"/task/{created['task_id']}").json()

    assert session_response.status_code == 200
    assert created["session_id"] == session_id
    assert detail["memory_retrieval"] == {
        "status": "completed",
        "candidate_memory_ids": ["mem_candidate"],
        "admitted_memory_ids": [],
        "rejected_memory_ids": ["mem_candidate"],
    }

    tasks.record_event(
        database,
        created["task_id"],
        trace_id="trace_memory",
        event_type="memory_retrieval_completed",
        payload={
            "candidate_memory_ids": ["mem_candidate"],
            "admitted_memory_ids": ["mem_candidate"],
            "rejected_memory_ids": [],
            "degraded_reason": "judge_timeout",
        },
    )
    degraded = client.get(f"/task/{created['task_id']}").json()["memory_retrieval"]
    assert degraded["status"] == "degraded"
    assert degraded["reason"] == "judge_timeout"
