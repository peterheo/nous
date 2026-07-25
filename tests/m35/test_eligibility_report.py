"""M35 acceptance: the eligibility report is operator-only and lists exactly
the qualifying pairs (PHASE9 §6.2, §6.5).

Eligibility unlocks nothing by itself: it makes a pair *visible* here. Grant
creation is M36 and deliberately has no surface yet.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.cli.grants import execute
from harness.config import EmbeddingSettings, GrantsSettings, Settings, WorkspaceSettings
from harness.llm.fake import FakeLLM
from harness.store import events, grants

CALENDAR = "mcp.gcal.list_events"
SEARCH = "mcp.exa.search"


@pytest.fixture
def client(tmp_path, database):
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        grants=GrantsSettings(eligibility_min_clean=3, eligibility_min_days=2),
    )
    with TestClient(create_app(settings=settings, database=database, llm=FakeLLM())) as client:
        yield client


def _seed_eligible(seed_action):
    for day in (10, 11, 12):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )


def test_report_lists_exactly_the_qualifying_pairs(client, seed_action):
    _seed_eligible(seed_action)
    seed_action(tool_id=SEARCH, arguments={"query": "weather"}, created_at="2026-07-10T00:00:00Z")

    report = execute(["report"], client=client)

    eligible = [row for row in report["pairs"] if row["eligible"]]
    assert [row["tool_id"] for row in eligible] == [CALENDAR]
    assert eligible[0]["clean"] == 3
    assert eligible[0]["span_days"] == 2.0
    # The ineligible pair is still reported, so the operator sees progress.
    assert any(row["tool_id"] == SEARCH and not row["eligible"] for row in report["pairs"])


def test_report_never_carries_argument_values(client, seed_action):
    _seed_eligible(seed_action)
    seed_action(
        tool_id=SEARCH,
        arguments={"query": "secret-project-atlas"},
        created_at="2026-07-10T00:00:00Z",
    )
    report = execute(["report"], client=client)
    assert "secret-project-atlas" not in str(report)
    assert all("arguments" not in row for row in report["pairs"])
    assert all(len(row["shape_sha256"]) == 64 for row in report["pairs"])


def test_eligibility_emits_no_grant_and_no_authority(client, seed_action, database):
    """§9: eligibility never creates, widens, or reinstates a grant."""
    _seed_eligible(seed_action)
    execute(["report"], client=client)

    assert grants.list_grants(database) == []
    types = {event.type for event in events.list_events(database)}
    assert "grant_created" not in types
    assert "grant_matched" not in types


def test_correction_round_trips_through_the_operator_cli(client, seed_action, database):
    action_id = seed_action(
        tool_id=CALENDAR,
        arguments={"calendar_id": "primary"},
        created_at="2026-07-10T00:00:00Z",
    )
    recorded = execute(["correct", action_id, "--kind", "undo"], client=client)

    assert recorded["action_id"] == action_id
    assert recorded["kind"] == "undo"
    assert [c.kind for c in grants.list_corrections(database, action_id=action_id)] == ["undo"]


def test_correction_of_an_unknown_action_is_refused(client):
    response = client.post("/grants/corrections", json={"action_id": "action_x", "kind": "undo"})
    assert response.status_code == 404


def test_unknown_correction_kind_is_refused(client, seed_action):
    action_id = seed_action(
        tool_id=CALENDAR,
        arguments={"calendar_id": "primary"},
        created_at="2026-07-10T00:00:00Z",
    )
    response = client.post("/grants/corrections", json={"action_id": action_id, "kind": "approve"})
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("get", "/grants/eligibility", None),
        ("post", "/grants/corrections", {"action_id": "action_00000001", "kind": "undo"}),
    ],
)
def test_tool_execution_context_cannot_reach_the_grant_surface(client, method, path, payload):
    """§6.5 and the Phase 5/6 operator-surface rule: never model-reachable."""
    response = getattr(client, method)(
        path, headers={"x-nous-tool-execution": "1"}, **({"json": payload} if payload else {})
    )
    assert response.status_code == 403
