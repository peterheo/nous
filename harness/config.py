"""Load and validate ``config.toml``."""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ServerSettings(_Config):
    host: str = "127.0.0.1"
    port: int = Field(default=8321, ge=1, le=65535)
    bearer_token_env: str = "HARNESS_TOKEN"
    bearer_token: str = Field(default="", exclude=True, repr=False)
    # "auto" keys enforcement to the bind address (the M2 rule, and the
    # shipped default). "always" enforces on every route regardless, which is
    # what a tailscale-served deploy needs: the proxy reaches the localhost
    # bind, so the bind address stops describing who can reach it.
    require_bearer: Literal["auto", "always"] = "auto"
    companion_token_env: str = ""
    companion_token: str = Field(default="", exclude=True, repr=False)


class LLMSettings(_Config):
    base_url: str = "http://127.0.0.1:11434"
    model: str = "local"
    timeout_s: float = Field(default=120, gt=0)
    max_output_tokens_chat: int = Field(default=2048, gt=0)
    max_output_tokens_control: int = Field(default=300, gt=0)
    # Room for a reasoning model's thinking, added on top of every output
    # budget rather than taken out of one. A thinking model spends the same
    # `max_tokens` on reasoning that it spends on the answer, so a cap sized
    # for content alone is spent before the content starts: on 2026-08-10 the
    # 900-token plan cap went entirely to reasoning and returned empty
    # content, which the planner could only report as a schema failure.
    # Keeping this separate is what preserves the meaning of the budgets it
    # supplements — `max_output_tokens_plan` in particular is also the
    # P4_TOKEN_BUDGET limit on how long a plan may *be* (agent/plan.py), so
    # inflating it to fit reasoning would silently license longer plans.
    # Default 0: a non-thinking model must see byte-identical requests.
    reasoning_headroom_tokens: int = Field(default=0, ge=0)
    # Per-request reasoning for project (Phase 13) tasks only. "none" means no
    # reasoning_effort is sent and the request is byte-identical to today's.
    project_reasoning_effort: Literal["none", "low", "medium", "xhigh"] = "none"
    # Headroom added on top of the content budget for project tasks when
    # project_reasoning_effort != "none".
    project_reasoning_headroom_tokens: int = Field(default=4096, ge=0)


class EmbeddingSettings(_Config):
    base_url: str = "http://127.0.0.1:11435"
    dimension: int = Field(default=768, gt=0)
    timeout_s: float = Field(default=30, gt=0)
    # Model-specific task prefixes (e.g. nomic-embed's "search_query: " /
    # "search_document: "). Empty means the raw text is embedded.
    query_prefix: str = ""
    document_prefix: str = ""


class VoiceSettings(_Config):
    """Local speech-engine boundary; disabled deployments need no engines."""

    enabled: bool = False
    stt_base_url: str = "http://peter-sys:8892"
    tts_base_url: str = "http://peter-sys:8893"
    max_audio_seconds: int = Field(default=120, gt=0)
    max_audio_bytes: int = Field(default=8_000_000, gt=0)
    max_tts_chars: int = Field(default=4_000, gt=0)
    timeout_s: float = Field(default=60, gt=0)


class ContextSettings(_Config):
    total_budget: int = Field(default=24000, gt=0)
    core_memory: int = Field(default=1500, ge=0)
    session_summary: int = Field(default=1200, ge=0)
    recent_turns: int = Field(default=8000, ge=0)
    retrieval: int = Field(default=800, ge=0)
    # Results of tasks this conversation started (§6.2, amended 2026-08-09).
    task_results: int = Field(default=1200, ge=0)
    current_request_reserved: int = Field(default=4000, ge=0)
    observation_cap: int = Field(default=1200, ge=0)
    working_memory: int = Field(default=900, ge=0)


