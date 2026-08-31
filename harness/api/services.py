"""Runtime dependencies shared by the HTTP routers.

``create_app`` composes an application out of one :class:`Services` value. The
container exists so that a router declares what it needs by naming a field
rather than by closing over whatever ``create_app`` happened to have in scope,
and so that dependency construction can be exercised without building an ASGI
application at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from harness.config import Settings
from harness.jobs.worker import ActivityTracker, Worker
from harness.llm.client import LLMProvider
from harness.mcp.manager import MCPManager, ServerConfig
from harness.store import mcp as mcp_store
from harness.store.db import Database, initialize_vector
from harness.tools.builtin import build_registry
from harness.tools.external import register_external_tools
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry
from harness.voice import VoiceClient


@dataclass(frozen=True)
class Services:
    """Every long-lived object a router or the lifespan may need."""

    settings: Settings
    database: Database
    llm: LLMProvider
    registry: ToolRegistry
    gateway: ToolGateway
    mcp_manager: MCPManager
    worker: Worker
    activity: ActivityTracker
    voice: VoiceClient

    def mcp_server_config(self, server: mcp_store.MCPServer) -> ServerConfig:
        """Describe a stored MCP server to the manager using live settings."""
        if server.transport == "http":
            return ServerConfig.http(
                server.name,
                server.url or "",
                purpose=server.purpose,
                timeout_s=self.settings.mcp.default_timeout_s,
            )
        return ServerConfig.stdio(
            server.name,
            server.command or "",
            server.args,
            env=server.env,
            purpose=server.purpose,
            state_dir=self.settings.workspace.root / ".mcp" / server.name,
            timeout_s=self.settings.mcp.default_timeout_s,
        )


def build_services(
    *,
    settings: Settings,
    database: Database,
    llm: LLMProvider,
    mcp_manager: MCPManager | None = None,
    voice_transport=None,
) -> Services:
    """Construct the runtime graph: registry, gateway, MCP manager, worker.

    Raises ``ValueError`` when the server would bind beyond localhost without a
    bearer token — refusing to start is the only safe answer, and it must
    happen before anything is initialized.
    """
    server = settings.server
    always = server.require_bearer == "always"
    if server.host != "127.0.0.1" and not server.bearer_token:
        raise ValueError(
            f"server.host is {server.host!r} but no bearer token is set; "
            f"export {server.bearer_token_env} before binding beyond localhost"
        )
    if always and not server.bearer_token:
        raise ValueError(
            "server.require_bearer is 'always' but no bearer token is set; "
            f"export {server.bearer_token_env}"
        )
    if server.companion_token_env:
        if not always:
            raise ValueError(
                f"server.companion_token_env is {server.companion_token_env!r} but "
                f"server.require_bearer is {server.require_bearer!r}; a companion "
                "credential requires require_bearer = 'always'"
            )
        if not server.companion_token:
            raise ValueError(
                f"server.companion_token_env names {server.companion_token_env} but "
                "that variable is empty; export it or clear companion_token_env"
            )

    initialize_vector(database, settings.embeddings.dimension)

    activity = ActivityTracker()
    registry = build_registry(
        write_file_max_bytes=settings.agent.write_file_max_bytes,
        allowed_hosts=settings.egress.allowed_hosts,
        code_enabled=settings.code.enabled,
        command_timeout_s=settings.code.command_timeout_s,
        command_output_limit_bytes=settings.code.command_output_limit_bytes,
    )
    if settings.egress.allowed_hosts:
        fallback_host = settings.egress.allowed_hosts[0]
        register_external_tools(
            registry,
            search_host=settings.providers.search_host or fallback_host,
            reminder_host=settings.providers.reminder_host or fallback_host,
        )
    gateway = ToolGateway(
        database,
        registry,
        settings.workspace.root,
        egress_settings=settings.egress,
        credential_settings=settings.credentials,
        max_observation_redactions=settings.egress.max_observation_redactions,
        grants_settings=settings.grants,
    )
    mcp_manager = mcp_manager or MCPManager(
        settings.mcp,
        database=database,
        registry=registry,
        egress=gateway.egress,
    )
    gateway.mcp_manager = mcp_manager
    worker = Worker(
        database,
        llm,
        activity=activity,
        idle_seconds=settings.jobs.idle_seconds_before_p2,
        max_attempts=settings.jobs.max_attempts,
        retry_backoff_s=settings.jobs.retry_backoff_s,
        embedding_dimension=settings.embeddings.dimension,
        embedding_document_prefix=settings.embeddings.document_prefix,
        recent_turn_budget=settings.context.recent_turns,
        consolidation_trigger_sessions=settings.consolidation.trigger_after_sessions,
        core_memory_budget=settings.context.core_memory,
        large_diff_fraction=settings.consolidation.large_diff_fraction,
        agent_registry=registry,
        agent_gateway=gateway,
        context_settings=settings.context,
        agent_memory_settings=settings.memory,
        artifact_memory_settings=settings.artifact_memory,
        ingest_settings=settings.ingest,
        code_settings=settings.code,
        working_memory_settings=settings.working_memory,
        embedding_query_prefix=settings.embeddings.query_prefix,
        workspace=settings.workspace.root,
        schedule_settings=settings.schedules,
        scheduled_budget_defaults=settings.scheduled_budget_snapshot(),
        lifecycle_settings=settings.lifecycle,
        reflection_settings=settings.reflection,
        initiative_settings=settings.initiative,
        maintenance_interval_s=settings.jobs.maintenance_interval_s,
    )
    return Services(
        settings=settings,
        database=database,
        llm=llm,
        registry=registry,
        gateway=gateway,
        mcp_manager=mcp_manager,
        worker=worker,
        activity=activity,
        voice=VoiceClient(settings.voice, transport=voice_transport),
    )
