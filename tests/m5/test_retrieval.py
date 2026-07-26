from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import (
    EmbeddingSettings,
    JobSettings,
    MemorySettings,
    Settings,
)
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import retrieval
from harness.memory.extraction import EXTRACTION_SCHEMA_NAME
from harness.memory.retrieval import (
    RELEVANCE_SCHEMA_NAME,
    ScoredMemory,
    fuse_rankings,
    judge_relevance,
    search,
    select_injected,
)
from harness.store import db, events, memories


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _memory(
    database,
    *,
    subject: str,
    value: str,
    source_type: str = "user_statement",
):
    result = memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        memory_type="semantic",
        source_type=source_type,
        confidence="explicit" if source_type == "user_statement" else "inferred",
        source_span=value,
        source_event_id=None,
        trace_id=new_id("trace"),
        session_id=None,
    )
    return result.memory


def test_rrf_order_matches_hand_computed_fixture(database):
    first = _memory(database, subject="a", value="alpha")
    second = _memory(database, subject="b", value="beta")
    third = _memory(database, subject="c", value="gamma")

    fused = fuse_rankings(
        [[first, second, third], [second, third, first]],
        rrf_k=60,
    )

    assert [item.memory.memory_id for item in fused] == [
        second.memory_id,
        first.memory_id,
        third.memory_id,
    ]
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert fused[1].score == pytest.approx(1 / 61 + 1 / 63)
    assert fused[2].score == pytest.approx(1 / 63 + 1 / 62)


def test_rrf_tie_breaks_by_source_trust_then_recency(database):
    assistant = _memory(
        database,
        subject="assistant",
        value="assistant claim",
        source_type="assistant_claim",
    )
    user = _memory(database, subject="user", value="user statement")

    fused = fuse_rankings([[assistant, user], [user, assistant]], rrf_k=60)

    assert fused[0].score == fused[1].score
    assert [item.memory.memory_id for item in fused] == [user.memory_id, assistant.memory_id]


def test_filters_and_per_subject_dedup_keep_only_best_current_row(database):
    base = _memory(database, subject="project", value="current")
    other = _memory(database, subject="other", value="other")
    duplicate_lower = replace(base, memory_id="mem_00000001", value="lower")
    tombstoned = replace(
        base,
        memory_id="mem_00000002",
        subject_key="deleted",
        tombstoned=True,
    )
    superseded = replace(
        base,
        memory_id="mem_00000003",
        subject_key="old",
        valid_until="2026-01-01T00:00:00Z",
    )
    sensitive = replace(
        base,
        memory_id="mem_00000004",
        subject_key="secret",
        sensitivity="secret",
    )

    selected = select_injected(
        [
            ScoredMemory(tombstoned, 1.0),
            ScoredMemory(superseded, 0.9),
            ScoredMemory(sensitive, 0.8),
            ScoredMemory(base, 0.7),
            ScoredMemory(duplicate_lower, 0.6),
            ScoredMemory(other, 0.5),
        ],
        token_budget=100,
        max_injected=8,
    )

    assert [item.memory.memory_id for item in selected] == [base.memory_id, other.memory_id]


@pytest.mark.asyncio
async def test_zero_result_query_returns_empty_without_padding(database):
    fake = FakeLLM(dimension=8)

    result = await search(
        database,
        fake,
        queries=["nothing is stored"],
        settings=MemorySettings(),
        token_budget=800,
    )

    assert result == []


def test_select_injected_skips_oversized_candidate_and_keeps_later_fit(database):
    oversized = _memory(database, subject="large", value="x" * 2_000)
    fitting = _memory(database, subject="small", value="fits")

    selected = select_injected(
        [ScoredMemory(oversized, 1.0), ScoredMemory(fitting, 0.9)],
        token_budget=10,
        max_injected=8,
    )

    assert [item.memory.memory_id for item in selected] == [fitting.memory_id]


