"""Deterministic distillation of allowlisted durable tool outcomes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from harness.config import ArtifactMemorySettings
from harness.ids import utc_now
from harness.memory import secrets
from harness.memory.sensitivity import contains_sensitive_topic
from harness.store import artifacts as artifact_store
from harness.store import events, memories, tasks
from harness.store.db import Database, transaction
from harness.temporal import operator_timezone
from harness.tools import receipts
from harness.tools.registry import ToolRegistry

DISTILLER_VERSION = 1
_CALENDAR_TOOLS = frozenset({"create_event", "get_event", "update_event"})
_LIMITS = {
    "provider_event_id": 1024,
    "summary": 2000,
    "start": 100,
    "end": 100,
    "location": 2000,
    "status": 100,
}


@dataclass(frozen=True, slots=True)
class DistillationResult:
    status: str
    memory_id: str | None = None
    reason: str | None = None


def _record_skip(
    database: Database,
    *,
    trace_id: str,
    session_id: str | None,
    task_id: str | None,
    action_id: str,
    reason: str,
) -> DistillationResult:
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="artifact_distillation_skipped",
            payload={"action_id": action_id, "reason": reason},
        )
    return DistillationResult(status="skipped", reason=reason)


def _bounded_string(value: object, name: str) -> str:
    return value[: _LIMITS[name]] if isinstance(value, str) else ""


def _decode_json(value: object) -> object:
    if not isinstance(value, str) or len(value) > 100_000:
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _event_from_payload(payload: object) -> dict[str, Any]:
    current = payload
    if isinstance(current, dict) and "mcp_result" in current:
        current = current["mcp_result"]
    current = _decode_json(current)
    if isinstance(current, dict) and isinstance(current.get("event"), dict):
        return dict(current["event"])
    return {}


def _event_from_receipt(receipt: dict[str, Any] | None) -> dict[str, Any]:
    """The event a receipt carries, from either envelope generation.

    The tool's own payload is read first and reconciliation evidence second,
    because an action parked and later verified has no payload of its own.
    ``receipts`` resolves where each of those sits; both the current shape and
    the pre-2026-07-28 wrapper are accepted, since stored receipts keep the
    shape they were written with.
    """
    if not isinstance(receipt, dict):
        return {}
    for payload in (receipts.tool_output(receipt), receipts.reconciliation_evidence(receipt)):
        event = _event_from_payload(payload)
        if event:
            return event
    return {}


def _existing_metadata(database: Database, artifact_key: str) -> dict[str, Any]:
    existing = artifact_store.get_by_key(database, artifact_key)
    return dict(existing.metadata) if existing is not None else {}


def _calendar_projection(
    database: Database,
    *,
    action: tasks.Action,
    tool_name: str,
) -> tuple[dict[str, str] | None, str | None]:
    arguments = action.arguments
    receipt_event = _event_from_receipt(action.receipt)
    argument_id = _bounded_string(arguments.get("event_id"), "provider_event_id")
    receipt_id = _bounded_string(
        receipt_event.get("event_id", receipt_event.get("id")), "provider_event_id"
    )
    if argument_id and receipt_id and argument_id != receipt_id:
        return None, "provider_id_mismatch"
    event_id = receipt_id or argument_id
    if not event_id:
        return None, "missing_provider_id"
    artifact_key = f"gcal:event:{event_id}"
    projection = _existing_metadata(database, artifact_key) if tool_name == "update_event" else {}
    projection.update(
        {
            key: value
            for key, value in {
                "provider_event_id": event_id,
                "summary": _bounded_string(arguments.get("summary"), "summary"),
                "start": _bounded_string(arguments.get("start"), "start"),
                "end": _bounded_string(arguments.get("end"), "end"),
                "location": _bounded_string(arguments.get("location"), "location"),
            }.items()
            if value
        }
    )
    provider = {
        "provider_event_id": receipt_id,
        "summary": _bounded_string(receipt_event.get("summary"), "summary"),
        "start": _bounded_string(receipt_event.get("start"), "start"),
        "end": _bounded_string(receipt_event.get("end"), "end"),
        "location": _bounded_string(receipt_event.get("location"), "location"),
        "status": _bounded_string(receipt_event.get("status"), "status"),
    }
    projection.update({key: value for key, value in provider.items() if value})
    projection.setdefault("status", "confirmed")
    required = ("provider_event_id", "summary", "start", "end")
    if any(not projection.get(name) for name in required):
        return None, "incomplete_calendar_record"
    return {name: str(value) for name, value in projection.items()}, None


def _expiry(end: str, retention_days: int) -> str | None:
    try:
        if len(end) == 10:
            boundary = datetime.combine(date.fromisoformat(end), time.min, tzinfo=UTC)
        else:
            boundary = datetime.fromisoformat(end.replace("Z", "+00:00"))
            if boundary.tzinfo is None or boundary.utcoffset() is None:
                return None
            boundary = boundary.astimezone(UTC)
    except ValueError:
        return None
    return (boundary + timedelta(days=retention_days)).isoformat().replace("+00:00", "Z")


def _calendar_value(projection: dict[str, str]) -> str:
    # JSON quoting keeps provider-controlled text visibly data-shaped in the retrieved block.
    summary = json.dumps(projection["summary"], ensure_ascii=False)
    value = (
        f"Verified Calendar event summary={summary}; start={projection['start']}; "
        f"end={projection['end']}"
    )
    if projection.get("location"):
        value += f"; location={json.dumps(projection['location'], ensure_ascii=False)}"
    return value + "."


def distill_action(
    database: Database,
    registry: ToolRegistry,
    *,
    settings: ArtifactMemorySettings,
    action_id: str,
    source_event_id: str,
    trace_id: str,
) -> DistillationResult:
    """Distill one successful allowlisted action without an LLM call."""
    try:
        action = tasks.get_action(database, action_id)
        task = tasks.get(database, action.task_id)
    except (tasks.ActionNotFound, tasks.TaskNotFound):
        return _record_skip(
            database,
            trace_id=trace_id,
            session_id=None,
            task_id=None,
            action_id=action_id,
            reason="source_missing",
        )
    try:
        source_event = events.get(database, source_event_id)
    except LookupError:
        source_event = None
    if (
        source_event is None
        or source_event.type != "action_completed"
        or source_event.task_id != action.task_id
        or source_event.payload.get("action_id") != action_id
        or source_event.payload.get("status") != "completed"
    ):
        return _record_skip(
            database,
            trace_id=trace_id,
            session_id=task.session_id,
            task_id=task.task_id,
            action_id=action_id,
            reason="invalid_source_event",
        )
    tool_name = ""
    if not settings.enabled or not settings.calendar_enabled:
        reason = "disabled"
    elif action.status != "completed" or not action.receipt or action.receipt.get("ok") is not True:
        reason = "action_not_successful"
    elif action.receipt.get("truncated") is True:
        reason = "receipt_truncated"
    elif not any(action.tool_id.startswith(prefix) for prefix in settings.calendar_tool_prefixes):
        reason = "tool_not_allowlisted"
    else:
        spec = registry.get(action.tool_id)
        tool_name = spec.mcp_tool_name if spec is not None else action.tool_id.rsplit(".", 1)[-1]
        reason = "unsupported_tool" if tool_name not in _CALENDAR_TOOLS else ""
    if reason:
        return _record_skip(
            database,
            trace_id=trace_id,
            session_id=task.session_id,
            task_id=task.task_id,
            action_id=action_id,
            reason=reason,
        )

    assert tool_name in _CALENDAR_TOOLS
    projection, failure = _calendar_projection(database, action=action, tool_name=tool_name)
    if projection is None:
        return _record_skip(
            database,
            trace_id=trace_id,
            session_id=task.session_id,
            task_id=task.task_id,
            action_id=action_id,
            reason=failure or "projection_failed",
        )
    for name in ("summary", "location"):
        value = projection.get(name, "")
        if value and secrets.check(value) is not None:
            return _record_skip(
                database,
                trace_id=trace_id,
                session_id=task.session_id,
                task_id=task.task_id,
                action_id=action_id,
                reason="secret_detected",
            )
    event_id = projection["provider_event_id"]
    artifact_key = f"gcal:event:{event_id}"
    existing = artifact_store.get_by_key(database, artifact_key)
    if existing is not None and existing.disabled_at is not None:
        return _record_skip(
            database,
            trace_id=trace_id,
            session_id=task.session_id,
            task_id=task.task_id,
            action_id=action_id,
            reason="user_disabled",
        )
    prior_sources = (
        [
            (source.source_kind, source.source_id, "supporting")
            for source in artifact_store.list_sources(database, existing.memory_id)
        ]
        if existing is not None
        else []
    )
    sources = [
        *prior_sources,
        ("action", action_id, "primary"),
        ("event", source_event_id, "primary"),
    ]
    observed_at = action.updated_at or utc_now()
    projection["timezone"] = projection.get("timezone", operator_timezone()[1])
    value = _calendar_value(projection)
    expires_at = _expiry(projection["end"], settings.calendar_retention_days)
    if expires_at is None:
        return _record_skip(
            database,
            trace_id=trace_id,
            session_id=task.session_id,
            task_id=task.task_id,
            action_id=action_id,
            reason="invalid_event_end",
        )

    def bind_artifact(connection, memory: memories.Memory) -> None:
        artifact_store.upsert_in_transaction(
            connection,
            memory_id=memory.memory_id,
            artifact_key=artifact_key,
            artifact_type="calendar_event",
            tool_id=action.tool_id,
            metadata=projection,
            distiller_version=DISTILLER_VERSION,
            observed_at=observed_at,
            sources=sources,
        )
        if existing is None or existing.memory_id != memory.memory_id:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=task.session_id,
                task_id=task.task_id,
                event_type=(
                    "artifact_memory_created" if existing is None else "artifact_memory_superseded"
                ),
                payload={
                    "action_id": action_id,
                    "artifact_type": "calendar_event",
                    "memory_id": memory.memory_id,
                    **({"supersedes": existing.memory_id} if existing is not None else {}),
                },
            )

    written = memories.write_candidate(
        database,
        subject_key=f"calendar.event.{event_id}",
        value=value,
        memory_type="episodic",
        source_type="tool_observation",
        confidence="explicit",
        source_span=value,
        source_event_id=source_event_id,
        trace_id=trace_id,
        session_id=task.session_id,
        sensitivity=(
            "sensitive"
            if contains_sensitive_topic(projection.get("summary", ""), task.goal)
            else "personal"
        ),
        expires_at=expires_at,
        retention_policy=f"calendar_event_end_plus_{settings.calendar_retention_days}d",
        after_write=bind_artifact,
    )
    if written.memory is None:
        return DistillationResult(status=written.status, reason=written.status)
    return DistillationResult(status=written.status, memory_id=written.memory.memory_id)
