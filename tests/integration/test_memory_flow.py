"""Memory end to end (invariant 6), plus the deterministic retrieval filters.

The filters live here rather than in ``unit/`` because they need a real
database and the real retriever. Ranking *quality* is ``tests/evals/``; what
is exact — and therefore asserted here — is which memories are admitted at
all.
"""

from __future__ import annotations

import hashlib

import pytest

from harness.agent.memory import retrieve_for_task
from harness.config import AgentSettings, ContextSettings, MemorySettings
from harness.ids import utc_now
from harness.memory import retrieval
from harness.memory.retrieval import provenance_label
from harness.store import events, memories, tasks
from harness.store import ingest as ingest_store

TRACE = "trace_memory"


def write(database, value, subject="project.alpha.database", **kwargs):
    kwargs.setdefault("memory_type", "semantic")
    kwargs.setdefault("source_type", "user_statement")
    kwargs.setdefault("confidence", "explicit")
    kwargs.setdefault("source_span", value)
    return memories.write_candidate(
        database,
        subject_key=subject,
        value=value,
        source_event_id=None,
        session_id=None,
        trace_id=TRACE,
        **kwargs,
    )


async def embed_all(database, fake_llm):
    """Give every current memory a vector, as the embed job would."""
    for memory in memories.list_current(database):
        vector = await fake_llm.embed(memory.value)
        memories.write_embedding(
            database, memory_id=memory.memory_id, embedding=vector, dimension=8
        )


async def search(database, fake_llm, query, **kwargs):
    kwargs.setdefault("settings", MemorySettings())
    kwargs.setdefault("token_budget", 4000)
    return await retrieval.search(database, fake_llm, queries=[query], **kwargs)


# --------------------------------------------------------------------------
# The correction round trip
# --------------------------------------------------------------------------


async def test_a_correction_flows_through_to_what_retrieval_returns(database, fake_llm):
    """The §8 worked example, end to end: after the correction, retrieval
    offers the new fact and cannot offer the old one."""
    write(database, "Project Alpha runs on AWS")
    write(database, "Project Alpha runs on GCP")
    await embed_all(database, fake_llm)

    results = await search(database, fake_llm, "What does Project Alpha run on?")

    values = [scored.memory.value for scored in results]
    assert "Project Alpha runs on GCP" in values
    assert "Project Alpha runs on AWS" not in values


async def test_a_deleted_memory_leaves_retrieval_immediately(database, fake_llm):
    written = write(database, "Project Alpha uses Postgres")
    await embed_all(database, fake_llm)
    assert await search(database, fake_llm, "Postgres")

    memories.delete(database, written.memory.memory_id, trace_id=TRACE)

    assert await search(database, fake_llm, "Postgres") == []


# --------------------------------------------------------------------------
# Deterministic admission filters
# --------------------------------------------------------------------------


async def test_an_expired_memory_is_excluded(database, fake_llm):
    write(database, "The office wifi password rotates weekly", expires_at="2020-01-01T00:00:00Z")
    write(database, "Project Alpha uses Postgres", subject="project.alpha.db")
    await embed_all(database, fake_llm)

    results = await search(database, fake_llm, "wifi password Postgres")

    values = [scored.memory.value for scored in results]
    assert "Project Alpha uses Postgres" in values
    assert not any("wifi" in value for value in values)


async def test_a_query_matching_nothing_returns_nothing(database, fake_llm):
    """An empty result is a legitimate answer. Returning the closest thing
    available is how an unrelated memory ends up in an answer."""
    write(database, "Project Alpha uses Postgres")
    await embed_all(database, fake_llm)

    results = await search(
        database,
        fake_llm,
        "unrelated query about submarines",
        settings=MemorySettings(max_vector_distance=0.0001),
    )

    assert results == []


