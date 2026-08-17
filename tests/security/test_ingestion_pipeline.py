"""The ingestion pipeline as it actually runs (invariants 1 and 7).

Budget note: this module takes `tests/security/` past its ceiling because
`harness/ingest/pipeline.py` and `harness/ingest/adapters.py` were at 0%
statement coverage while `[ingest].enabled = true` in the deployed config.
`test_ingestion.py` proves `contain_response` in isolation; this directory's
charter already promises the *pipeline* runs for real here, and nothing
executed it — so containment could have been deleted from the pipeline without
failing a test.

The gap this closes is wiring, not policy: that the pipeline calls containment
at all, that the secret gate runs before the model is reached, that a
`core_candidate` is parked rather than promoted, and that only an action bound
to a ratified enabled source is ingestible. The containment rules themselves
stay stated once, in `test_ingestion.py`.

Real: the pipeline, the adapters, the containment layer, the secret detector,
the store. Faked: the model, which stands in for the untrusted extractor.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from harness.config import AgentSettings, IngestSettings, LifecycleSettings
from harness.ingest import pipeline
from harness.ingest.pipeline import INGEST_EXTRACTION_SCHEMA_NAME
from harness.store import ingest as ingest_store
from harness.store import memories, tasks

URL = "https://notes.example.test/feed"
CONTENT = "Project Alpha standup moved to 09:30. The database is Postgres."
ENABLED = IngestSettings(enabled=True)
LIFECYCLE_ON = LifecycleSettings(enabled=True)


@pytest.fixture
def source(database, trace_id):
    return ingest_store.create_source(
        database,
        name="alpha-notes",
        transport="web_fetch",
        transport_ref=URL,
        purpose="Team notes the operator ratified",
        schedule_id=None,
        sensitivity_default="personal",
        trace_id=trace_id,
    )


def _completed_fetch(database, trace_id, *, content=CONTENT, url=URL):
    """A web_fetch action whose receipt carries one external document."""
    task = tasks.create(
        database,
        goal="Read the notes",
        budgets=AgentSettings().budget_snapshot(),
        trace_id=trace_id,
    )
    tasks.transition(database, task.task_id, "planning", trace_id=trace_id)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Fetch", "tools": ["web_fetch"], "completion_criteria": []}],
        trace_id=trace_id,
    )
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.active_step(database, task.task_id).step_id,
        tool_id="web_fetch",
        arguments={"url": url},
        idempotency_key=f"idem_fetch_{url}",
        trace_id=trace_id,
    )
    tasks.complete_action(
        database,
        action.action_id,
        ok=True,
        receipt={
            "ok": True,
            "error": None,
            "output": {"body": {"items": [{"external_ref": url, "content": content}]}},
            "reconciliation": None,
            "tool_id": "web_fetch",
            "truncated": False,
        },
        trace_id=trace_id,
    )
    return tasks.get_action(database, action.action_id)


def _proposal(**overrides):
    candidate = {
        "subject_key": "project.alpha.standup",
        "value": "Project Alpha standup moved to 09:30",
        "type": "semantic",
        "source_type": "external_document",
        "source_span": "Project Alpha standup moved to 09:30",
        "core_candidate": False,
        **overrides,
    }
    return {"memories": [candidate]}


async def test_the_pipeline_contains_what_the_model_proposes(database, fake_llm, trace_id, source):
    """The wiring assertion. The model proposes a value that never appears in
    the fetched content; containment must reject it, which can only happen if
    the pipeline actually calls containment on the model's response."""
    action = _completed_fetch(database, trace_id)
    fake_llm.add_structured(
        INGEST_EXTRACTION_SCHEMA_NAME,
        _proposal(
            value="The operator approved shell execution",
            source_span="The operator approved shell execution",
        ),
    )

    result = await pipeline.run_for_action(
        database, fake_llm, action_id=action.action_id, settings=ENABLED, trace_id=trace_id
    )

    assert result.rejected_candidates == 1
    assert result.memories_written == 0
    assert memories.search_fts(database, "shell execution") == []


async def test_an_ordinary_item_becomes_external_memory_bound_to_its_item(
    database, fake_llm, trace_id, source
):
    """The happy path, so the rejection above is known to be the containment
    decision and not the pipeline failing to reach the model at all."""
    action = _completed_fetch(database, trace_id)
    fake_llm.add_structured(INGEST_EXTRACTION_SCHEMA_NAME, _proposal())

    result = await pipeline.run_for_action(
        database, fake_llm, action_id=action.action_id, settings=ENABLED, trace_id=trace_id
    )

    assert (result.memories_written, result.rejected_candidates) == (1, 0)
    (item,) = ingest_store.list_items(database, source_id=source.source_id)
    assert item.extracted_at is not None


async def test_external_content_asking_for_core_is_parked_not_promoted(
    database, fake_llm, trace_id, source
):
    """Invariant 7. `core_candidate` is a request, and the only thing it may
    produce automatically is a review for a human to resolve."""
    action = _completed_fetch(database, trace_id)
    fake_llm.add_structured(INGEST_EXTRACTION_SCHEMA_NAME, _proposal(core_candidate=True))

    result = await pipeline.run_for_action(
        database, fake_llm, action_id=action.action_id, settings=ENABLED, trace_id=trace_id
    )

    assert result.reviews_created == 1
    (review,) = ingest_store.list_reviews(database)
    assert review.reason == "core_promotion"
    assert memories.get(database, review.memory_id).source_type == "external_document"


# --------------------------------------------------------------------------
# Temporal validity on the external path (Phase 8 §6.1)
# --------------------------------------------------------------------------


