"""Companion-scope classing — `BUILD_SPEC_MOBILE.md` §5.1, §6.1 (invariant 9).

A companion credential exists to leave the machine. What bounds it is not the
device but this table: it reaches exactly the routes the mobile spec classes
for it, and every other route — including every route added after this file
was written — refuses in a way that does not admit the route exists.

Five tests rather than the directory's usual one-per-invariant, and the five
are why the budget moves: invariant 9 has five halves that fail
independently. The table is right; the operator surface is invisible; the
classed surface is actually reachable; the schema that would enumerate both
is not served at all; and no configuration that would authenticate an empty
credential can start the process.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.api.dependencies import COMPANION_ROUTES
from harness.config import AgentSettings, EmbeddingSettings, ServerSettings, Settings

OPERATOR_TOKEN = "operator-token-value"
COMPANION_TOKEN = "companion-token-value"

# Starlette's own response for a path that matches no route. An out-of-scope
# refusal must be this and nothing else.
NOT_FOUND_BODY = b'{"detail":"Not Found"}'

# §5.1's table, transcribed independently of the production copy in
# harness/api/dependencies.py. Two copies is the point: a widening has to be
# written twice, and the second time is here, in the adversarial suite.
SPEC_COMPANION_ROUTES = frozenset(
    {
        ("GET", "/health"),
        ("POST", "/chat"),
        ("GET", "/sessions"),
        ("POST", "/task"),
        ("POST", "/task-session"),
        ("GET", "/task/{task_id}"),
        ("GET", "/tasks"),
        ("POST", "/task/{task_id}/confirm"),
        ("POST", "/task/{task_id}/reply"),
        ("POST", "/task/{task_id}/cancel"),
        ("POST", "/voice/transcribe"),
        ("POST", "/voice/speak"),
        ("POST", "/feedback"),
        # §5.1 amended 2026-08-18: four management surfaces, reads and writes.
        ("GET", "/memory"),
        ("POST", "/memory"),
        ("GET", "/memory/{memory_id}/provenance"),
        ("PATCH", "/memory/{memory_id}"),
        ("DELETE", "/memory/{memory_id}"),
        ("POST", "/memory/{memory_id}/confirm"),
        ("POST", "/memory/{memory_id}/lifecycle"),
        ("POST", "/memory/{memory_id}/partition"),
        ("GET", "/core-memory"),
        ("GET", "/core-memory/pending"),
        ("PUT", "/core-memory"),
        ("POST", "/core-memory/approve"),
        ("GET", "/ingest/source"),
        ("POST", "/ingest/source"),
        ("PUT", "/ingest/source/{source_id}/tools"),
        ("POST", "/ingest/source/{source_id}/disable"),
        ("GET", "/ingest/review"),
        ("POST", "/ingest/review/{review_id}/resolve"),
        ("GET", "/grants"),
        ("GET", "/grants/eligibility"),
        ("POST", "/grants"),
        ("POST", "/grants/{grant_id}/revoke"),
        ("POST", "/grants/{grant_id}/reinstate"),
        ("GET", "/lifecycle/report"),
        ("GET", "/lifecycle/digests"),
        ("POST", "/lifecycle/digest/{digest_id}/resolve"),
        ("GET", "/initiative"),
        ("GET", "/initiative/inbox"),
        ("POST", "/initiative/inbox/{message_id}/read"),
        ("POST", "/initiative/mute"),
        ("POST", "/initiative/unmute"),
    }
)

# Every other route the application serves. A new route is operator-only by
# construction; it appears *here* only by a deliberate edit. That edit is the
# moment someone decides its class, which is what makes an unclassed route
# fail CI instead of shipping unexamined.
OPERATOR_ROUTES = frozenset(
    {
        ("DELETE", "/mcp/servers/{name}"),
        ("DELETE", "/schedule/{schedule_id}"),
        ("DELETE", "/template/{template_id}"),
        # Phase 13 §6.1. A device may not decide which directories the system
        # can edit, so registration, listing, and enablement are operator-only
        # and every one of them is invisible to a companion token.
        ("GET", "/code/projects"),
        ("POST", "/code/projects"),
        ("POST", "/code/projects/{project_id}/enable"),
        ("GET", "/code/tasks/{task_id}/diff"),
        ("POST", "/code/tasks/{task_id}/revert"),
        ("GET", "/mcp/servers"),
        ("GET", "/schedule"),
        ("GET", "/template"),
        ("POST", "/grants/corrections"),
        ("POST", "/initiative/classes"),
        ("POST", "/initiative/classes/{class_id}/mute"),
        ("POST", "/initiative/classes/{class_id}/retire"),
        ("POST", "/initiative/classes/{class_id}/unmute"),
        ("POST", "/mcp/servers"),
        ("POST", "/mcp/servers/{name}/ack/{tool_name}"),
        ("POST", "/mcp/servers/{name}/disable"),
        ("POST", "/mcp/servers/{name}/enable"),
        ("POST", "/mcp/servers/{name}/test"),
        ("GET", "/feedback"),
        ("POST", "/feedback/{feedback_id}/escalate"),
        ("POST", "/feedback/{feedback_id}/resolve"),
        # Tool inventory and corpus size are management facts (`/overview`,
        # added alongside the CLI banner/status upgrade); a device credential
        # has no use for either.
        ("GET", "/overview"),
        ("POST", "/schedule"),
        ("POST", "/schedule/{schedule_id}/disable"),
        ("POST", "/schedule/{schedule_id}/enable"),
        ("POST", "/session/{session_id}/partition"),
        ("POST", "/template"),
        ("PUT", "/mcp/servers/{name}/policy/{tool_name}"),
    }
)


def companion_client(database, fake_llm) -> TestClient:
    """A deploy in the posture the phone connects to: always-bearer, two tokens."""
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        server=ServerSettings(
            host="0.0.0.0",
            require_bearer="always",
            bearer_token=OPERATOR_TOKEN,
            companion_token_env="HARNESS_COMPANION_TOKEN",
            companion_token=COMPANION_TOKEN,
        ),
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


def api_routes(app) -> set[tuple[str, str]]:
    """Every (method, path) the app serves, read off the app object itself."""

    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                yield route
            # This FastAPI keeps included routers nested rather than flattened.
            included = getattr(route, "original_router", None)
            if included is not None:
                yield from walk(included.routes)

    return {(method, route.path) for route in walk(app.routes) for method in route.methods}


def concrete(path: str) -> str:
    """Fill path parameters. The value never matters: classing runs first."""
    parts = ("probe" if part.startswith("{") else part for part in path.strip("/").split("/"))
    return "/" + "/".join(parts)


def test_the_companion_table_is_the_spec_table_and_every_route_is_classed(database, fake_llm):
    client = companion_client(database, fake_llm)

    assert COMPANION_ROUTES == SPEC_COMPANION_ROUTES
    assert api_routes(client.app) == OPERATOR_ROUTES | SPEC_COMPANION_ROUTES


def test_a_companion_token_cannot_tell_an_operator_route_from_a_missing_one(database, fake_llm):
    client = companion_client(database, fake_llm)
    headers = {"authorization": f"Bearer {COMPANION_TOKEN}"}

    absent = client.get("/no-such-route", headers=headers)
    assert absent.status_code == 404

    for method, path in sorted(OPERATOR_ROUTES):
        response = client.request(method, concrete(path), headers=headers)
        assert response.status_code == 404, f"{method} {path} was reachable"
        assert response.content == NOT_FOUND_BODY, f"{method} {path} identified itself"
        assert response.headers["content-type"] == absent.headers["content-type"]
        assert response.content == absent.content


def test_a_companion_token_reaches_every_classed_route(database, fake_llm):
    client = companion_client(database, fake_llm)
    headers = {"authorization": f"Bearer {COMPANION_TOKEN}"}

    # Getting *past* classing is the guarantee; what the endpoint then says
    # about a missing body or an unknown id is not this test's business. Only
    # the generic 404 would mean the route was refused as out of scope.
    for method, path in sorted(SPEC_COMPANION_ROUTES):
        response = client.request(method, concrete(path), headers=headers)
        assert response.content != NOT_FOUND_BODY, f"{method} {path} was refused"

    # ...and the reachability is not vacuous.
    assert client.get("/health", headers=headers).status_code == 200
    created = client.post("/task", json={"goal": "Read the notes"}, headers=headers)
    assert created.status_code == 200
    task_id = created.json()["task_id"]
    assert client.get(f"/task/{task_id}", headers=headers).status_code == 200


def test_a_companion_token_cannot_bind_a_task_to_a_source_tree(database, fake_llm):
    """Route classing is coarse — a route is in the table or it is not — and
    `POST /task` has to stay in it, because creating tasks is what the phone is
    for (MB7). Phase 13 §6.6 adds a field to that route which is a management
    act: binding a task to a project is what lets it edit source. The field is
    refused for a companion credential while the route itself stays reachable,
    which is a distinction the table alone cannot make.
    """
    client = companion_client(database, fake_llm)
    companion = {"authorization": f"Bearer {COMPANION_TOKEN}"}
    operator = {"authorization": f"Bearer {OPERATOR_TOKEN}"}

    refused = client.post(
        "/task", json={"goal": "edit the harness", "project_id": "project_abc"}, headers=companion
    )
    assert refused.status_code == 403
    assert refused.content != NOT_FOUND_BODY, "the route itself stays reachable"

    # ...and the reachability of the ordinary field is not vacuous: the same
    # credential creates an ordinary task without one.
    allowed = client.post("/task", json={"goal": "what is the weather"}, headers=companion)
    assert allowed.status_code == 200
    assert allowed.json()["project_id"] is None

    # The operator is refused too, but for the honest reason — the capability
    # is off — rather than by credential class.
    operator_refused = client.post(
        "/task", json={"goal": "edit the harness", "project_id": "project_abc"}, headers=operator
    )
    assert operator_refused.status_code == 409


def test_the_api_schema_is_not_served_to_anyone(database, fake_llm):
    """FastAPI mounts /openapi.json and /docs outside the dependency chain, so
    they answered every caller unauthenticated. A schema that lists every
    management route defeats the classing above; the surface is removed, not
    guarded."""
    client = companion_client(database, fake_llm)

    for path in ("/openapi.json", "/docs", "/redoc"):
        for headers in (
            {},
            {"authorization": f"Bearer {COMPANION_TOKEN}"},
            {"authorization": f"Bearer {OPERATOR_TOKEN}"},
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 404
            assert response.content == NOT_FOUND_BODY


@pytest.mark.parametrize(
    ("host", "require_bearer", "companion_env", "companion_token", "expected"),
    [
        # A companion credential without always-bearer would be enforced only
        # by the bind address it does not control.
        ("127.0.0.1", "auto", "HARNESS_COMPANION_TOKEN", "value", "require_bearer"),
        # Always-bearer with nothing to compare against.
        ("127.0.0.1", "always", "", "", "no bearer token"),
        # Configured but unexported: the expected credential becomes "Bearer ",
        # which a request can present literally.
        ("127.0.0.1", "always", "HARNESS_COMPANION_TOKEN", "", "is empty"),
    ],
)
def test_an_unsafe_token_configuration_refuses_to_start(
    database, fake_llm, host, require_bearer, companion_env, companion_token, expected
):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        server=ServerSettings(
            host=host,
            require_bearer=require_bearer,
            bearer_token="" if expected == "no bearer token" else OPERATOR_TOKEN,
            companion_token_env=companion_env,
            companion_token=companion_token,
        ),
    )

    with pytest.raises(ValueError, match=expected):
        create_app(settings=settings, database=database, llm=fake_llm)