async def test_a_memory_appears_once_however_many_arms_matched_it(database, fake_llm):
    """Lexical and vector search both find it; fusion must merge, not
    duplicate."""
    write(database, "Project Alpha uses Postgres")
    await embed_all(database, fake_llm)

    results = await search(database, fake_llm, "Project Alpha Postgres")

    ids = [scored.memory.memory_id for scored in results]
    assert len(ids) == len(set(ids))


async def test_the_token_budget_bounds_what_is_injected(database, fake_llm):
    for index in range(8):
        write(
            database, f"Fact number {index} about Project Alpha " + "x" * 400, subject=f"s{index}"
        )
    await embed_all(database, fake_llm)

    generous = await search(database, fake_llm, "Project Alpha", token_budget=4000)
    tight = await search(database, fake_llm, "Project Alpha", token_budget=200)

    assert len(tight) < len(generous)


@pytest.mark.parametrize(
    ("source_type", "label", "tier"),
    [
        ("user_statement", "[human]", "human_confirmed"),
        ("tool_observation", "[tool_observation]", "tool_observed"),
        ("system_inference", "[system_inference]", "system_inferred"),
        ("assistant_claim", "[assistant_claim]", "assistant_claim"),
    ],
)
async def test_provenance_and_trust_tier_survive_retrieval(
    database, fake_llm, source_type, label, tier
):
    """Every retrieved memory keeps a label saying where it came from. A
    memory arriving in the prompt anonymous has lost the one property that
    lets the model weigh it against everything else."""
    written = write(
        database,
        "Project Alpha uses Postgres",
        source_type=source_type,
        confidence="explicit" if source_type == "user_statement" else "inferred",
    )
    await embed_all(database, fake_llm)

    assert provenance_label(database, written.memory) == label
    assert retrieval.trust_tier(written.memory) == tier

    (scored,) = await search(database, fake_llm, "Project Alpha Postgres")
    assert retrieval.trust_tier(scored.memory) == tier


# --------------------------------------------------------------------------
# Corpus skew: what ingested content may displace (invariant 6)
# --------------------------------------------------------------------------


def ingested(database, value, subject):
    """One external memory with the full provenance chain Phase 7 §5 requires."""
    source = ingest_store.create_source(
        database,
        name=f"notes-{subject.replace('.', '-')}",
        transport="web_fetch",
        transport_ref=f"https://example.com/{subject}",
        purpose="A page the operator ratified as a source",
        schedule_id=None,
        sensitivity_default="personal",
        trace_id=TRACE,
    )
    item = ingest_store.record_item(
        database,
        source_id=source.source_id,
        content_hash=hashlib.sha256(f"{subject}{value}".encode()).hexdigest(),
        external_ref=f"https://example.com/{subject}",
        seen_at=utc_now(),
    ).item
    return write(
        database,
        value,
        subject=subject,
        source_type="external_document",
        confidence="inferred",
        ingest_item_id=item.item_id,
    ).memory


def test_an_ingested_document_cannot_displace_a_user_statement_it_merely_outranked(database):
    """Trust multiplies the fused score; it is not a tie-break that never
    fires. A page the operator once asked Nous to read must not take the slot
    of something the operator said, on the strength of a lexical accident —
    the live corpus reached 249 ingested rows against 57 human ones and
    'what is your name' returned four article bylines (DECISIONS.md
    2026-08-18). Corroboration remains the way out: an external row matched by
    BOTH arms still outranks a human row matched by one.
    """
    stated = write(database, "Falls Church, Virginia", subject="profile.home_city").memory
    article = ingested(database, "Falls Church is a city in Virginia", "wikipedia.falls_church")

    one_arm = retrieval.fuse_rankings([[article, stated]], rrf_k=60)
    both_arms = retrieval.fuse_rankings([[article, stated], [article]], rrf_k=60)

    assert [item.memory.memory_id for item in one_arm] == [stated.memory_id, article.memory_id]
    assert [item.memory.memory_id for item in both_arms] == [article.memory_id, stated.memory_id]