@pytest.mark.asyncio
async def test_vector_distance_floor_rejects_unrelated_nearest_neighbor(database):
    near = _memory(database, subject="near", value="near fact")
    far = _memory(database, subject="far", value="far fact")
    memories.write_embedding(database, near.memory_id, [1.0] + [0.0] * 7, dimension=8)
    memories.write_embedding(database, far.memory_id, [0.0, 1.0] + [0.0] * 6, dimension=8)

    fake = FakeLLM(dimension=8)

    async def query_embedding(_text):
        return [1.0] + [0.0] * 7

    fake.embed = query_embedding
    result = await search(
        database,
        fake,
        queries=["fact"],
        settings=MemorySettings(max_vector_distance=0.5),
        token_budget=800,
    )

    assert [item.memory.memory_id for item in result] == [near.memory_id]


@pytest.mark.asyncio
async def test_vector_distance_floor_preserves_lexical_only_match(database):
    lexical = _memory(database, subject="quasar", value="quasar catalog")
    vector = _memory(database, subject="near", value="near fact")
    memories.write_embedding(database, lexical.memory_id, [0.0, 1.0] + [0.0] * 6, dimension=8)
    memories.write_embedding(database, vector.memory_id, [1.0] + [0.0] * 7, dimension=8)
    fake = FakeLLM(dimension=8)

    async def query_embedding(_text):
        return [1.0] + [0.0] * 7

    fake.embed = query_embedding
    result = await search(
        database,
        fake,
        queries=["quasar"],
        settings=MemorySettings(
            max_vector_distance=0.5,
            retrieval_k_lexical=8,
            retrieval_k_vector=1,
        ),
        token_budget=800,
    )

    assert lexical.memory_id in [item.memory.memory_id for item in result]


@pytest.mark.asyncio
async def test_relevance_judge_preserves_fused_order_and_allows_empty(database):
    first = _memory(database, subject="first", value="first fact")
    second = _memory(database, subject="second", value="second fact")
    candidates = [ScoredMemory(first, 1.0), ScoredMemory(second, 0.9)]
    fake = FakeLLM(dimension=8)
    fake.add_structured(RELEVANCE_SCHEMA_NAME, {"relevant_memory_ids": [second.memory_id]})

    selected = await judge_relevance(fake, queries=["What matters?"], candidates=candidates)

    assert [item.memory.memory_id for item in selected] == [second.memory_id]
    schema_name, messages = fake.structured_calls[-1]
    assert schema_name == RELEVANCE_SCHEMA_NAME
    assert "An empty list is correct" in messages[0]["content"]


def test_zero_result_chat_injects_no_memory_block(database):
    fake = FakeLLM(dimension=8)
    fake.add_chat("Tell me my birthday", "I do not have that memory.")
    settings = Settings(embeddings=EmbeddingSettings(dimension=8))
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    response = client.post("/chat", json={"session_id": None, "message": "Tell me my birthday"})

    assert response.status_code == 200
    assert not any(
        message["content"].startswith("[RETRIEVED MEMORY") for message in fake.chat_calls[-1]
    )


@pytest.mark.parametrize(
    ("failure", "reason"),
    [(RuntimeError("broken index"), "error"), (TimeoutError(), "timeout")],
)
def test_retrieval_failure_degrades_without_failing_chat(database, monkeypatch, failure, reason):
    async def fail_search(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(retrieval, "search", fail_search)
    fake = FakeLLM(dimension=8)
    fake.add_chat("Recall my timezone please", "Memory is temporarily unavailable.")
    settings = Settings(embeddings=EmbeddingSettings(dimension=8))
    client = TestClient(create_app(settings=settings, database=database, llm=fake))

    response = client.post(
        "/chat", json={"session_id": None, "message": "Recall my timezone please"}
    )

    assert response.status_code == 200
    degraded = [
        event for event in events.list_events(database) if event.type == "degraded_retrieval"
    ]
    assert len(degraded) == 1
    assert degraded[0].payload == {"reason": reason}
    assert not any(
        message["content"].startswith("[RETRIEVED MEMORY") for message in fake.chat_calls[-1]
    )


def test_fact_from_session_a_is_injected_for_paraphrased_probe_in_session_b(database):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        jobs=JobSettings(idle_seconds_before_p2=0),
        memory=MemorySettings(
            retrieval_k_lexical=20,
            retrieval_k_vector=20,
            rrf_k=60,
            max_injected=8,
        ),
    )
    fake = FakeLLM(dimension=8)
    fake.add_chat("I live in Lisbon", "Noted.")
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "profile.home_city",
                    "value": "The user lives in Lisbon",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "I live in Lisbon",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                }
            ]
        },
    )
    fake.add_chat("Which city is my home?", "Your home city is Lisbon.")
    app = create_app(settings=settings, database=database, llm=fake)
    client = TestClient(app)

    first = client.post("/chat", json={"session_id": None, "message": "I live in Lisbon"})
    assert first.status_code == 200
    assert asyncio.run(app.state.worker.run_once()) is True  # extract
    assert asyncio.run(app.state.worker.run_once()) is True  # embed

    probe = client.post(
        "/chat",
        json={"session_id": None, "message": "Which city is my home?"},
    )

    assert probe.status_code == 200
    assert probe.json()["session_id"] != first.json()["session_id"]
    assert probe.json()["response"] == "Your home city is Lisbon."
    probe_messages = fake.chat_calls[-1]
    retrieved = [
        message["content"]
        for message in probe_messages
        if message["content"].startswith("[RETRIEVED MEMORY")
    ]
    assert len(retrieved) == 1
    assert "The user lives in Lisbon" in retrieved[0]


