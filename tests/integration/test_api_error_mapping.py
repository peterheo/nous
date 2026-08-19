"""The store exceptions the app maps to a status without the route's help.

`harness/api/errors.py` registers one handler per unambiguous store exception,
so a route no longer catches these itself. That moves the mapping away from the
call site, which is the trade the module argues for — but it also means nothing
in the route says what a missing task answers any more. These assertions are
where that now lives.

Every case below returned the same status and the same detail when each route
caught the exception itself, so this is a characterization test: it pins
behavior that predates the handlers, not behavior they introduced.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, ScheduleSettings, Settings
from harness.llm.fake import FakeLLM

OPERATOR = {"X-Operator-Context": "1"}


@pytest.fixture
def client(database) -> TestClient:
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        schedules=ScheduleSettings(enabled=True),
    )
    return TestClient(create_app(settings=settings, database=database, llm=FakeLLM()))


@pytest.mark.parametrize(
    ("method", "path", "status", "detail"),
    [
        ("get", "/task/task_missing", 404, "task not found"),
        ("post", "/task/task_missing/cancel", 404, "task not found"),
        ("delete", "/schedule/sched_missing", 404, "schedule not found"),
        ("post", "/schedule/sched_missing/enable", 404, "schedule not found"),
        ("post", "/schedule/sched_missing/disable", 404, "schedule not found"),
        ("delete", "/template/tmpl_missing", 404, "template not found"),
        ("get", "/memory/mem_missing/provenance", 404, "memory not found"),
        ("delete", "/memory/mem_missing", 404, "memory not found"),
        ("post", "/memory/mem_missing/confirm", 404, "memory not found"),
    ],
)
def test_an_unambiguous_store_exception_maps_without_the_route_catching_it(
    client, method, path, status, detail
):
    response = getattr(client, method)(path)
    assert response.status_code == status
    assert response.json()["detail"] == detail


def test_an_unknown_task_is_a_404_and_not_a_500(client):
    """The failure the handlers exist to prevent.

    A route that never catches TaskNotFound used to surface it as an unhandled
    exception; the point of registering it is that the status is right even
    where no one remembered to write the except clause.
    """
    response = client.get("/task/task_missing")
    assert response.status_code != 500
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/memory/mem_missing/lifecycle", {"status": "stale"}),
        ("/memory/mem_missing/partition", {"partition": "personal"}),
    ],
)
def test_the_operator_only_memory_routes_answer_404_for_a_missing_memory(client, path, payload):
    response = client.post(path, json=payload, headers=OPERATOR)
    assert response.status_code == 404
    assert response.json()["detail"] == "memory not found"


def test_a_lookup_error_that_is_not_a_memory_keeps_its_own_words(client):
    """The case that rules out a global LookupError handler.

    `core.approve` raises a bare LookupError meaning something specific, and
    the route still catches it itself. Registering MemoryNotFound rather than
    LookupError is what lets both answers coexist — a single handler for the
    base class would have flattened this one to "memory not found".
    """
    response = client.post("/core-memory/approve", headers=OPERATOR)
    assert response.status_code == 404
    assert response.json()["detail"] == "no pending core memory"
