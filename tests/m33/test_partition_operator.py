"""M33 acceptance: operator-only partition assignment, with audit events."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.lifecycle import execute
from harness.config import EmbeddingSettings, LifecycleSettings, Settings, WorkspaceSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.store import db, events, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


@pytest.fixture
def client(tmp_path, database):
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        lifecycle=LifecycleSettings(enabled=True),
    )
    with TestClient(create_app(settings=settings, database=database, llm=FakeLLM())) as client:
        yield client


def _write(database, subject, value, *, partition="personal"):
    result = memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span=value,
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
        partition=partition,
    )
    assert result.memory is not None
    return result.memory


def _event_types(database):
    return [event.type for event in events.list_events(database)]


def test_operator_cli_reassigns_a_memory_with_an_audit_event(database, client):
    memory = _write(database, "project.atlas", "leads the Atlas migration")

    reassigned = execute(["set-partition", memory.memory_id, "work"], client=client)
    assert reassigned["partition"] == "work"
    assert memories.get(database, memory.memory_id).partition == "work"

    audit = [
        event for event in events.list_events(database) if event.type == "memory_partition_set"
    ]
    assert len(audit) == 1
    assert audit[0].payload == {
        "memory_id": memory.memory_id,
        "partition": "work",
        "previous_partition": "personal",
    }
    # Shape only: the payload never carries memory content.
    assert "Atlas" not in str(audit[0].payload)

    # And back again — misassignment is corrected by operator CLI only.
    assert (
        execute(["set-partition", memory.memory_id, "personal"], client=client)["partition"]
        == "personal"
    )


def test_operator_cli_sets_the_session_partition_with_an_audit_event(database, client):
    session = sessions.create(database)

    result = execute(["session-partition", session.session_id, "work"], client=client)
    assert result["partition"] == "work"
    assert sessions.partition_of(database, session.session_id) == "work"
    assert "session_partition_set" in _event_types(database)


def test_cross_partition_listing_requires_the_operator_surface(database, client):
    personal = _write(database, "profile.city", "lives in Falls Church")
    work = _write(database, "project.atlas", "leads the Atlas migration", partition="work")

    listed = {row["memory_id"] for row in client.get("/memory").json()}
    assert listed == {personal.memory_id, work.memory_id}

    work_only = {
        row["memory_id"] for row in client.get("/memory", params={"partition": "work"}).json()
    }
    assert work_only == {work.memory_id}
    assert client.get("/memory", params={"partition": "secret"}).status_code == 422


def test_partition_surfaces_reject_a_tool_execution_context(database, client):
    memory = _write(database, "project.atlas", "leads the Atlas migration")
    session = sessions.create(database)
    headers = {"x-nous-tool-execution": "task_1"}

    assert (
        client.post(
            f"/memory/{memory.memory_id}/partition", json={"partition": "work"}, headers=headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/session/{session.session_id}/partition",
            json={"partition": "work"},
            headers=headers,
        ).status_code
        == 403
    )
    assert memories.get(database, memory.memory_id).partition == "personal"
    assert sessions.partition_of(database, session.session_id) == "personal"


def test_partition_surfaces_validate_their_input(database, client):
    memory = _write(database, "profile.city", "lives in Falls Church")
    session = sessions.create(database)
    assert (
        client.post(f"/memory/{memory.memory_id}/partition", json={"partition": "secret"})
    ).status_code == 422
    assert (
        client.post("/memory/mem_missing1/partition", json={"partition": "work"})
    ).status_code == 404
    assert (
        client.post(f"/session/{session.session_id}/partition", json={"partition": "secret"})
    ).status_code == 422
    assert (
        client.post("/session/ses_missing1/partition", json={"partition": "work"})
    ).status_code == 404
