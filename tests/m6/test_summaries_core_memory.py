from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, Settings
from harness.ids import new_id
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.fake import FakeLLM
from harness.memory import consolidate, summarize
from harness.store import core, db, events, jobs, memories, sessions, summaries


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _commit(database, session, user, assistant):
    return sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=sessions.get(database, session.session_id).version,
        user_content=user,
        assistant_content=assistant,
        trace_id=new_id("trace"),
    )


def _write_memory(database, subject, value, *, pinned=False):
    return memories.write_candidate(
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
        pinned_by_user=pinned,
    ).memory


@pytest.mark.asyncio
async def test_window_roll_writes_cumulative_summary_without_deleting_turns(database):
    session = sessions.create(database)
    _commit(database, session, "first user detail" * 4, "first answer" * 4)
    _commit(database, session, "second user detail" * 4, "second answer" * 4)
    before = sessions.list_turns(database, session.session_id)
    fake = FakeLLM(dimension=8)
    fake.add_chat("first user detail", "Durable cumulative summary")

    written = await summarize.run(
        database,
        fake,
        session_id=session.session_id,
        recent_budget=12,
        trace_id=new_id("trace"),
    )

    assert written is not None
    assert written.content == "Durable cumulative summary"
    assert written.covers_seq_start == 1
    assert summaries.latest(database, session.session_id) == written
    assert sessions.list_turns(database, session.session_id) == before


@pytest.mark.asyncio
async def test_small_diff_applies_and_large_diff_keeps_old_version_served(database):
    original = "\n".join(f"line {number}" for number in range(10))
    core.user_edit(database, original, trace_id=new_id("trace"))
    _write_memory(database, "profile.city", "Lives in Lisbon")

    small_fake = FakeLLM(dimension=8)
    small_fake.add_chat("CURRENT MEMORIES", original + "\nline 10")
    small = await consolidate.run(
        database,
        small_fake,
        token_budget=1500,
        large_diff_fraction=0.30,
        trace_id=new_id("trace"),
    )
    assert small.pending_review is False
    assert core.served(database).version == small.version

    large_fake = FakeLLM(dimension=8)
    large_fake.add_chat("CURRENT MEMORIES", "entirely\ndifferent\ncore")
    large = await consolidate.run(
        database,
        large_fake,
        token_budget=1500,
        large_diff_fraction=0.30,
        trace_id=new_id("trace"),
    )
    assert large.pending_review is True
    assert core.pending(database).version == large.version
    assert core.served(database).version == small.version

    approved = core.approve(database, trace_id=new_id("trace"))
    assert approved.version == large.version
    assert core.served(database).version == large.version


@pytest.mark.asyncio
async def test_pinned_memory_is_carried_verbatim(database):
    pinned = _write_memory(database, "preference.units", "Always use metric", pinned=True)
    fake = FakeLLM(dimension=8)
    fake.add_chat("CURRENT MEMORIES", "Generated digest without the pinned line")

    result = await consolidate.run(
        database,
        fake,
        token_budget=100,
        large_diff_fraction=0.30,
        trace_id=new_id("trace"),
    )

    assert pinned.value in result.content.splitlines()


def test_user_core_edit_creates_user_version(database):
    value = core.user_edit(database, "User-authored core", trace_id=new_id("trace"))

    assert value.version == 1
    assert value.created_by == "user"
    assert value.pending_review is False
    assert core.served(database) == value


@pytest.mark.asyncio
async def test_deletion_is_atomic_and_survives_consolidation(database):
    memory = _write_memory(database, "profile.city", "Lives in Boston")
    memories.write_embedding(database, memory.memory_id, [0.0] * 8, dimension=8)

    def crash(_connection: sqlite3.Connection) -> None:
        raise RuntimeError("injected deletion crash")

    with pytest.raises(RuntimeError, match="injected deletion crash"):
        memories.delete(
            database,
            memory.memory_id,
            trace_id=new_id("trace"),
            after_record_update=crash,
        )
    assert memories.get(database, memory.memory_id).value == "Lives in Boston"
    assert memories.has_embedding(database, memory.memory_id)
    assert memories.search_fts(database, "Boston") == [memory.memory_id]

    memories.delete(database, memory.memory_id, trace_id=new_id("trace"))
    deleted = memories.get(database, memory.memory_id)
    assert deleted.value == ""
    assert deleted.source_span is None
    assert deleted.tombstoned is True
    assert memories.tombstone_exists(database, "profile.city", "Lives in Boston")
    assert not memories.has_embedding(database, memory.memory_id)
    assert memories.search_fts(database, "Boston") == []
    assert (
        len([event for event in events.list_events(database) if event.type == "memory_deleted"])
        == 1
    )

    fake = FakeLLM(dimension=8)
    fake.add_chat("CURRENT MEMORIES", "No deleted facts")
    consolidated = await consolidate.run(
        database,
        fake,
        token_budget=100,
        large_diff_fraction=0.30,
        trace_id=new_id("trace"),
    )
    assert "Boston" not in fake.chat_calls[-1][-1]["content"]
    assert "Boston" not in consolidated.content


def test_memory_and_core_http_management(database):
    fake = FakeLLM(dimension=8)
    settings = Settings(embeddings=EmbeddingSettings(dimension=8))
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    created = client.post(
        "/memory",
        json={"subject_key": "preference.theme", "value": "Dark mode"},
    )
    assert created.status_code == 200
    memory_id = created.json()["memory_id"]
    assert client.get("/memory", params={"q": "Dark"}).json()[0]["memory_id"] == memory_id

    edited = client.patch(
        f"/memory/{memory_id}",
        json={"value": "Light mode", "pinned_by_user": True},
    )
    assert edited.status_code == 200
    assert edited.json()["pinned_by_user"] is True

    core_edit = client.put("/core-memory", json={"content": "User core"})
    assert core_edit.status_code == 200
    assert core_edit.json()["created_by"] == "user"
    assert client.get("/core-memory").json()["content"] == "User core"

    assert client.delete(f"/memory/{edited.json()['memory_id']}").status_code == 204
    assert client.get("/memory").json() == []


@pytest.mark.asyncio
async def test_worker_schedules_due_summary_and_consolidation(database):
    first = sessions.create(database)
    _commit(database, first, "overflow detail" * 8, "answer" * 8)
    sessions.create(database)
    sessions.create(database)
    for job in jobs.list_all(database):
        jobs.complete(database, job.job_id)

    fake = FakeLLM(dimension=8)
    fake.add_chat("overflow detail", "Scheduled summary")
    fake.add_chat("CURRENT MEMORIES", "Scheduled core")
    worker = Worker(
        database,
        fake,
        activity=ActivityTracker(),
        idle_seconds=0,
        max_attempts=2,
        embedding_dimension=8,
        recent_turn_budget=5,
        consolidation_trigger_sessions=3,
        core_memory_budget=100,
        large_diff_fraction=0.30,
    )

    assert await worker.run_once() is True
    assert summaries.latest(database, first.session_id).content == "Scheduled summary"
    assert await worker.run_once() is True
    assert core.served(database).content == "Scheduled core"
