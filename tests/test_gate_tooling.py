"""Gate-measurement tooling: injection recording, review tally, gates block."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, Settings
from harness.eval.gates import (
    BLOCK_BEGIN,
    BLOCK_END,
    count_facts,
    render_block,
    secrets_sweep,
    splice,
)
from harness.eval.latency import summarize
from harness.eval.relevance import LabeledDistance, recommend_threshold
from harness.eval.review import load_judged_pairs, load_window, pending_reviews, tally
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import retrieval
from harness.memory.retrieval import ScoredMemory
from harness.store import db, events, memories, sessions


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write_memory(database, subject, value):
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
    ).memory


def test_commit_turn_records_injected_memory_ids(database):
    session = sessions.create(database)

    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="Which city do I live in?",
        assistant_content="New York City.",
        trace_id=new_id("trace"),
        injected_memory_ids=["mem_aaaaaaaa", "mem_bbbbbbbb"],
    )

    committed = [event for event in events.list_events(database) if event.type == "turn_committed"]
    assert committed[0].payload["injected_memory_ids"] == ["mem_aaaaaaaa", "mem_bbbbbbbb"]


def test_commit_turn_without_injection_omits_the_key(database):
    session = sessions.create(database)

    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="hello there",
        assistant_content="Hi!",
        trace_id=new_id("trace"),
    )

    committed = [event for event in events.list_events(database) if event.type == "turn_committed"]
    assert "injected_memory_ids" not in committed[0].payload


def test_chat_records_what_retrieval_injected(database, monkeypatch):
    memory = _write_memory(database, "profile.city", "Lives in Lisbon")

    async def fake_search(*_args, **_kwargs):
        return [ScoredMemory(memory, 1.0)]

    monkeypatch.setattr(retrieval, "search", fake_search)
    fake = FakeLLM(dimension=8)
    fake.add_chat("Which city is my home?", "Lisbon.")
    client = TestClient(
        create_app(
            settings=Settings(embeddings=EmbeddingSettings(dimension=8)),
            database=database,
            llm=fake,
        )
    )

    response = client.post("/chat", json={"session_id": None, "message": "Which city is my home?"})

    assert response.status_code == 200
    committed = [event for event in events.list_events(database) if event.type == "turn_committed"]
    assert committed[-1].payload["injected_memory_ids"] == [memory.memory_id]

    pending = pending_reviews(database, judged=set())
    assert len(pending) == 1
    event, user_content, memory_ids = pending[0]
    assert user_content == "Which city is my home?"
    assert memory_ids == [memory.memory_id]
    assert pending_reviews(database, judged={(event.event_id, memory.memory_id)}) == []


def test_judgment_tally_and_pair_loading(tmp_path):
    path = tmp_path / "judgments.jsonl"
    lines = [
        {"event_id": "evt_1", "memory_id": "mem_1", "verdict": "relevant"},
        {"event_id": "evt_1", "memory_id": "mem_2", "verdict": "irrelevant"},
        {"event_id": "evt_2", "memory_id": "mem_3", "verdict": "relevant"},
        {"event_id": "evt_2", "memory_id": "mem_4", "verdict": "skipped"},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")

    assert load_judged_pairs(path) == {
        ("evt_1", "mem_1"),
        ("evt_1", "mem_2"),
        ("evt_2", "mem_3"),
        ("evt_2", "mem_4"),
    }
    result = tally(path)
    assert result["judged"] == 3
    assert result["irrelevant_rate"] == pytest.approx(1 / 3)
    assert tally(tmp_path / "missing.jsonl")["judged"] == 0


def test_judgment_window_filters_old_verdicts_and_events(database, tmp_path):
    path = tmp_path / "judgments.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(line)
            for line in [
                {
                    "event_id": "evt_old",
                    "memory_id": "mem_old",
                    "judged_at": "2026-07-12T00:00:00Z",
                    "verdict": "irrelevant",
                },
                {
                    "event_id": "evt_new",
                    "memory_id": "mem_new",
                    "judged_at": "2026-07-13T00:00:01Z",
                    "verdict": "relevant",
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    window = tmp_path / "window.json"
    window.write_text('{"started_at":"2026-07-13T00:00:00Z"}\n', encoding="utf-8")

    assert load_window(window) == "2026-07-13T00:00:00Z"
    assert tally(path, since=load_window(window))["judged"] == 1


def test_relevance_threshold_requires_labeled_separation():
    separated = recommend_threshold(
        [
            LabeledDistance(0.2, "relevant"),
            LabeledDistance(0.3, "relevant"),
            LabeledDistance(0.9, "irrelevant"),
        ]
    )
    assert separated is not None
    assert separated["threshold"] == 0.3
    assert (
        recommend_threshold([LabeledDistance(0.1, "irrelevant"), LabeledDistance(0.2, "relevant")])
        is None
    )


def test_latency_summary_percentiles():
    times = [float(value) for value in range(1, 101)]  # 1..100

    result = summarize(times)

    assert result == {"n": 100, "p50": 50.5, "p95": 95.0, "max": 100.0}
    assert summarize([2.0]) == {"n": 1, "p50": 2.0, "p95": 2.0, "max": 2.0}


def test_secrets_sweep_covers_superseded_and_tombstoned_rows(database):
    first = _write_memory(database, "profile.city", "Lives in Boston")
    _write_memory(database, "profile.city", "Lives in Lisbon")  # supersedes first
    memories.delete(database, first.memory_id, trace_id=new_id("trace"))

    assert secrets_sweep(database) == 0
    assert len(memories.scan_text_fields(database)) == 2


def test_gates_block_splices_idempotently(tmp_path):
    block = render_block(
        corpus_count=3,
        golden=None,
        judgments={
            "relevant": 0,
            "irrelevant": 0,
            "skipped": 0,
            "judged": 0,
            "irrelevant_rate": 0.0,
        },
        secret_hits=0,
        latency=None,
    )
    assert block.startswith(BLOCK_BEGIN) and block.endswith(BLOCK_END)
    assert "Gate 1 (OPEN): corpus 3/50 facts; recall not yet measured" in block
    assert "Gate 3 (PASS): 0 secret-pattern hits" in block

    original = "# Gates\n\nhand-written narrative\n"
    once = splice(original, block)
    assert once.startswith(original)
    assert once.count(BLOCK_BEGIN) == 1

    twice = splice(once.replace("narrative", "narrative EDITED"), block)
    assert twice.count(BLOCK_BEGIN) == 1
    assert "narrative EDITED" in twice

    facts = tmp_path / "facts.jsonl"
    facts.write_text('{"a":1}\n\n{"b":2}\n', encoding="utf-8")
    assert count_facts(facts) == 2
    assert count_facts(tmp_path / "missing.jsonl") == 0


def test_gates_block_marks_passing_measurements():
    block = render_block(
        corpus_count=55,
        golden={"total": 55, "recalled": 52, "recall": 52 / 55, "generated_at": "t"},
        judgments={
            "relevant": 47,
            "irrelevant": 1,
            "skipped": 2,
            "judged": 48,
            "irrelevant_rate": 1 / 48,
        },
        secret_hits=1,
        latency={
            "simple": {"n": 50, "p50": 0.65, "p95": 1.35, "max": 3.09},
            "memory": {"n": 50, "p50": 0.52, "p95": 0.72, "max": 0.8},
        },
    )

    assert "Gate 1 (PASS)" in block
    assert "Gate 2 (PASS)" in block
    assert "Gate 3 (OPEN): 1 secret-pattern hits" in block
    assert "Gate 5 (PASS)" in block


def test_rebuild_vector_replaces_dimension_and_old_rows(database):
    memory = _write_memory(database, "profile.city", "Lives in Lisbon")
    assert memories.write_embedding(database, memory.memory_id, [0.0] * 8, dimension=8)

    db.rebuild_vector(database, 4)

    assert not memories.has_embedding(database, memory.memory_id)
    db.initialize_vector(database, 4)  # validates: new dimension in place
    with pytest.raises(ValueError, match="does not match"):
        db.initialize_vector(database, 8)
    assert memories.write_embedding(database, memory.memory_id, [0.0] * 4, dimension=4)
