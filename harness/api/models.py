"""Request and response models for the HTTP API.

These are the externally observable request envelopes and response shapes. They
live apart from route behaviour so that a router module declares only the
handling of a request, not the vocabulary it is expressed in.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, Field

from harness.store import core, memories


class ChatRequest(BaseModel):
    session_id: str | None = None
    # §6.4 operator surface: the CLI's --partition flag rides this field. It
    # is the request envelope, never message content, and a tool-execution
    # context may not set it (§9).
    partition: Literal["personal", "work"] | None = None
    message: str


class TaskRef(BaseModel):
    """A task this turn started, for clients that offer to open it.

    Structured so a client never parses the id back out of prose. The goal is
    the user's own message — the model does not author it (DECISIONS.md
    2026-08-09) — so echoing it here reveals nothing the caller did not send.
    """

    task_id: str
    goal: str


class ChatResponse(BaseModel):
    session_id: str
    turn_id: str
    response: str
    trace_id: str
    task: TaskRef | None = None


class VoiceSpeakRequest(BaseModel):
    text: str = Field(min_length=1)


class MemoryCreate(BaseModel):
    subject_key: str
    value: str
    type: str = "semantic"
    pinned_by_user: bool = False


class MemoryPatch(BaseModel):
    value: str | None = None
    pinned_by_user: bool | None = None


class LifecycleStatusRequest(BaseModel):
    status: Literal["active", "stale", "archived"]


class PartitionRequest(BaseModel):
    partition: Literal["personal", "work"]


class DigestResolveRequest(BaseModel):
    memory_id_a: str
    memory_id_b: str
    resolution: Literal["superseded_a", "superseded_b", "kept_both"]


class CorrectionCreate(BaseModel):
    action_id: str
    kind: Literal["undo", "edit", "flag", "revoke_context"]


class FeedbackCreate(BaseModel):
    """One thing the operator marked wrong, from whichever surface they were in.

    `source` is the interface, not a trust claim — the companion token is what
    establishes who filed it. The note is the only free text the fix list holds
    and, like every human-authored sink, it passes the secret detector first.
    """

    target_kind: Literal["turn", "action", "task", "session"]
    target_id: str
    category: Literal[
        "wrong_answer", "wrong_tool", "bad_wording", "missed_context", "crash", "other"
    ] = "wrong_answer"
    note: str = Field(min_length=1, max_length=2000)
    source: Literal["chat", "mobile", "cli", "api"] = "api"


class FeedbackResolve(BaseModel):
    status: Literal["open", "triaged", "fixed", "wontfix"]
    resolution: str | None = Field(default=None, max_length=2000)


class GrantCreate(BaseModel):
    # The operator names an eligible pair by its ledger digest and never writes
    # a shape: the shape granted is the one the evidence was earned against
    # (BUILD_SPEC_PHASE9 §6.3), so it cannot be widened by a typo.
    tool_id: str
    shape_sha256: str
    daily_budget: int | None = None


class MemoryResponse(BaseModel):
    memory_id: str
    type: str
    subject_key: str
    value: str
    source_type: str
    source_event_id: str | None
    source_span: str | None
    ingest_item_id: str | None
    injection_allowed: bool
    confidence: str
    valid_from: str
    valid_until: str | None
    expires_at: str | None
    supersedes: str | None
    pinned_by_user: bool
    sensitivity: str
    retention_policy: str
    tombstoned: bool
    created_at: str
    validity_class: str
    lifecycle_valid_until: str | None
    lifecycle_status: str
    partition: str


class CorePut(BaseModel):
    content: str


class CoreResponse(BaseModel):
    version: int
    content: str
    diff: str | None
    created_by: str
    pending_review: bool
    created_at: str


class TaskCreate(BaseModel):
    goal: str
    session_id: str | None = None
    # Operator-only (Phase 13 §6.6). `POST /task` is companion-classed, so a
    # device could otherwise start a task that edits a source tree.
    project_id: str | None = None


class TaskSessionCreate(BaseModel):
    resume: bool = False


class TaskConfirm(BaseModel):
    action_id: str


class TaskReply(BaseModel):
    answer: str


class CodeProjectCreate(BaseModel):
    name: str
    root_path: str
    purpose: str
    # Widens the floor in `code_projects.DEFAULT_PROTECTED_GLOBS`; it can never
    # narrow it, so an empty list here means "the floor", not "no protection".
    protected_globs: list[str] = Field(default_factory=list)


class CodeProjectEnable(BaseModel):
    enabled: bool


class MCPServerCreate(BaseModel):
    name: str
    transport: str
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    credential_ref: str | None = None
    purpose: str


class MCPPolicyPut(BaseModel):
    confirmation_policy: str | None = None
    receipt_class: str | None = None
    verify_tool: str | None = None
    verify_key_param: str | None = None
    timeout_s: float | None = None
    output_limit_bytes: int | None = None
    data_categories: list[str] | None = None
    parallel_safe: bool = False
    external_read_only: bool = False


class TemplateCreate(BaseModel):
    name: str
    goal_template: str
    purpose: str
    budget_overrides: dict[str, int] | None = None
    message_class_id: str | None = None


class ScheduleCreate(BaseModel):
    template_id: str
    cron_expr: str
    enabled: bool = False
    overlap_policy: str = "skip"


class InitiativeClassCreate(BaseModel):
    class_id: str
    daily_budget: int | None = None
    priority: str


class IngestSourceCreate(BaseModel):
    name: str
    transport: str
    transport_ref: str
    purpose: str
    tools: list[str] = Field(default_factory=list)
    schedule_id: str | None = None
    sensitivity_default: str = "personal"


class IngestSourceToolsPut(BaseModel):
    tools: list[str]
    purpose: str | None = None


class IngestReviewResolve(BaseModel):
    resolution: str


def memory_response(memory: memories.Memory) -> MemoryResponse:
    return MemoryResponse(**asdict(memory))


def core_response(value: core.CoreMemory) -> CoreResponse:
    return CoreResponse(**asdict(value))