class MemorySettings(_Config):
    retrieval_k_lexical: int = Field(default=20, gt=0)
    retrieval_k_vector: int = Field(default=20, gt=0)
    rrf_k: int = Field(default=60, gt=0)
    max_injected: int = Field(default=8, ge=0)
    # How many of those slots ingested external content may hold before the
    # rest of it is deferred to the backfill pass. None disables the cap and
    # restores the single-pass selection exactly. It is a crowd-out limit, not
    # a recall limit: unfilled slots are still handed back to the deferred
    # external rows in fused order (§6.3 amendment 2026-08-18).
    max_injected_external: int | None = Field(default=3, ge=0)
    max_vector_distance: float | None = Field(default=None, gt=0)
    relevance_judge_enabled: bool = False


class JobSettings(_Config):
    idle_seconds_before_p2: float = Field(default=10, ge=0)
    max_attempts: int = Field(default=4, gt=0)
    # Retry n waits retry_backoff_s * 2**(n-1), so four attempts span 56s. The
    # number that matters is a llama.cpp cold start: loading Qwen3.6-27B took
    # 32s from process start to serving on 2026-08-06, and every request inside
    # that window returns 503. The previous setting — two attempts, no delay —
    # spent both on the next 250ms poll and killed `task_a86c2e43` 1.5s in.
    # Re-measured on the Qwen3.8-27B swap (2026-08-14) and unchanged at ~30s,
    # which is what that instruction to re-measure on a model change asked for.
    # Still provisional: two measurements on one host, same quantization and
    # window both times.
    retry_backoff_s: float = Field(default=8.0, ge=0)
    # The maintenance scan runs at most this often. Summaries and consolidation
    # are minutes-scale processes; the idle worker used to re-scan every session
    # ever created on every 250 ms poll tick, inside a write lock.
    maintenance_interval_s: float = Field(default=30, ge=0)


class ConsolidationSettings(_Config):
    trigger_after_sessions: int = Field(default=3, gt=0)
    large_diff_fraction: float = Field(default=0.30, ge=0, le=1)


class WorkspaceSettings(_Config):
    root: Path = Path("~/harness-workspace")


class AgentSettings(_Config):
    enabled: bool = False
    max_steps: int = Field(default=20, gt=0)
    max_tool_calls: int = Field(default=30, gt=0)
    max_consecutive_failures: int = Field(default=3, gt=0)
    max_plan_revisions: int = Field(default=3, ge=0)
    # Dispatch *decisions*, not actions: a parallel batch is one decision, so a
    # wide legitimate fan-out cannot trip this. Six sits strictly above the
    # highest legitimate count measured (five `create_event` calls for five
    # distinct trips) and below the rephrasing loops it exists for — nine and
    # eight `web_search` decisions on one step, both ending in a failed or
    # 100-second task. Fitted to ten samples; revisit as more accumulate.
    max_step_tool_dispatches: int = Field(default=6, gt=0)
    task_deadline_s: int = Field(default=1800, gt=0)
    max_output_tokens_plan: int = Field(default=900, gt=0)
    max_output_tokens_decision: int = Field(default=400, gt=0)
    # The finish decision is the only one whose payload is prose for the user
    # rather than a small control object, so it is budgeted like chat. Sized at
    # the decision cap it truncated real answers mid-string: a 37-event weekly
    # summary needed 856 completion tokens against 400 (live, 2026-07-25).
    max_output_tokens_finish: int = Field(default=2048, gt=0)
    max_output_tokens_mutation: int = Field(default=4000, gt=0)
    write_file_max_bytes: int = Field(default=262144, gt=0)

    def budget_snapshot(self) -> dict[str, int]:
        """Return the immutable execution limits persisted with a task."""
        return {
            "max_steps": self.max_steps,
            "max_tool_calls": self.max_tool_calls,
            "max_consecutive_failures": self.max_consecutive_failures,
            "max_plan_revisions": self.max_plan_revisions,
            "max_step_tool_dispatches": self.max_step_tool_dispatches,
            "task_deadline_s": self.task_deadline_s,
            "max_output_tokens_plan": self.max_output_tokens_plan,
            "max_output_tokens_decision": self.max_output_tokens_decision,
            "max_output_tokens_finish": self.max_output_tokens_finish,
            "max_output_tokens_mutation": self.max_output_tokens_mutation,
            "write_file_max_bytes": self.write_file_max_bytes,
        }


