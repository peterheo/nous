"""Acceptance: the confirmation promotion path (plan Stage D item 4, §3.1).

Confirmation is the only route by which anything derived from model output can
gain user trust, and it is operator-only. The model cannot reach this surface.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import (
    ArtifactMemorySettings,
    EmbeddingSettings,
    Settings,
    WorkspaceSettings,
)
from harness.llm.fake import FakeLLM
from harness.memory import answers
from harness.store import artifacts as artifact_store
from harness.store import memories
from tests.answers.conftest import TASK_ID, disk_receipt

pytestmark = pytest.mark.asyncio


@pytest.fixture
def client(tmp_path, database):
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        artifact_memory=ArtifactMemorySettings(
            enabled=True, answer_distillation_enabled=True, answer_distillation_shadow=False
        ),
    )
    with TestClient(create_app(settings=settings, database=database, llm=FakeLLM())) as client:
        yield client


async def _claim_memory(database, seed_action, completed_task_event):
    action_id = seed_action(receipt=disk_receipt())
    llm = FakeLLM(dimension=8)
    llm.add_structured(
        answers.ANSWER_SCHEMA_NAME,
        {
            "claims": [
                {
                    "subject_key": "harness.disk.free_bytes",
                    "action_id": action_id,
                    "field_path": "free_bytes",
                    "value": "41231454208",
                }
            ]
        },
    )
    result = await answers.distill_answer(
        database,
        llm,
        settings=ArtifactMemorySettings(
            enabled=True, answer_distillation_enabled=True, answer_distillation_shadow=False
        ),
        task_id=TASK_ID,
        source_event_id=completed_task_event(),
        trace_id="trace_test",
    )
    return result.memory_ids[0]


async def test_confirmation_promotes_the_claim_to_a_user_statement(
    client, database, seed_action, completed_task_event
):
    memory_id = await _claim_memory(database, seed_action, completed_task_event)

    response = client.post(f"/memory/{memory_id}/confirm")

    assert response.status_code == 200
    promoted = memories.get(database, response.json()["memory_id"])
    assert promoted.source_type == "user_statement"
    assert promoted.confidence == "confirmed"
    assert promoted.value == memories.get(database, memory_id).value
    assert memories.get(database, memory_id).valid_until is not None


async def test_confirmation_is_recorded_as_provenance(
    client, database, seed_action, completed_task_event
):
    memory_id = await _claim_memory(database, seed_action, completed_task_event)

    promoted_id = client.post(f"/memory/{memory_id}/confirm").json()["memory_id"]

    sources = artifact_store.list_sources(database, promoted_id)
    assert ("memory", memory_id, "confirmation") in {
        (source.source_kind, source.source_id, source.support_role) for source in sources
    }


async def test_the_model_cannot_confirm_its_own_claim(
    client, database, seed_action, completed_task_event
):
    memory_id = await _claim_memory(database, seed_action, completed_task_event)

    response = client.post(f"/memory/{memory_id}/confirm", headers={"x-nous-tool-execution": "1"})

    assert response.status_code == 403
    assert memories.get(database, memory_id).source_type == "assistant_claim"


async def test_only_assistant_claims_can_be_confirmed(client, database):
    written = memories.write_candidate(
        database,
        subject_key="user.name",
        value="The user is called Peter.",
        memory_type="semantic",
        source_type="user_statement",
        confidence="explicit",
        source_span="I am Peter",
        source_event_id=None,
        trace_id="trace_test",
        session_id=None,
    )

    response = client.post(f"/memory/{written.memory.memory_id}/confirm")

    assert response.status_code == 409
