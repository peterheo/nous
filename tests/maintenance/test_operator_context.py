"""Plan item 1.3: the operator-context guard covers every state-changing route.

Before this, ``POST/PATCH/DELETE /memory``, ``PUT /core-memory`` and — most
importantly — ``POST /task/{id}/confirm`` were reachable from a declared tool
execution context, while their siblings were not. Confirmation is the human act
in the design; nothing that calls itself a tool may perform it.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, Settings, WorkspaceSettings
from harness.llm.fake import FakeLLM

TOOL_HEADER = {"x-nous-tool-execution": "task_1"}


@pytest.fixture
def client(tmp_path, database):
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
    )
    with TestClient(create_app(settings=settings, database=database, llm=FakeLLM(8))) as client:
        yield client


@pytest.fixture
def memory_id(client) -> str:
    response = client.post("/memory", json={"subject_key": "profile.city", "value": "Seoul"})
    assert response.status_code == 200
    return response.json()["memory_id"]


def _requests(memory_id: str) -> list[tuple[str, str, dict | None]]:
    return [
        ("post", "/memory", {"subject_key": "profile.pet", "value": "cat"}),
        ("patch", f"/memory/{memory_id}", {"value": "Busan"}),
        ("delete", f"/memory/{memory_id}", None),
        ("post", f"/memory/{memory_id}/lifecycle", {"status": "stale"}),
        ("post", f"/memory/{memory_id}/partition", {"partition": "work"}),
        ("post", f"/memory/{memory_id}/confirm", None),
        ("put", "/core-memory", {"content": "The user lives in Seoul."}),
        ("post", "/core-memory/approve", None),
        ("post", "/task/task_00000001/confirm", {"action_id": "action_00000001"}),
    ]


def test_every_state_changing_route_refuses_a_tool_execution_context(client, memory_id):
    for method, path, payload in _requests(memory_id):
        response = getattr(client, method)(
            path, headers=TOOL_HEADER, **({"json": payload} if payload is not None else {})
        )
        assert response.status_code == 403, f"{method.upper()} {path} is reachable from a tool"
        assert response.json()["detail"] == "tool execution context is forbidden"


def test_the_same_routes_work_without_the_header(client, memory_id):
    """The guard rejects the declared context, not the operator."""
    for method, path, payload in _requests(memory_id):
        response = getattr(client, method)(
            path, **({"json": payload} if payload is not None else {})
        )
        assert response.status_code != 403, f"{method.upper()} {path} rejected the operator"