def _seeded_judge_app(database, memory_settings):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        jobs=JobSettings(idle_seconds_before_p2=0),
        memory=memory_settings,
    )
    fake = FakeLLM(dimension=8)
    fake.add_chat("I live in Lisbon", "Noted.")
    fake.add_structured(
        EXTRACTION_SCHEMA_NAME,
        {
            "memories": [
                {
                    "subject_key": "profile.home_city",
                    "value": "The user lives in Lisbon",
                    "type": "semantic",
                    "confidence": "explicit",
                    "source_span": "I live in Lisbon",
                    "evidence_kind": "statement",
                    "sensitivity": "personal",
                }
            ]
        },
    )
    fake.add_chat("Which city is my home?", "Your home city is Lisbon.")
    app = create_app(settings=settings, database=database, llm=fake)
    client = TestClient(app)
    assert (
        client.post("/chat", json={"session_id": None, "message": "I live in Lisbon"}).status_code
        == 200
    )
    assert asyncio.run(app.state.worker.run_once()) is True  # extract
    assert asyncio.run(app.state.worker.run_once()) is True  # embed
    return client, fake


def test_judge_timeout_fails_open_with_pre_judge_candidates(database, monkeypatch):
    # The judge is a generation call and runs OUTSIDE the 2 s deterministic
    # retrieval deadline; when it times out the budgeted pre-judge candidates
    # inject unjudged. Silently answering without memory is the worse failure:
    # in-deadline judging made broad questions time out and inject nothing.
    client, fake = _seeded_judge_app(database, MemorySettings(relevance_judge_enabled=True))

    async def timed_out_judge(*_args, **_kwargs):
        raise TimeoutError

    monkeypatch.setattr(retrieval, "judge_relevance", timed_out_judge)

    probe = client.post("/chat", json={"session_id": None, "message": "Which city is my home?"})

    assert probe.status_code == 200
    retrieved = [
        message["content"]
        for message in fake.chat_calls[-1]
        if message["content"].startswith("[RETRIEVED MEMORY")
    ]
    assert len(retrieved) == 1
    assert "The user lives in Lisbon" in retrieved[0]
    degraded = [
        event for event in events.list_events(database) if event.type == "degraded_retrieval"
    ]
    assert [event.payload for event in degraded] == [{"reason": "judge_timeout"}]


def test_judge_empty_admission_injects_nothing_without_degrading(database):
    client, fake = _seeded_judge_app(database, MemorySettings(relevance_judge_enabled=True))
    fake.add_structured(RELEVANCE_SCHEMA_NAME, {"relevant_memory_ids": []})

    probe = client.post("/chat", json={"session_id": None, "message": "Which city is my home?"})

    assert probe.status_code == 200
    assert not any(
        message["content"].startswith("[RETRIEVED MEMORY") for message in fake.chat_calls[-1]
    )
    assert not any(event.type == "degraded_retrieval" for event in events.list_events(database))
