"""M32 acceptance: staleness-aware ranking, switch-gated, trust-preserving."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from harness.config import LifecycleSettings, MemorySettings
from harness.ids import new_id
from harness.llm.fake import FakeLLM
from harness.memory import retrieval
from harness.memory.lifecycle import staleness_factor
from harness.store import db, memories

NOW = datetime(2026, 7, 24, 12, 0, 0, tzinfo=UTC)
ENABLED = LifecycleSettings(enabled=True)
DISABLED = LifecycleSettings()


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _write(
    database,
    subject,
    value,
    *,
    source_type="user_statement",
    validity_class="durable",
    created_at=None,
    ingest_item_id=None,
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
        ingest_item_id=ingest_item_id,
        validity_class=validity_class,
    )
    assert result.memory is not None
    memory = result.memory
    if created_at is not None:
        with db.transaction(database) as connection:
            connection.execute(
                "UPDATE memories SET created_at = ? WHERE memory_id = ?",
                (created_at, memory.memory_id),
            )
        memory = memories.get(database, memory.memory_id)
    return memory


async def _embed(database, fake, memory):
    embedding = await fake.embed(memory.value)
    memories.write_embedding(database, memory.memory_id, embedding, dimension=8)


class TestStalenessFactor:
    def test_durable_rows_never_decay(self):
        assert staleness_factor("durable", 365, ENABLED) == 1.0

    def test_halflife_arithmetic(self):
        assert staleness_factor("volatile", 90, ENABLED) == pytest.approx(0.5)
        assert staleness_factor("seasonal", 180, ENABLED) == pytest.approx(0.25)
        assert staleness_factor("volatile", 0, ENABLED) == 1.0

    def test_equal_age_and_class_share_one_factor(self):
        # Trust never enters the arithmetic: a human and an external row of
        # equal age and class decay identically, so relative order holds.
        assert staleness_factor("seasonal", 45, ENABLED) == staleness_factor(
            "seasonal", 45, ENABLED
        )


async def test_recency_factor_changes_fixture_order_only_when_enabled(database):
    fake = FakeLLM(dimension=8)
    old = "2026-01-01T12:00:00Z"
    # The query is the old row's exact value, so the old row wins both arms
    # at baseline (vector distance zero, full lexical overlap). With decay
    # on, its ~204-day volatile age must sink it below the fresh row.
    query = "commute bus route five"
    old_volatile = _write(
        database, "plan.commute", query, validity_class="volatile", created_at=old
    )
    fresh_volatile = _write(database, "plan.lunch", "commute bus pass", validity_class="volatile")
    await _embed(database, fake, old_volatile)
    await _embed(database, fake, fresh_volatile)

    def order(found):
        return [item.memory.memory_id for item in found]

    baseline = await retrieval.search(
        database, fake, queries=[query], settings=MemorySettings(), token_budget=800
    )
    disabled = await retrieval.search(
        database,
        fake,
        queries=[query],
        settings=MemorySettings(),
        token_budget=800,
        lifecycle=DISABLED,
        now=NOW,
    )
    assert order(disabled) == order(baseline)  # switch off = ranking unchanged

    enabled = await retrieval.search(
        database,
        fake,
        queries=[query],
        settings=MemorySettings(),
        token_budget=800,
        lifecycle=ENABLED,
        now=NOW,
    )
    assert order(baseline)[0] == old_volatile.memory_id
    assert order(enabled)[0] == fresh_volatile.memory_id


async def test_human_never_decays_below_external_of_equal_age(database):
    from tests.m32.test_contradiction_digests import _ingest_item

    fake = FakeLLM(dimension=8)
    created = "2026-04-24T12:00:00Z"
    human = _write(
        database,
        "profile.gym",
        "goes to the gym on Mondays",
        validity_class="seasonal",
        created_at=created,
    )
    item = _ingest_item(database)
    external = _write(
        database,
        "external.gym",
        "goes to the gym on Fridays",
        source_type="external_document",
        validity_class="seasonal",
        created_at=created,
        ingest_item_id=item,
    )
    await _embed(database, fake, human)
    await _embed(database, fake, external)

    async def ranked(lifecycle):
        found = await retrieval.search(
            database,
            fake,
            queries=["gym schedule"],
            settings=MemorySettings(),
            token_budget=800,
            lifecycle=lifecycle,
            now=NOW,
        )
        return [item.memory.memory_id for item in found]

    # Equal age and class mean an identical decay factor, so the human row's
    # position relative to the external row is exactly what the trust-aware
    # fusion produced — the factor can never demote it further.
    assert await ranked(ENABLED) == await ranked(None)


async def test_judge_payload_carries_age_and_class_fields_when_enabled(database):
    fake = FakeLLM(dimension=8)
    memory = _write(
        database,
        "plan.commute",
        "commute by bus",
        validity_class="volatile",
        created_at="2026-07-14T12:00:00Z",
    )
    candidates = [retrieval.ScoredMemory(memory, 1.0)]
    fake.add_structured(
        retrieval.RELEVANCE_SCHEMA_NAME, {"relevant_memory_ids": [memory.memory_id]}
    )

    await retrieval.judge_relevance(
        fake, queries=["commute"], candidates=candidates, database=database
    )
    _name, messages = fake.structured_calls[-1]
    payload = json.loads(messages[-1]["content"])
    assert "age_days" not in payload["candidates"][0]  # disabled surface unchanged

    await retrieval.judge_relevance(
        fake,
        queries=["commute"],
        candidates=candidates,
        database=database,
        lifecycle=ENABLED,
        now=NOW,
    )
    _name, messages = fake.structured_calls[-1]
    payload = json.loads(messages[-1]["content"])
    assert payload["candidates"][0]["age_days"] == 10
    assert payload["candidates"][0]["validity_class"] == "volatile"
