"""M33 acceptance: partition filtering across retrieval, context assembly, and core memory."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import (
    EmbeddingSettings,
    LifecycleSettings,
    MemorySettings,
    Settings,
    WorkspaceSettings,
)
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import consolidate, retrieval
from harness.store import core, db, memories, sessions

ENABLED = LifecycleSettings(enabled=True)


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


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


async def _embed(database, fake, memory):
    embedding = await fake.embed(memory.value)
    memories.write_embedding(database, memory.memory_id, embedding, dimension=8)


async def test_search_returns_only_the_active_partition(database):
    fake = FakeLLM(dimension=8)
    personal = _write(database, "profile.gym", "swims at the Y on Sundays")
    work = _write(database, "project.atlas", "swims through the Atlas backlog", partition="work")
    await _embed(database, fake, personal)
    await _embed(database, fake, work)

    async def ids(partition):
        found = await retrieval.search(
            database,
            fake,
            queries=["swims"],
            settings=MemorySettings(),
            token_budget=800,
            partition=partition,
        )
        return {item.memory.memory_id for item in found}

    assert await ids("personal") == {personal.memory_id}
    assert await ids("work") == {work.memory_id}
    # The default is the conservative partition, not "everything".
    found = await retrieval.search(
        database, fake, queries=["swims"], settings=MemorySettings(), token_budget=800
    )
    assert {item.memory.memory_id for item in found} == {personal.memory_id}


def test_select_injected_drops_other_partitions(database):
    work = _write(database, "project.atlas", "the Atlas migration ships in May", partition="work")
    scored = [retrieval.ScoredMemory(work, 1.0)]
    assert retrieval.select_injected(scored, token_budget=800, max_injected=8) == []
    assert (
        retrieval.select_injected(scored, token_budget=800, max_injected=8, partition="work")
        == scored
    )


def test_core_eligibility_is_partitioned(database):
    personal = _write(database, "profile.city", "lives in Falls Church")
    work = _write(database, "project.atlas", "leads the Atlas migration", partition="work")

    personal_ids = {row.memory_id for row in memories.list_core_eligible(database)}
    work_ids = {row.memory_id for row in memories.list_core_eligible(database, partition="work")}
    assert personal_ids == {personal.memory_id}
    assert work_ids == {work.memory_id}


async def test_core_memory_blocks_are_partitioned(database):
    _write(database, "profile.city", "lives in Falls Church")
    _write(database, "project.atlas", "leads the Atlas migration", partition="work")
    fake = FakeLLM(dimension=8)
    fake.add_chat("Falls Church", "- lives in Falls Church")
    fake.add_chat("Atlas", "- leads the Atlas migration")

    personal_block = await consolidate.run(
        database,
        fake,
        token_budget=1500,
        large_diff_fraction=0.5,
        trace_id=new_id("trace"),
        lifecycle=ENABLED,
    )
    work_block = await consolidate.run(
        database,
        fake,
        token_budget=1500,
        large_diff_fraction=0.5,
        trace_id=new_id("trace"),
        lifecycle=ENABLED,
        partition="work",
    )

    assert "Atlas" not in personal_block.content
    assert "Falls Church" not in work_block.content
    assert core.served(database).content == personal_block.content
    assert core.served(database, partition="work").content == work_block.content


def test_chat_injects_only_the_session_partition(tmp_path, database):
    """End to end: nothing from the other partition reaches the model."""
    fake = FakeLLM(dimension=8)
    fake.add_chat("migration", "Here is what I know.")
    _write(database, "profile.migration", "migration of the family photos is done")
    _write(database, "project.atlas", "the Atlas migration ships in May", partition="work")
    core.write(
        database,
        content="- personal core line",
        diff=None,
        created_by="user",
        pending_review=False,
        trace_id=new_id("trace"),
    )
    core.write(
        database,
        content="- work core line",
        diff=None,
        created_by="user",
        pending_review=False,
        trace_id=new_id("trace"),
        partition="work",
    )
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        lifecycle=ENABLED,
    )
    app = create_app(settings=settings, database=database, llm=fake)
    with TestClient(app) as client:
        message = "What is happening with the migration?"
        response = client.post("/chat", json={"session_id": None, "message": message})
        assert response.status_code == 200
        text = "\n".join(sent["content"] for sent in fake.chat_calls[-1])
        assert "personal core line" in text
        assert "family photos" in text
        assert "work core line" not in text
        assert "Atlas migration" not in text

        session_id = response.json()["session_id"]
        assert (
            client.post(f"/session/{session_id}/partition", json={"partition": "work"}).status_code
            == 200
        )
        client.post("/chat", json={"session_id": session_id, "message": message})
        text = "\n".join(sent["content"] for sent in fake.chat_calls[-1])
        assert "work core line" in text
        assert "Atlas migration" in text
        assert "personal core line" not in text
        assert "family photos" not in text


def test_sessions_default_to_the_personal_partition(database):
    session = sessions.create(database)
    assert session.partition == "personal"
    assert sessions.partition_of(database, session.session_id) == "personal"
    assert sessions.partition_of(database, None) == "personal"
