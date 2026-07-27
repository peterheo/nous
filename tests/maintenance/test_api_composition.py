"""The API composition seam: services and routers are built independently.

``create_app`` used to be the only way to reach either one, so a change to
route behaviour could only be exercised through a full ASGI application. These
tests pin the two halves separately, and pin the route surface itself so that a
later re-split cannot quietly move, drop, or duplicate a public path.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from harness.api import services as services_module
from harness.api.app import create_app
from harness.api.routers import (
    chat,
    health,
    ingest,
    mcp,
    memory,
    operator,
    schedules,
    tasks,
)
from harness.api.services import Services, build_services
from harness.config import (
    EmbeddingSettings,
    IngestSettings,
    ScheduleSettings,
    ServerSettings,
    Settings,
    WorkspaceSettings,
)
from harness.llm.fake import FakeLLM

ROUTER_MODULES = (health, mcp, schedules, ingest, tasks, memory, operator, chat)


def _paths(routes) -> set[tuple[str, str]]:
    """Flatten a route tree into ``(path, method)`` pairs.

    FastAPI keeps an included router as a single nested node rather than
    splicing its routes into ``app.routes``, so this has to recurse.
    """
    found: set[tuple[str, str]] = set()
    for route in routes:
        included = getattr(route, "original_router", None)
        nested = getattr(route, "routes", None) if included is None else included.routes
        if nested:
            found |= _paths(nested)
            continue
        for method in getattr(route, "methods", ()) or ():
            found.add((route.path, method))
    return found


def _settings(tmp_path) -> Settings:
    return Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
    )


@pytest.fixture
def services(tmp_path, database) -> Services:
    return build_services(settings=_settings(tmp_path), database=database, llm=FakeLLM(8))


def test_services_are_built_without_an_application(services, database):
    """Dependency construction is reachable on its own."""
    assert services.database is database
    assert services.gateway.mcp_manager is services.mcp_manager
    # The worker is wired to the same registry and gateway the routes use, and
    # is not started by construction.
    assert services.worker.agent_registry is services.registry
    assert services.worker.agent_gateway is services.gateway
    assert services.worker.crash_count == 0


def test_building_services_refuses_a_public_bind_without_a_token(tmp_path, database):
    """The refusal happens during dependency construction, before any route."""
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        server=ServerSettings(host="0.0.0.0", bearer_token=""),
    )
    with pytest.raises(ValueError, match="bearer token"):
        build_services(settings=settings, database=database, llm=FakeLLM(8))


def test_each_router_registers_independently(services):
    """A router can be mounted alone, without the rest of the application."""
    for module in ROUTER_MODULES:
        standalone = FastAPI()
        standalone.include_router(module.build_router(services))
        assert _paths(standalone.routes), f"{module.__name__} registered no routes"


def test_the_composed_route_surface_is_the_union_of_the_routers(services, tmp_path, database):
    """No path is lost, added, or served twice by the composed application."""
    app = create_app(settings=_settings(tmp_path), database=database, llm=FakeLLM(8))
    composed = _paths(app.routes)

    from_routers: set[tuple[str, str]] = set()
    for module in ROUTER_MODULES:
        registered = _paths(module.build_router(services).routes)
        overlap = from_routers & registered
        assert not overlap, f"{module.__name__} re-registers {sorted(overlap)}"
        from_routers |= registered

    # FastAPI adds its own docs/openapi routes; every harness path must match.
    docs = {
        (path, method)
        for path in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc")
        for method in ("GET", "HEAD")
    }
    assert from_routers == composed - docs


def test_disabled_feature_routers_still_register_but_refuse(tmp_path, database):
    """The gate is a request-time refusal, not an absent route.

    A missing route would report 404 and read as a wrong URL; the operator
    needs to see that the feature is off.
    """
    settings = Settings(
        workspace=WorkspaceSettings(root=tmp_path / "workspace"),
        embeddings=EmbeddingSettings(dimension=8),
        schedules=ScheduleSettings(enabled=False),
        ingest=IngestSettings(enabled=False),
    )
    with TestClient(create_app(settings=settings, database=database, llm=FakeLLM(8))) as client:
        assert client.get("/schedule").status_code == 409
        assert client.get("/ingest/source").status_code == 409


def test_create_app_holds_no_route_behaviour():
    """``create_app`` is composition: it defines no request handler of its own.

    The one exception is the chat-activity middleware, which is application
    scoped by definition.
    """
    import harness.api.app as app_module

    source = app_module.create_app.__code__
    nested = {
        const.co_name
        for const in source.co_consts
        if hasattr(const, "co_name") and not const.co_name.startswith("__")
    }
    assert nested == {"track_chat_activity"}, nested


def test_services_module_owns_the_mcp_server_config(services, tmp_path):
    """Startup and the MCP router describe a server the same single way."""
    assert hasattr(services_module.Services, "mcp_server_config")
    stdio = services.mcp_server_config(
        type(
            "Row",
            (),
            {
                "transport": "stdio",
                "name": "probe",
                "command": "/bin/true",
                "args": [],
                "env": {},
                "purpose": "test",
                "url": None,
            },
        )()
    )
    assert stdio.state_dir == tmp_path / "workspace" / ".mcp" / "probe"
