"""Memory end to end (invariant 6), plus the deterministic retrieval filters.

The filters live here rather than in ``unit/`` because they need a real
database and the real retriever. Ranking *quality* is ``tests/evals/``; what
is exact — and therefore asserted here — is which memories are admitted at
all.
"""

from __future__ import annotations

import pytest

from harness.config import MemorySettings
from harness.memory import retrieval
from harness.memory.retrieval import provenance_label
from harness.store import memories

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
