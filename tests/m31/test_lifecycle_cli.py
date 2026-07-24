"""M31 acceptance: operator CLI/API surface for stale queries, reversal, and the report."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.lifecycle import execute
from harness.config import EmbeddingSettings, LifecycleSettings, Settings, WorkspaceSettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import lifecycle
from harness.store import db, memories

PAST = "2026-07-01T00:00:00Z"
NOW = "2026-07-24T12:00:00Z"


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


def _write(database, subject, value, *, lifecycle_valid_until=None, validity_class="durable"):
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
        validity_class=validity_class,
        lifecycle_valid_until=lifecycle_valid_until,
    )
    assert result.memory is not None
    return result.memory


def test_stale_list_report_and_reversal_round_trip(database, client):
    stale = _write(
        database,
        "plan.sublet",
        "subletting the apartment",
        lifecycle_valid_until=PAST,
        validity_class="volatile",
    )
    _write(database, "profile.city", "lives in Falls Church")
    lifecycle.sweep(database, trace_id=new_id("trace"), now=NOW)

    # Default memory listing excludes the stale row.
    default_ids = {row["memory_id"] for row in client.get("/memory").json()}
    assert stale.memory_id not in default_ids

    # Explicit operator query surfaces it, with its lifecycle fields.
    listed = execute(["stale-list"], client=client)
    assert [row["memory_id"] for row in listed] == [stale.memory_id]
    assert listed[0]["lifecycle_status"] == "stale"
    assert listed[0]["validity_class"] == "volatile"

    report = execute(["report"], client=client)
    assert report["counts"]["volatile"]["stale"] == 1

    restored = execute(["set-status", stale.memory_id, "active"], client=client)
    assert restored["lifecycle_status"] == "active"
    default_ids = {row["memory_id"] for row in client.get("/memory").json()}
    assert stale.memory_id in default_ids

    archived = execute(["set-status", stale.memory_id, "archived"], client=client)
    assert archived["lifecycle_status"] == "archived"
    default_ids = {row["memory_id"] for row in client.get("/memory").json()}
    assert stale.memory_id not in default_ids


def test_api_rejects_unknown_status_and_missing_memory(database, client):
    memory = _write(database, "profile.city", "lives in Falls Church")
    assert (
        client.post(f"/memory/{memory.memory_id}/lifecycle", json={"status": "deleted"})
    ).status_code == 422
    assert (
        client.post("/memory/mem_missing1/lifecycle", json={"status": "stale"})
    ).status_code == 404
    assert client.get("/memory", params={"lifecycle": "bogus"}).status_code == 422