class EgressSettings(_Config):
    enabled: bool = False
    allowed_hosts: tuple[str, ...] = ()
    # Hosts ratified to resolve into the tailnet (RFC 6598 CGNAT and
    # Tailscale's IPv6 prefix), which is otherwise denied because Python's
    # `ipaddress` does not classify CGNAT as private. Each entry is a specific
    # operator-recorded destination and must also appear in `allowed_hosts`;
    # membership here grants nothing on its own. Defaults empty, so a
    # deployment that does not need the tailnet cannot reach it.
    tailnet_hosts: tuple[str, ...] = ()
    max_observation_redactions: int = Field(default=10, ge=0)

    @model_validator(mode="after")
    def _ratified_hosts_are_allowlisted(self) -> EgressSettings:
        """A ratified host that is not allowlisted is inert, not permissive —
        the name-level check denies it first. Failing at load anyway, because
        an operator who wrote it there believes the host is reachable, and
        discovering otherwise at the first reminder is worse than at boot.
        """
        orphaned = sorted(set(self.tailnet_hosts) - set(self.allowed_hosts))
        if orphaned:
            raise ValueError(f"tailnet_hosts not in allowed_hosts: {', '.join(orphaned)}")
        return self


class ProviderSettings(_Config):
    search_host: str = ""
    reminder_host: str = ""


class CredentialSettings(_Config):
    keychain_service_prefix: str = "nous-harness"
    source: str = "keychain"
    file_root: str | None = None


class MCPSettings(_Config):
    enabled: bool = False
    default_timeout_s: float = Field(default=30.0, gt=0)
    default_output_limit_bytes: int = Field(default=200_000, gt=0)
    max_tools_per_server: int = Field(default=64, gt=0)
    description_max_chars: int = Field(default=200, gt=0)
    schema_max_bytes: int = Field(default=16_384, gt=0)
    # Consecutive unreachable-upstream calls before a server's tools are
    # withdrawn from the catalog. Below `max_consecutive_failures` (3) so a
    # dead backend stops costing task strikes before it kills the task.
    unreachable_call_limit: int = Field(default=2, gt=0)


class ScheduleSettings(_Config):
    enabled: bool = False
    max_fires_per_day: int = Field(default=12, gt=0)
    catch_up_grace_s: int = Field(default=3600, ge=0)
    default_task_deadline_s: int = Field(default=3600, gt=0)


class IngestSettings(_Config):
    enabled: bool = False
    max_items_per_run: int = Field(default=50, gt=0)
    max_new_memories_per_run: int = Field(default=20, gt=0)
    default_sensitivity: str = Field(default="personal", pattern="^(public|personal|sensitive)$")


class LifecycleSettings(_Config):
    # Every numeric value here is a provisional placeholder adopted by the
    # 2026-07-24 entry-gate waiver (DECISIONS.md); each must be confirmed or
    # replaced against the real corpus before `enabled` may ever be true.
    enabled: bool = False
    default_validity_class: str = Field(default="durable", pattern="^(durable|seasonal|volatile)$")
    volatile_horizon_days: int = Field(default=30, gt=0)
    seasonal_horizon_days: int = Field(default=180, gt=0)
    staleness_halflife_days: int = Field(default=90, gt=0)
    digest_max_items: int = Field(default=20, gt=0)
    partition_default: str = Field(default="personal", pattern="^(personal|work)$")


class CodeSettings(_Config):
    # Phase 13 §4. Deploy-time defaults only: projects and their protected
    # globs are runtime state in `code_projects` and MUST NOT appear here.
    # There is deliberately no `sandbox = ` key — one containment, no
    # selectable alternative, because a setting that names a weaker one is the
    # fallback §9 forbids.
    enabled: bool = False
    max_commands_per_task: int = Field(default=20, gt=0)
    command_timeout_s: int = Field(default=300, gt=0)
    command_output_limit_bytes: int = Field(default=200_000, gt=0)


