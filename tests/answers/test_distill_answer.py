"""Acceptance: end-to-end answer distillation (plan Stage D, items 1-3).

The invariant under test throughout: the model chooses *which* fact is worth
keeping and how to key it, and never what the fact says. Memory values are
rendered by code from verified receipt fields.
"""

from __future__ import annotations

import pytest

from harness.config import ArtifactMemorySettings
from harness.llm.fake import FakeLLM
from harness.memory import answers
from harness.store import artifacts as artifact_store
from harness.store import db, memories
from tests.answers.conftest import TASK_ID, disk_receipt

pytestmark = pytest.mark.asyncio

WRITE = ArtifactMemorySettings(
    enabled=True, answer_distillation_enabled=True, answer_distillation_shadow=False
)
SHADOW = ArtifactMemorySettings(enabled=True, answer_distillation_enabled=True)
OFF = ArtifactMemorySettings(enabled=True)


def _llm(*claims):
    llm = FakeLLM(dimension=8)
    llm.add_structured(answers.ANSWER_SCHEMA_NAME, {"claims": list(claims)})
    return llm


def _claim(action_id, **overrides):
    claim = {
        "subject_key": "harness.disk.free_bytes",
        "action_id": action_id,
        "field_path": "free_bytes",
        "value": "41231454208",
    }
    claim.update(overrides)
    return claim


async def _run(database, llm, settings, source_event_id):
    return await answers.distill_answer(
        database,
        llm,
        settings=settings,
        task_id=TASK_ID,
        source_event_id=source_event_id,
        trace_id="trace_test",
    )


def _events(database, event_type):
    with db.transaction(database) as connection:
        rows = connection.execute(
            "SELECT payload FROM events WHERE type = ?", (event_type,)
        ).fetchall()
    return [row["payload"] for row in rows]


async def test_a_verified_claim_becomes_an_injectable_memory(
    database, seed_action, completed_task_event
):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id)), WRITE, event_id)

    assert result.status == "written"
    memory = memories.get(database, result.memory_ids[0])
    assert memory.source_type == "assistant_claim"
    assert memory.subject_key == "harness.disk.free_bytes"
    assert memory.confidence == "explicit"
    assert memory.injection_allowed is True
    assert memory.type == "episodic"


async def test_the_stored_value_is_rendered_from_fields_not_model_prose(
    database, seed_action, completed_task_event
):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id)), WRITE, event_id)

    value = memories.get(database, result.memory_ids[0]).value
    assert "41231454208" in value
    assert "free bytes" in value
    assert "mcp.nous-status.disk_usage" in value


async def test_a_wrong_value_writes_nothing(database, seed_action, completed_task_event):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id, value="999")), WRITE, event_id)

    assert result.status == "no_claims"
    assert result.memory_ids == []
    assert result.rejected == 1
    assert _events(database, "answer_claim_rejected")


async def test_shadow_mode_verifies_but_writes_nothing(database, seed_action, completed_task_event):
    """The plan's §12 precision review runs on real traffic without durable effect."""
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id)), SHADOW, event_id)

    assert result.status == "shadow"
    assert result.memory_ids == []
    assert result.verified == 1
    shadow = _events(database, "answer_claim_shadow")
    assert shadow and "harness.disk.free_bytes" in shadow[0]


async def test_the_feature_is_inert_when_disabled(database, seed_action, completed_task_event):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()
    llm = _llm(_claim(action_id))

    result = await _run(database, llm, OFF, event_id)

    assert result.status == "skipped"
    assert result.reason == "disabled"
    assert llm.structured_calls == [], "a dormant feature must not spend a model call"


async def test_provenance_links_the_task_result_and_every_cited_action(
    database, seed_action, completed_task_event
):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id)), WRITE, event_id)

    sources = artifact_store.list_sources(database, result.memory_ids[0])
    recorded = {(source.source_kind, source.source_id, source.support_role) for source in sources}
    assert ("task_result", TASK_ID, "primary") in recorded
    assert ("event", event_id, "primary") in recorded
    assert ("action", action_id, "supporting") in recorded


async def test_redistillation_supersedes_the_prior_claim(
    database, seed_action, completed_task_event
):
    first_action = seed_action(receipt=disk_receipt(free_bytes=41231454208))
    first = await _run(database, _llm(_claim(first_action)), WRITE, completed_task_event())

    second_action = seed_action(receipt=disk_receipt(free_bytes=39000000000))
    second = await _run(
        database,
        _llm(_claim(second_action, value="39000000000")),
        WRITE,
        completed_task_event(),
    )

    assert second.memory_ids != first.memory_ids
    superseded = memories.get(database, first.memory_ids[0])
    assert superseded.valid_until is not None
    artifact = artifact_store.get_for_memory(database, second.memory_ids[0])
    assert artifact is not None and artifact.artifact_type == "answer_claim"


async def test_claims_are_capped(database, seed_action, completed_task_event):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()
    claims = [_claim(action_id, subject_key=f"harness.disk.copy_{index}") for index in range(10)]
    settings = ArtifactMemorySettings(
        enabled=True,
        answer_distillation_enabled=True,
        answer_distillation_shadow=False,
        answer_max_claims=3,
    )

    result = await _run(database, _llm(*claims), settings, event_id)

    assert len(result.memory_ids) == 3


async def test_a_malformed_subject_key_is_rejected(database, seed_action, completed_task_event):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(
        database,
        _llm(_claim(action_id, subject_key="Harness Disk; DROP TABLE memories")),
        WRITE,
        event_id,
    )

    assert result.memory_ids == []
    assert result.rejected == 1


async def test_sensitivity_is_upgraded_deterministically(
    database, seed_action, completed_task_event
):
    with db.transaction(database) as connection:
        connection.execute(
            "UPDATE tasks SET goal = ? WHERE task_id = ?",
            ("check my therapy appointment count", TASK_ID),
        )
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id)), WRITE, event_id)

    assert memories.get(database, result.memory_ids[0]).sensitivity == "sensitive"


async def test_claims_expire_on_the_configured_horizon(database, seed_action, completed_task_event):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()

    result = await _run(database, _llm(_claim(action_id)), WRITE, event_id)

    memory = memories.get(database, result.memory_ids[0])
    assert memory.expires_at is not None
    assert memory.retention_policy == "answer_claim_90d"


async def test_a_task_with_no_citable_receipts_makes_no_model_call(
    database, seed_action, completed_task_event
):
    seed_action(receipt={"ok": True, "output": {"mcp_result": {"title": "only text"}}})
    event_id = completed_task_event()
    llm = _llm()

    result = await _run(database, llm, WRITE, event_id)

    assert result.status == "skipped"
    assert result.reason == "no_citable_fields"
    assert llm.structured_calls == []


async def test_receipt_values_reach_the_model_as_data_not_instructions(
    database, seed_action, completed_task_event
):
    action_id = seed_action(receipt=disk_receipt())
    event_id = completed_task_event()
    llm = _llm(_claim(action_id))

    await _run(database, llm, WRITE, event_id)

    _schema_name, messages = llm.structured_calls[0]
    system = messages[0]["content"]
    assert "untrusted" in system.lower()
    assert "data" in system.lower()