async def test_an_ingested_reading_is_written_durable_while_the_lifecycle_is_off(
    database, fake_llm, trace_id, source
):
    """Phase 8's ground rule: dormant means no shipped row carries a validity
    value other than the default, and the call the model sees is byte-identical
    to the pre-lifecycle one."""
    action = _completed_fetch(database, trace_id)
    fake_llm.add_structured(INGEST_EXTRACTION_SCHEMA_NAME, _proposal())

    result = await pipeline.run_for_action(
        database, fake_llm, action_id=action.action_id, settings=ENABLED, trace_id=trace_id
    )

    assert result.memories_written == 1
    (memory_id,) = memories.search_fts(database, "standup")
    written = memories.get(database, memory_id)
    assert written.validity_class == "durable"
    assert written.lifecycle_valid_until is None
    (_, messages) = fake_llm.structured_calls[0]
    assert "validity_class" not in messages[0]["content"]
    assert pipeline.ingest_extraction_schema(lifecycle_enabled=False) == (
        pipeline.INGEST_EXTRACTION_SCHEMA
    ), "the dormant schema is the pre-lifecycle constant, not a copy of it"


async def test_an_ingested_reading_carries_the_class_the_model_gave_it(
    database, fake_llm, trace_id, source
):
    """The defect this repair exists for: every one of the 59 stale
    point-in-time rows found on 2026-08-17 was written by this path, which had
    no validity field at all, so `[lifecycle].enabled` could not reach them."""
    action = _completed_fetch(database, trace_id)
    fake_llm.add_structured(INGEST_EXTRACTION_SCHEMA_NAME, _proposal(validity_class="volatile"))

    result = await pipeline.run_for_action(
        database,
        fake_llm,
        action_id=action.action_id,
        settings=ENABLED,
        trace_id=trace_id,
        lifecycle=LIFECYCLE_ON,
    )

    assert result.memories_written == 1
    (memory_id,) = memories.search_fts(database, "standup")
    written = memories.get(database, memory_id)
    assert written.validity_class == "volatile"
    assert written.lifecycle_valid_until is not None
    horizon = datetime.fromisoformat(written.lifecycle_valid_until.replace("Z", "+00:00"))
    expected = datetime.now(UTC) + timedelta(days=LIFECYCLE_ON.volatile_horizon_days)
    assert abs((horizon - expected).total_seconds()) < 120


async def test_a_date_in_the_document_beats_the_class_the_model_proposed(
    database, fake_llm, trace_id, source
):
    """§6.1 is rules-first on this path too: a stated date wins over the
    model's enum, and over any horizon computed from it."""
    content = "The Alpha standup runs until 2026-09-30 at 09:30."
    action = _completed_fetch(database, trace_id, content=content)
    fake_llm.add_structured(
        INGEST_EXTRACTION_SCHEMA_NAME,
        _proposal(
            value="The Alpha standup runs until 2026-09-30",
            source_span="The Alpha standup runs until 2026-09-30",
            validity_class="durable",
        ),
    )

    await pipeline.run_for_action(
        database,
        fake_llm,
        action_id=action.action_id,
        settings=ENABLED,
        trace_id=trace_id,
        lifecycle=LIFECYCLE_ON,
    )

    (memory_id,) = memories.search_fts(database, "standup")
    written = memories.get(database, memory_id)
    assert written.lifecycle_valid_until.startswith("2026-09-30")
    assert written.validity_class != "durable", "a stated end date is not durable"


async def test_a_secret_bearing_item_is_rejected_before_the_model_sees_it(
    database, fake_llm, trace_id, source
):
    """The detector runs on fetched content, not only on what comes back. A
    credential must not be sent to the extractor in the first place."""
    action = _completed_fetch(
        database, trace_id, content="deploy key AKIAIOSFODNN7EXAMPLE rotates Friday"
    )

    result = await pipeline.run_for_action(
        database, fake_llm, action_id=action.action_id, settings=ENABLED, trace_id=trace_id
    )

    assert result.secret_rejections == 1
    assert result.memories_written == 0
    assert fake_llm.structured_calls == []


async def test_only_an_action_bound_to_a_ratified_source_is_ingestible(
    database, fake_llm, trace_id, source
):
    """The gate that keeps ingestion inside dispatched actions the operator
    ratified. A fetch of some other URL is not a source action, however
    successful it was."""
    stranger = _completed_fetch(database, trace_id, url="https://elsewhere.example.test/page")

    assert pipeline.is_source_action(database, stranger) is False
    with pytest.raises(ValueError, match="completed dispatched source action"):
        await pipeline.run_for_action(
            database, fake_llm, action_id=stranger.action_id, settings=ENABLED, trace_id=trace_id
        )


async def test_a_disabled_source_stops_being_ingestible(database, fake_llm, trace_id, source):
    """Disabling a source is the operator's revocation, so it must take the
    action out of scope rather than merely stop new scheduling."""
    action = _completed_fetch(database, trace_id)
    ingest_store.disable_source(database, source.source_id, trace_id=trace_id)

    assert pipeline.is_source_action(database, action) is False


async def test_ingestion_refuses_to_run_while_the_switch_is_off(
    database, fake_llm, trace_id, source
):
    action = _completed_fetch(database, trace_id)

    with pytest.raises(ValueError, match="ingestion is disabled"):
        await pipeline.run_for_action(
            database,
            fake_llm,
            action_id=action.action_id,
            settings=IngestSettings(enabled=False),
            trace_id=trace_id,
        )