class GrantsSettings(_Config):
    # Phase 9 §4. Every numeric value is a provisional placeholder: the M34
    # entry disposition (DECISIONS.md 2026-07-25) measured 0 of 30 unattended
    # scheduled fires and could not measure a correction rate at all, so these
    # are shipped defaults only. `enabled` gates the M36 standing path, which
    # does not exist yet; in M35 the switch is inert by construction.
    enabled: bool = False
    eligibility_min_clean: int = Field(default=30, gt=0)
    eligibility_min_days: int = Field(default=14, gt=0)
    eligibility_max_corrections: int = Field(default=0, ge=0)
    default_daily_budget: int = Field(default=5, gt=0)
    global_daily_standing_cap: int = Field(default=20, gt=0)


_CLOCK_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class InitiativeSettings(_Config):
    """Phase 11 operator-initiative limits."""

    enabled: bool = False
    quiet_hours: tuple[str, str] = ("22:30", "07:30")
    global_daily_budget: int = Field(default=6, gt=0)
    default_class_daily_budget: int = Field(default=2, gt=0)
    inbox_retention_days: int = Field(default=90, gt=0)

    @model_validator(mode="after")
    def _valid_quiet_hours(self) -> InitiativeSettings:
        if len(self.quiet_hours) != 2 or any(
            _CLOCK_TIME.fullmatch(value) is None for value in self.quiet_hours
        ):
            raise ValueError("quiet_hours must contain two HH:MM values")
        if self.quiet_hours[0] == self.quiet_hours[1]:
            raise ValueError("quiet_hours start and end must differ")
        return self


class ReflectionSettings(_Config):
    """Phase 12 §4. Dormant landing: zero shipped watch rows.

    Every number here is a provisional placeholder until the M46 re-ratification
    confirms or replaces it (spec header).
    """

    enabled: bool = False
    posture_cadence_days: int = Field(default=7, gt=0)
    # How often the worker enqueues the posture computation, in seconds. Kept
    # separate from the cadence above, which is what the report measures against.
    posture_computation_interval_s: int = Field(default=604_800, gt=0)
    draft_max_bytes: int = Field(default=65536, gt=0)
    # Composition is refused past this, so an unread inventory stops the machine
    # producing more of what nobody has read yet.
    max_open_drafts: int = Field(default=5, gt=0)


class ChatSettings(_Config):
    """Whether a chat turn may start a task (DECISIONS.md 2026-08-09).

    Off is the shipped default and is byte-identical to the pre-amendment
    turn. The cap is per conversation rather than per day: it bounds what one
    session has in the queue at once, which is the bound that matters when the
    thing being bounded is a model deciding. Concurrency, not history — a
    settled task releases its slot (DECISIONS.md 2026-08-15).
    """

    auto_task: bool = False
    auto_task_max_per_session: int = Field(default=3, gt=0)
    # How many tool calls one turn may make (§6.1 step 6, amended 2026-08-09).
    # Bounded because the turn is synchronous: each round is a model call plus
    # a tool call inside §7's p95 latency budget, so this is a latency ceiling
    # as much as a spend one.
    max_tool_rounds: int = Field(default=3, gt=0, le=8)
    # How long a turn that started a task waits for it before answering
    # anyway. "I started a task, ask me again" is a true description of the
    # asynchronous shape and a bad answer to "what's the weather": the work
    # takes 18-64 s in production and the operator is sitting there. Zero is
    # the shipped default and is byte-identical to the pre-wait turn; the
    # ceiling is the §7 latency budget's, not this feature's.
    inline_task_wait_s: float = Field(default=0.0, ge=0.0, le=120.0)


