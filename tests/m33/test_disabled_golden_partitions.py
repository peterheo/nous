"""M33 acceptance: with the master switch off, partitions change nothing."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, LifecycleSettings, MemorySettings, Settings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import consolidate, retrieval
from harness.store import core, db, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write(database, subject, value):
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
    )
    assert result.memory is not None
    return result.memory


def test_shipped_rows_carry_only_default_partitions(database):
    memory = _write(database, "profile.city", "lives in Falls Church")
    session = sessions.create(database)
    assert memory.partition == "personal"
    assert session.partition == "personal"
    assert LifecycleSettings().partition_default == "personal"


async def test_retrieval_is_unchanged_by_the_partition_filter(database):
    """Every shipped row is in the default partition, so the filter is inert."""
    fake = FakeLLM(dimension=8)
    for subject, value in (
        ("profile.city", "lives in Falls Church"),
        ("profile.gym", "swims at the Y on Sundays"),
        ("project.atlas", "leads the Atlas migration"),
    ):
        memory = _write(database, subject, value)
        embedding = await fake.embed(memory.value)
        memories.write_embedding(database, memory.memory_id, embedding, dimension=8)

    baseline = await retrieval.search(
        database, fake, queries=["Falls Church"], settings=MemorySettings(), token_budget=800
    )
    explicit = await retrieval.search(
        database,
        fake,
        queries=["Falls Church"],
        settings=MemorySettings(),
        token_budget=800,
        partition="personal",
    )
    assert [item.memory.memory_id for item in explicit] == [
        item.memory.memory_id for item in baseline
    ]
    assert baseline


async def test_consolidation_and_core_serving_are_unchanged(database):
    _write(database, "profile.city", "lives in Falls Church")
    fake = FakeLLM(dimension=8)
    fake.add_chat("Falls Church", "- lives in Falls Church")

    built = await consolidate.run(
        database,
        fake,
        token_budget=1500,
        large_diff_fraction=0.5,
        trace_id=new_id("trace"),
    )
    assert core.served(database).content == built.content
    assert core.served(database).version == built.version


def test_chat_never_asks_for_a_partition_while_disabled(tmp_path, database):
    fake = FakeLLM(dimension=8)
    fake.add_chat("", "Understood.")
    settings = Settings(embeddings=EmbeddingSettings(dimension=8))
    assert settings.lifecycle.enabled is False
    with TestClient(create_app(settings=settings, database=database, llm=fake)) as client:
        response = client.post("/chat", json={"session_id": None, "message": "Hello there friend"})
        assert response.status_code == 200
        session_id = response.json()["session_id"]
    assert sessions.partition_of(database, session_id) == "personal"
    # Nothing in the assembled context mentions partitions.
    text = "\n".join(sent["content"] for sent in fake.chat_calls[-1])
    assert "partition" not in text.lower()