def test_the_external_injection_cap_defers_rows_and_never_leaves_a_slot_empty(database):
    """The cap bounds crowd-out, not recall. Whatever it defers is offered
    back once the rows it was protecting have been taken, so a question whose
    only answers are ingested documents still fills every slot with them."""
    stated = write(database, "I live in Falls Church", subject="profile.home_city").memory
    documents = [
        ingested(database, f"Document fact {index}", f"document.{index}") for index in range(4)
    ]
    scored = [retrieval.ScoredMemory(memory, 1.0) for memory in [stated, *documents]]

    mixed = retrieval.select_injected(
        scored, token_budget=4000, max_injected=3, max_injected_external=1
    )
    external_only = retrieval.select_injected(
        scored[1:], token_budget=4000, max_injected=3, max_injected_external=1
    )

    assert [item.memory.memory_id for item in mixed][0] == stated.memory_id
    assert len(mixed) == 3, "a deferred row must backfill the slot it was held out of"
    assert len(external_only) == 3, "the cap must not bound a corpus with nothing else in it"


# --------------------------------------------------------------------------
# Retrieval reuse inside one task (invariant 10)
# --------------------------------------------------------------------------


def agent_task(database, goal="What database does Project Alpha use?"):
    return tasks.create(
        database,
        goal=goal,
        budgets=AgentSettings().budget_snapshot(),
        trace_id=TRACE,
    )


async def retrieve(database, fake_llm, task):
    return await retrieve_for_task(
        database,
        fake_llm,
        task,
        memory_settings=MemorySettings(),
        context_settings=ContextSettings(),
        query_prefix="",
        trace_id=TRACE,
    )


def retrieval_events(database):
    return [
        event
        for event in events.list_events(database)
        if event.type == "memory_retrieval_completed"
    ]


async def test_task_retrieval_is_reused_while_the_memory_corpus_is_unchanged(database, fake_llm):
    """An agent task retrieves the same memories every iteration because its
    goal does not change. Recomputing them costs an embedding round trip and,
    in the deployment, a relevance-judge call — measured at 2.2s and ~20% of
    an interactive task's wall clock on 2026-08-01. Reuse must be invisible in
    what reaches context, and still audited."""
    write(database, "Project Alpha runs on GCP")
    await embed_all(database, fake_llm)
    task = agent_task(database)

    first = await retrieve(database, fake_llm, task)
    embed_calls = len(fake_llm.embed_calls)
    second = await retrieve(database, fake_llm, task)

    assert first
    assert [item.source_id for item in second] == [item.source_id for item in first]
    assert [item.content for item in second] == [item.content for item in first]
    assert len(fake_llm.embed_calls) == embed_calls
    recorded = retrieval_events(database)
    assert len(recorded) == 2
    assert "cached" not in recorded[0].payload
    assert recorded[1].payload["cached"] is True
    assert recorded[1].payload["admitted_memory_ids"] == recorded[0].payload["admitted_memory_ids"]


async def test_a_memory_written_mid_task_invalidates_the_reused_retrieval(database, fake_llm):
    """Reuse must never outlive the corpus it was computed from. A fact
    written, superseded, or deleted while the task runs has to reach the next
    iteration, so any change to the memory rows forces a fresh retrieval."""
    write(database, "Project Alpha runs on GCP")
    await embed_all(database, fake_llm)
    task = agent_task(database)
    first = await retrieve(database, fake_llm, task)

    write(database, "Project Alpha stores data in Postgres", subject="project.alpha.storage")
    await embed_all(database, fake_llm)
    embed_calls = len(fake_llm.embed_calls)
    second = await retrieve(database, fake_llm, task)

    assert len(fake_llm.embed_calls) > embed_calls
    admitted = {item.source_id for item in second}
    assert admitted > {item.source_id for item in first}
    assert any("Postgres" in item.content for item in second)
    assert "cached" not in retrieval_events(database)[-1].payload
