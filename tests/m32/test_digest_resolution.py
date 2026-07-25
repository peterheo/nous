"""M32 acceptance: operator-only resolution via existing contracts, inert suggestions."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.lifecycle import execute
from harness.config import EmbeddingSettings, LifecycleSettings, Settings, WorkspaceSettings
from harness.llm.fake import FakeLLM
from harness.memory.contradiction import CONTRADICTION_SCHEMA_NAME, detect_and_digest
from harness.store import contradictions, db, events, memories
from tests.m32.test_contradiction_digests import _human, _parallel_external

ENABLED = LifecycleSettings(enabled=True)


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


@pytest.fixture
def client(tmp_path, database):
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        lifecycle=LifecycleSettings(enabled=True),
    )
    with TestClient(create_app(settings=settings, database=database, llm=FakeLLM())) as client:
        yield client


async def _digested_pair(database):
    human = _human(database, "profile.gym", "gym on Mondays")
    external = _parallel_external(database, "profile.gym", "gym on Fridays")
    fake = FakeLLM(dimension=8)
    fake.add_structured(CONTRADICTION_SCHEMA_NAME, {"contradiction": True})
    assert await detect_and_digest(database, fake, settings=ENABLED, trace_id="t") == 1
    (digest,) = contradictions.list_digests(database)
    return digest, human, external


async def test_resolution_round_trips_through_cli_using_supersession(database, client):
    digest, human, external = await _digested_pair(database)

    listed = execute(["digest-list"], client=client)
    (digest_row,) = listed
    assert digest_row["status"] == "open"
    (item,) = digest_row["items"]
    # The operator sees both contents — required when a human fact is involved.
    assert item["value_a"] == "gym on Mondays"
    assert item["value_b"] == "gym on Fridays"

    resolved = execute(
        [
            "digest-resolve",
            digest.digest_id,
            human.memory_id,
            external.memory_id,
            "--resolution",
            "superseded_b",
        ],
        client=client,
    )
    assert resolved["resolution"] == "superseded_b"

    # The external loser was closed through the supersession contract shape:
    # a validity closure plus the memory_superseded event — never a deletion.
    closed = memories.get(database, external.memory_id)
    assert closed.valid_until is not None
    assert not closed.tombstoned
    assert closed.value == "gym on Fridays"
    survivor = memories.get(database, human.memory_id)
    assert survivor.valid_until is None

    types = [event.type for event in events.list_events(database)]
    assert "contradiction_resolved" in types
    assert types.count("memory_deleted") == 0

    (digest_after,) = contradictions.list_digests(database)
    assert digest_after.status == "reviewed"
    assert digest_after.reviewed_at is not None


async def test_kept_both_resolution_changes_no_memory_state(database, client):
    digest, human, external = await _digested_pair(database)
    execute(
        [
            "digest-resolve",
            digest.digest_id,
            human.memory_id,
            external.memory_id,
            "--resolution",
            "kept_both",
        ],
        client=client,
    )
    assert memories.get(database, human.memory_id).valid_until is None
    assert memories.get(database, external.memory_id).valid_until is None
    (item,) = contradictions.list_items(database, digest.digest_id)
    assert item.resolution == "kept_both"


async def test_resolution_transaction_is_atomic(database, monkeypatch):
    digest, human, external = await _digested_pair(database)

    original = events.append

    def failing_append(connection, **kwargs):
        if kwargs.get("event_type") == "contradiction_resolved":
            raise RuntimeError("injected failure")
        return original(connection, **kwargs)

    monkeypatch.setattr(events, "append", failing_append)
    with pytest.raises(RuntimeError):
        contradictions.resolve(
            database,
            digest.digest_id,
            memory_id_a=human.memory_id,
            memory_id_b=external.memory_id,
            resolution="superseded_b",
            trace_id="t",
        )
    monkeypatch.undo()

    # The crash seam rolled the whole resolution back: the loser is still
    # current and the item unresolved.
    assert memories.get(database, external.memory_id).valid_until is None
    (item,) = contradictions.list_items(database, digest.digest_id)
    assert item.resolution is None
    (digest_after,) = contradictions.list_digests(database)
    assert digest_after.status == "open"


async def test_suggestions_are_stored_inert_and_never_applied(database, client):
    digest, human, external = await _digested_pair(database)
    contradictions.set_suggestion(
        database,
        digest.digest_id,
        memory_id_a=human.memory_id,
        memory_id_b=external.memory_id,
        suggestion="superseded_a",
    )

    # The suggestion is visible on the operator surface but triggers nothing:
    # both rows remain current until an explicit operator resolution.
    (digest_row,) = execute(["digest-list"], client=client)
    (item,) = digest_row["items"]
    assert item["suggested_resolution"] == "superseded_a"
    assert item["resolution"] is None
    assert memories.get(database, human.memory_id).valid_until is None
    assert memories.get(database, external.memory_id).valid_until is None

    # And an operator choice contrary to the suggestion wins outright.
    resolved = execute(
        [
            "digest-resolve",
            digest.digest_id,
            human.memory_id,
            external.memory_id,
            "--resolution",
            "kept_both",
        ],
        client=client,
    )
    assert resolved["resolution"] == "kept_both"
    assert memories.get(database, human.memory_id).valid_until is None


async def test_resolution_is_operator_only_and_validated(database, client):
    digest, human, external = await _digested_pair(database)

    # Tool-execution context is forbidden on the resolution surface.
    forbidden = client.post(
        f"/lifecycle/digest/{digest.digest_id}/resolve",
        headers={"x-nous-tool-execution": "1"},
        json={
            "memory_id_a": human.memory_id,
            "memory_id_b": external.memory_id,
            "resolution": "kept_both",
        },
    )
    assert forbidden.status_code == 403

    unknown = client.post(
        f"/lifecycle/digest/{digest.digest_id}/resolve",
        json={
            "memory_id_a": human.memory_id,
            "memory_id_b": external.memory_id,
            "resolution": "deleted_a",
        },
    )
    assert unknown.status_code == 422

    missing = client.post(
        "/lifecycle/digest/dig_missing1/resolve",
        json={
            "memory_id_a": human.memory_id,
            "memory_id_b": external.memory_id,
            "resolution": "kept_both",
        },
    )
    assert missing.status_code == 404

    # Double resolution is rejected.
    first = client.post(
        f"/lifecycle/digest/{digest.digest_id}/resolve",
        json={
            "memory_id_a": human.memory_id,
            "memory_id_b": external.memory_id,
            "resolution": "kept_both",
        },
    )
    assert first.status_code == 200
    second = client.post(
        f"/lifecycle/digest/{digest.digest_id}/resolve",
        json={
            "memory_id_a": human.memory_id,
            "memory_id_b": external.memory_id,
            "resolution": "kept_both",
        },
    )
    assert second.status_code == 409
