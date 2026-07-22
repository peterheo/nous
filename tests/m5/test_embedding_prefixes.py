"""Amendment 2026-07-11: model task prefixes on embedding calls."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, JobSettings, MemorySettings, Settings
from harness.llm.fake import FakeLLM
from harness.memory.extraction import EXTRACTION_SCHEMA_NAME
from harness.memory.retrieval import search
from harness.store import db


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


@pytest.mark.asyncio
async def test_search_prefixes_queries_but_not_fts(database):
    fake = FakeLLM(dimension=8)

    await search(
        database,
        fake,
        queries=["where do I live"],
        settings=MemorySettings(),
        token_budget=800,
        query_prefix="search_query: ",
    )

    assert fake.embed_calls == ["search_query: where do I live"]


def test_worker_embed_job_prefixes_documents_and_chat_prefixes_queries(database):
    settings = Settings(
        embeddings=EmbeddingSettings(
            dimension=8,
            query_prefix="search_query: ",
            document_prefix="search_document: ",
        ),
        jobs=JobSettings(idle_seconds_before_p2=0),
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
    fake.add_chat("Where do I live?", "Lisbon.")
    app = create_app(settings=settings, database=database, llm=fake)
    client = TestClient(app)

    response = client.post("/chat", json={"session_id": None, "message": "I live in Lisbon"})
    assert response.status_code == 200
    assert asyncio.run(app.state.worker.run_once()) is True  # extract
    assert asyncio.run(app.state.worker.run_once()) is True  # embed

    probe = client.post("/chat", json={"session_id": None, "message": "Where do I live?"})
    assert probe.status_code == 200

    assert "search_document: The user lives in Lisbon" in fake.embed_calls
    assert any(call.startswith("search_query: ") for call in fake.embed_calls)
    # No embedding call ever sees raw unprefixed text in this configuration.
    assert all(
        call.startswith(("search_query: ", "search_document: ")) for call in fake.embed_calls
    )


def test_fts_query_drops_stopwords_and_short_tokens():
    from harness.memory.retrieval import _fts_query

    assert _fts_query("what is my job") == '"job"'
    assert _fts_query("Which city do I live in?") == '"city" OR "live"'
    assert _fts_query("what is my") == ""
    assert _fts_query("jasmine tea preference") == '"jasmine" OR "tea" OR "preference"'