class ArtifactMemorySettings(_Config):
    enabled: bool = False
    calendar_enabled: bool = True
    calendar_retention_days: int = Field(default=30, ge=0, le=3650)
    calendar_tool_prefixes: tuple[str, ...] = ("mcp.gcal.",)
    # Stage D. `answer_distillation_shadow` defaults true so the first
    # enablement verifies claims and records them as events without writing
    # memory — the plan's §12 precision review, which cannot be done through
    # `injection_allowed` because the memories CHECK forbids a non-injectable
    # non-external row.
    answer_distillation_enabled: bool = False
    answer_distillation_shadow: bool = True
    answer_max_claims: int = Field(default=5, gt=0, le=20)
    answer_retention_days: int = Field(default=90, ge=1, le=3650)
    answer_max_output_tokens: int = Field(default=600, gt=0)


class WorkingMemorySettings(_Config):
    enabled: bool = False
    capture_tool_results: bool = True
    capture_max_chars: int = Field(default=2000, gt=0)
    max_entries_per_task: int = Field(default=200, gt=0)
    max_injected: int = Field(default=6, ge=0)
    max_note_chars: int = Field(default=600, gt=0)
    max_note_redactions: int = Field(default=3, ge=0)
    retrieval_k_lexical: int = Field(default=12, gt=0)
    retrieval_k_vector: int = Field(default=12, gt=0)
    retrieval_k_recent: int = Field(default=6, ge=0)
    rrf_k: int = Field(default=60, gt=0)
    retention_days: int = Field(default=7, gt=0)


class Settings(_Config):
    server: ServerSettings = ServerSettings()
    llm: LLMSettings = LLMSettings()
    embeddings: EmbeddingSettings = EmbeddingSettings()
    voice: VoiceSettings = VoiceSettings()
    context: ContextSettings = ContextSettings()
    chat: ChatSettings = ChatSettings()
    memory: MemorySettings = MemorySettings()
    jobs: JobSettings = JobSettings()
    consolidation: ConsolidationSettings = ConsolidationSettings()
    workspace: WorkspaceSettings = WorkspaceSettings()
    agent: AgentSettings = AgentSettings()
    egress: EgressSettings = EgressSettings()
    providers: ProviderSettings = ProviderSettings()
    credentials: CredentialSettings = CredentialSettings()
    mcp: MCPSettings = MCPSettings()
    schedules: ScheduleSettings = ScheduleSettings()
    ingest: IngestSettings = IngestSettings()
    lifecycle: LifecycleSettings = LifecycleSettings()
    grants: GrantsSettings = GrantsSettings()
    initiative: InitiativeSettings = InitiativeSettings()
    reflection: ReflectionSettings = ReflectionSettings()
    artifact_memory: ArtifactMemorySettings = ArtifactMemorySettings()
    code: CodeSettings = CodeSettings()
    working_memory: WorkingMemorySettings = WorkingMemorySettings()

    def scheduled_budget_snapshot(self) -> dict[str, int]:
        """Return the maximum budget values an operator-ratified template may use."""
        snapshot = self.agent.budget_snapshot()
        snapshot["task_deadline_s"] = self.schedules.default_task_deadline_s
        return snapshot


def load(path: str | Path = "config.toml") -> Settings:
    """Load settings from TOML and resolve the configured bearer-token env var.

    The file must exist: silently falling back to built-in defaults would hide
    a missing or misplaced ``config.toml``.
    """
    config_path = Path(path)
    with config_path.open("rb") as file:
        raw = tomllib.load(file)

    server = dict(raw.get("server", {}))
    token_env = str(server.get("bearer_token_env", "HARNESS_TOKEN"))
    server["bearer_token"] = os.environ.get(token_env, "")
    companion_env = str(server.get("companion_token_env", ""))
    server["companion_token"] = os.environ.get(companion_env, "") if companion_env else ""
    raw["server"] = server
    return Settings.model_validate(raw)


def estimate_tokens(text: str) -> int:
    """Conservative tokenizer-independent estimate required by the spec."""
    return max(1, len(text) // 4)
