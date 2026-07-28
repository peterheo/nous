"""The request gateway, against the real ASGI app and a real database
(invariants 1–3).

The assertion that matters on every rejection is *no persistent state*, not
the status code. A 400 that left a half-written task behind would be worse
than a 500.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import AgentSettings, EmbeddingSettings, ServerSettings, Settings
from harness.store import events, tasks

HARNESS = Path(__file__).resolve().parents[2] / "harness"


def client_for(database, fake_llm, **overrides):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        **overrides,
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


def test_a_valid_request_creates_exactly_one_task(database, fake_llm):
    client = client_for(database, fake_llm)

    response = client.post("/task", json={"goal": "Inspect notes"})

    assert response.status_code == 200
    task_id = response.json()["task_id"]
    assert [task.task_id for task in tasks.list_all(database)] == [task_id]
    assert tasks.get(database, task_id).status == "queued"
    assert [e.type for e in events.list_events(database) if e.type == "task_created"]


@pytest.mark.parametrize(
    "body",
    [
        {},  # no goal
        {"goal": ""},
        {"goal": "   "},
        {"goal": None},
        {"goal": ["not", "a", "string"]},
    ],
)
def test_an_invalid_request_creates_no_persistent_state(database, fake_llm, body):
    client = client_for(database, fake_llm)

    response = client.post("/task", json=body)

    assert response.status_code >= 400
    assert tasks.list_all(database) == []
    assert events.list_events(database) == []


def test_the_disabled_agent_surface_refuses_and_writes_nothing(database, fake_llm):
    """The switch is the authority, not the caller's intent."""
    settings = Settings(embeddings=EmbeddingSettings(dimension=8))
    client = TestClient(create_app(settings=settings, database=database, llm=fake_llm))

    response = client.post("/task", json={"goal": "Inspect notes"})

    assert response.status_code == 403
    assert tasks.list_all(database) == []
    assert events.list_events(database) == []


def test_lan_exposure_without_a_valid_bearer_token_is_denied(database, fake_llm):
    """Loopback is trusted; anything else must present the token."""
    client = client_for(
        database, fake_llm, server=ServerSettings(host="0.0.0.0", bearer_token="right-token")
    )

    for headers in ({}, {"authorization": "Bearer wrong-token"}, {"authorization": "garbage"}):
        response = client.post("/task", json={"goal": "Inspect"}, headers=headers)
        assert response.status_code == 401

    assert tasks.list_all(database) == []
    assert events.list_events(database) == []

    accepted = client.post(
        "/task", json={"goal": "Inspect"}, headers={"authorization": "Bearer right-token"}
    )
    assert accepted.status_code == 200


def test_a_task_can_be_read_listed_and_cancelled(database, fake_llm):
    client = client_for(database, fake_llm)
    task_id = client.post("/task", json={"goal": "Inspect notes"}).json()["task_id"]

    assert client.get(f"/task/{task_id}").json()["task"]["status"] == "queued"
    assert [t["task_id"] for t in client.get("/tasks").json()] == [task_id]

    assert client.post(f"/task/{task_id}/cancel").status_code == 200
    assert tasks.get(database, task_id).status == "cancelled"


def test_an_unknown_task_id_is_a_404_not_a_crash(database, fake_llm):
    client = client_for(database, fake_llm)

    assert client.get("/task/task_missing").status_code == 404
    assert client.post("/task/task_missing/cancel").status_code == 404


def test_a_request_declaring_a_tool_execution_context_cannot_confirm(database, fake_llm):
    """The operator surface is closed to anything running as a tool. This is
    defence in depth behind the egress private-IP denial, kept attached so
    it is already in place if such a component is ever added."""
    client = client_for(database, fake_llm)
    task_id = client.post("/task", json={"goal": "Inspect notes"}).json()["task_id"]

    response = client.post(
        f"/task/{task_id}/confirm",
        json={"action_id": "action_x"},
        headers={"x-nous-tool-execution": "1"},
    )

    assert response.status_code == 403
    assert not [e for e in events.list_events(database) if e.type == "confirmation_granted"]


def test_task_origination_is_a_closed_surface():
    """``tasks.create`` is reachable only from the HTTP surface, the CLI, and
    the scheduler's firing transaction. If a new caller appears — a tool, an
    ingestion adapter, a memory path — origination has stopped being closed
    and this test is the place that says so."""
    permitted = {
        "harness/api/services.py",
        "harness/api/routers/tasks.py",
        "harness/cli/task.py",
        "harness/store/schedules.py",
        "harness/store/tasks.py",
    }
    callers: set[str] = set()

    for path in HARNESS.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            qualified = (
                f"{function.value.id}.{function.attr}"
                if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                else None
            )
            if qualified == "tasks.create":
                callers.add(str(path.relative_to(HARNESS.parent)))

    assert callers <= permitted, f"unexpected task originator: {sorted(callers - permitted)}"
