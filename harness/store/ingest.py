"""Persistence for operator-ratified ingestion sources, items, and reviews."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass

from harness.config import estimate_tokens
from harness.ids import new_id, utc_now
from harness.store import events, memories
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]
StageHook = Callable[[str, sqlite3.Connection], None]
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CONTENT_HASH = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVITIES = frozenset({"public", "personal", "sensitive"})
_TOOL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class IngestSourceNotFound(LookupError):  # noqa: N818
    pass


class IngestItemNotFound(LookupError):  # noqa: N818
    pass


@dataclass(frozen=True, slots=True)
class IngestSource:
    source_id: str
    name: str
    transport: str
    transport_ref: str
    purpose: str
    tool_allowlist: tuple[str, ...]
    schedule_id: str | None
    sensitivity_default: str
    created_at: str
    disabled_at: str | None


@dataclass(frozen=True, slots=True)
class IngestItem:
    item_id: str
    source_id: str
    content_hash: str
    external_ref: str
    seen_at: str
    extracted_at: str | None
    tombstoned_at: str | None


@dataclass(frozen=True, slots=True)
class ItemWriteResult:
    status: str
    item: IngestItem


@dataclass(frozen=True, slots=True)
class MemoryReview:
    review_id: str
    memory_id: str
    reason: str
    created_at: str
    resolved_at: str | None
    resolution: str | None


@dataclass(frozen=True, slots=True)
class ExtractionCommitResult:
    status: str
    item: IngestItem
    memory_statuses: tuple[str, ...] = ()
    review_count: int = 0
    contradictions: int = 0
    secret_rejected: bool = False


@dataclass(frozen=True, slots=True)
class ReviewResolution:
    review: MemoryReview
    promoted_memory_id: str | None = None
    core_version: int | None = None


def _source(row: sqlite3.Row) -> IngestSource:
    value = dict(row)
    value["tool_allowlist"] = tuple(json.loads(value["tool_allowlist"]))
    return IngestSource(**value)


def _item(row: sqlite3.Row) -> IngestItem:
    return IngestItem(**dict(row))


def _review(row: sqlite3.Row) -> MemoryReview:
    return MemoryReview(**dict(row))


def _normalize_tools(transport: str, tool_allowlist: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(value.strip() for value in tool_allowlist))
    if transport == "mcp" and not normalized:
        raise ValueError("MCP ingest source requires a tool allowlist")
    if transport == "web_fetch" and normalized:
        raise ValueError("web_fetch source cannot declare an MCP tool allowlist")
    if any(not _TOOL_NAME.fullmatch(value) for value in normalized):
        raise ValueError("invalid ingest tool")
    return normalized


def create_source(
    database: Database,
    *,
    name: str,
    transport: str,
    transport_ref: str,
    purpose: str,
    tool_allowlist: tuple[str, ...] = (),
    schedule_id: str | None,
    sensitivity_default: str,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> IngestSource:
    normalized_name = name.strip()
    normalized_ref = transport_ref.strip()
    normalized_purpose = purpose.strip()
    if not _NAME.fullmatch(normalized_name):
        raise ValueError("invalid ingest source name")
    if transport not in {"mcp", "web_fetch"}:
        raise ValueError("invalid ingest transport")
    if not normalized_ref or not normalized_purpose:
        raise ValueError("transport reference and purpose must not be empty")
    normalized_tools = _normalize_tools(transport, tool_allowlist)
    if sensitivity_default not in _SENSITIVITIES:
        raise ValueError("invalid sensitivity default")
    source_id = new_id("ingsrc")
    now = utc_now()
    with transaction(database) as connection:
        if schedule_id is not None:
            schedule = connection.execute(
                "SELECT 1 FROM schedules WHERE schedule_id = ?", (schedule_id,)
            ).fetchone()
            if schedule is None:
                raise ValueError("schedule not found")
        connection.execute(
            "INSERT INTO ingest_sources(source_id, name, transport, transport_ref, purpose, "
            "tool_allowlist, schedule_id, sensitivity_default, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source_id,
                normalized_name,
                transport,
                normalized_ref,
                normalized_purpose,
                json.dumps(normalized_tools, separators=(",", ":")),
                schedule_id,
                sensitivity_default,
                now,
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="ingest_source_created",
            payload={
                "name": normalized_name,
                "source_id": source_id,
                "transport": transport,
                "tools": list(normalized_tools),
            },
        )
        row = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ?", (source_id,)
        ).fetchone()
    return _source(row)


def list_sources(database: Database, *, include_disabled: bool = True) -> list[IngestSource]:
    where = "" if include_disabled else " WHERE disabled_at IS NULL"
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM ingest_sources{where} ORDER BY name, source_id"  # noqa: S608
        ).fetchall()
    return [_source(row) for row in rows]


def get_source(database: Database, identifier: str) -> IngestSource | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ? OR name = ?",
            (identifier, identifier),
        ).fetchone()
    return _source(row) if row is not None else None


def sources_for_items(database: Database, item_ids: list[str]) -> dict[str, IngestSource]:
    """Load each ingest item's source in one connection."""
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT items.item_id AS lookup_item_id, sources.* "
            "FROM ingest_items AS items "
            "JOIN ingest_sources AS sources ON sources.source_id = items.source_id "
            f"WHERE items.item_id IN ({placeholders})",  # noqa: S608
            item_ids,
        ).fetchall()
    result: dict[str, IngestSource] = {}
    for row in rows:
        value = dict(row)
        item_id = value.pop("lookup_item_id")
        value["tool_allowlist"] = tuple(json.loads(value["tool_allowlist"]))
        result[item_id] = IngestSource(**value)
    return result


def disable_source(
    database: Database,
    identifier: str,
    *,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> IngestSource:
    now = utc_now()
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ? OR name = ?",
            (identifier, identifier),
        ).fetchone()
        if row is None:
            raise IngestSourceNotFound(identifier)
        connection.execute(
            "UPDATE ingest_sources SET disabled_at = COALESCE(disabled_at, ?) WHERE source_id = ?",
            (now, row["source_id"]),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="ingest_source_disabled",
            payload={"name": row["name"], "source_id": row["source_id"]},
        )
        updated = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ?", (row["source_id"],)
        ).fetchone()
    return _source(updated)


def set_source_tools(
    database: Database,
    identifier: str,
    tool_allowlist: tuple[str, ...],
    *,
    purpose: str | None = None,
    trace_id: str,
    after_change: InjectionHook | None = None,
) -> IngestSource:
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ? OR name = ?",
            (identifier, identifier),
        ).fetchone()
        if row is None:
            raise IngestSourceNotFound(identifier)
        normalized_tools = _normalize_tools(row["transport"], tool_allowlist)
        normalized_purpose = row["purpose"] if purpose is None else purpose.strip()
        if not normalized_purpose:
            raise ValueError("purpose must not be empty")
        old_tools = tuple(json.loads(row["tool_allowlist"]))
        connection.execute(
            "UPDATE ingest_sources SET tool_allowlist = ?, purpose = ? WHERE source_id = ?",
            (
                json.dumps(normalized_tools, separators=(",", ":")),
                normalized_purpose,
                row["source_id"],
            ),
        )
        if after_change is not None:
            after_change(connection)
        events.append(
            connection,
            trace_id=trace_id,
            event_type="ingest_source_tools_updated",
            payload={
                "new_tools": list(normalized_tools),
                "new_purpose": normalized_purpose,
                "old_tools": list(old_tools),
                "old_purpose": row["purpose"],
                "source_id": row["source_id"],
            },
        )
        updated = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ?", (row["source_id"],)
        ).fetchone()
    return _source(updated)


def record_item(
    database: Database,
    *,
    source_id: str,
    content_hash: str,
    external_ref: str,
    seen_at: str,
) -> ItemWriteResult:
    """Record a source item once; M28's pipeline performs this in contract 13."""
    if not _CONTENT_HASH.fullmatch(content_hash):
        raise ValueError("content_hash must be lowercase sha256")
    if not external_ref.strip() or not seen_at.strip():
        raise ValueError("external_ref and seen_at must not be empty")
    with transaction(database) as connection:
        source = connection.execute(
            "SELECT 1 FROM ingest_sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        if source is None:
            raise IngestSourceNotFound(source_id)
        existing = connection.execute(
            "SELECT * FROM ingest_items WHERE source_id = ? AND content_hash = ?",
            (source_id, content_hash),
        ).fetchone()
        if existing is not None:
            return ItemWriteResult(status="duplicate", item=_item(existing))
        item_id = new_id("ingitem")
        connection.execute(
            "INSERT INTO ingest_items(item_id, source_id, content_hash, external_ref, seen_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (item_id, source_id, content_hash, external_ref.strip(), seen_at),
        )
        row = connection.execute(
            "SELECT * FROM ingest_items WHERE item_id = ?", (item_id,)
        ).fetchone()
    return ItemWriteResult(status="recorded", item=_item(row))


def get_item(database: Database, item_id: str) -> IngestItem | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM ingest_items WHERE item_id = ?", (item_id,)
        ).fetchone()
    return _item(row) if row is not None else None


def find_item_by_hash(
    database: Database, *, source_id: str, content_hash: str
) -> IngestItem | None:
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT * FROM ingest_items WHERE source_id = ? AND content_hash = ?",
            (source_id, content_hash),
        ).fetchone()
    return _item(row) if row is not None else None


def source_for_item(database: Database, item_id: str | None) -> IngestSource | None:
    if item_id is None:
        return None
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT s.* FROM ingest_sources s JOIN ingest_items i ON i.source_id = s.source_id "
            "WHERE i.item_id = ?",
            (item_id,),
        ).fetchone()
    return _source(row) if row is not None else None


def list_items(database: Database, *, source_id: str | None = None) -> list[IngestItem]:
    query = "SELECT * FROM ingest_items"
    parameters: tuple[str, ...] = ()
    if source_id is not None:
        query += " WHERE source_id = ?"
        parameters = (source_id,)
    query += " ORDER BY seen_at, item_id"
    with closing(database.connect()) as connection:
        rows = connection.execute(query, parameters).fetchall()
    return [_item(row) for row in rows]


def list_reviews(database: Database, *, include_resolved: bool = False) -> list[MemoryReview]:
    where = "" if include_resolved else " WHERE resolved_at IS NULL"
    with closing(database.connect()) as connection:
        rows = connection.execute(
            f"SELECT * FROM memory_review{where} ORDER BY created_at, review_id"  # noqa: S608
        ).fetchall()
    return [_review(row) for row in rows]


def park_review_in_transaction(
    connection: sqlite3.Connection,
    *,
    memory_id: str,
    reason: str,
    trace_id: str,
) -> str:
    review_id = new_id("review")
    connection.execute(
        "INSERT INTO memory_review(review_id, memory_id, reason, created_at) VALUES (?, ?, ?, ?)",
        (review_id, memory_id, reason, utc_now()),
    )
    events.append(
        connection,
        trace_id=trace_id,
        event_type="memory_review_parked",
        payload={"memory_id": memory_id, "reason": reason, "review_id": review_id},
    )
    return review_id


def commit_extraction(
    database: Database,
    *,
    source_id: str,
    content_hash: str,
    external_ref: str,
    seen_at: str,
    candidates: Sequence[object],
    trace_id: str,
    session_id: str | None,
    secret_pattern: str | None = None,
    after_stage: StageHook | None = None,
) -> ExtractionCommitResult:
    """Commit contract 13: item, memories, reviews, and event atomically."""
    if not _CONTENT_HASH.fullmatch(content_hash):
        raise ValueError("content_hash must be lowercase sha256")
    with transaction(database) as connection:
        source_row = connection.execute(
            "SELECT * FROM ingest_sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        if source_row is None:
            raise IngestSourceNotFound(source_id)
        if source_row["disabled_at"] is not None:
            raise ValueError("ingest source is disabled")
        item_row = connection.execute(
            "SELECT * FROM ingest_items WHERE source_id = ? AND content_hash = ?",
            (source_id, content_hash),
        ).fetchone()
        if item_row is not None and item_row["tombstoned_at"] is not None:
            return ExtractionCommitResult(status="tombstoned", item=_item(item_row))
        if item_row is not None and item_row["extracted_at"] is not None:
            return ExtractionCommitResult(status="duplicate", item=_item(item_row))
        if item_row is None:
            item_id = new_id("ingitem")
            connection.execute(
                "INSERT INTO ingest_items(item_id, source_id, content_hash, external_ref, seen_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (item_id, source_id, content_hash, external_ref, seen_at),
            )
        else:
            item_id = item_row["item_id"]
        if after_stage is not None:
            after_stage("item", connection)

        now = utc_now()
        if secret_pattern is not None:
            connection.execute(
                "UPDATE ingest_items SET extracted_at = ? WHERE item_id = ?", (now, item_id)
            )
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                event_type="secret_rejected",
                payload={"pattern": secret_pattern},
            )
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                event_type="ingest_item_rejected",
                payload={"item_id": item_id, "reason": "secret", "source_id": source_id},
            )
            if after_stage is not None:
                after_stage("event", connection)
            updated = connection.execute(
                "SELECT * FROM ingest_items WHERE item_id = ?", (item_id,)
            ).fetchone()
            return ExtractionCommitResult(
                status="rejected", item=_item(updated), secret_rejected=True
            )

        statuses: list[str] = []
        review_count = 0
        contradictions = 0
        for candidate in candidates:
            result = memories.write_external_candidate_in_transaction(
                connection,
                subject_key=candidate.subject_key,
                value=candidate.value,
                memory_type=candidate.memory_type,
                source_type=candidate.source_type,
                source_span=candidate.source_span,
                ingest_item_id=item_id,
                sensitivity=source_row["sensitivity_default"],
                validity_class=candidate.validity_class,
                lifecycle_valid_until=candidate.lifecycle_valid_until,
                trace_id=trace_id,
                session_id=session_id,
            )
            statuses.append(result.status)
            if result.memory is not None and result.memory.ingest_item_id == item_id:
                reason = None
                if result.status == "contradiction":
                    reason = "contradiction"
                    contradictions += 1
                elif candidate.core_candidate:
                    reason = "core_promotion"
                elif source_row["sensitivity_default"] == "sensitive":
                    reason = "sensitivity"
                if reason is not None:
                    park_review_in_transaction(
                        connection,
                        memory_id=result.memory.memory_id,
                        reason=reason,
                        trace_id=trace_id,
                    )
                    review_count += 1
                if after_stage is not None:
                    after_stage("memory", connection)

        connection.execute(
            "UPDATE ingest_items SET extracted_at = ? WHERE item_id = ?", (now, item_id)
        )
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="ingest_extracted",
            payload={
                "item_id": item_id,
                "memory_count": sum(
                    status in {"written", "superseded", "contradiction"} for status in statuses
                ),
                "review_count": review_count,
                "source_id": source_id,
            },
        )
        if after_stage is not None:
            after_stage("event", connection)
        updated = connection.execute(
            "SELECT * FROM ingest_items WHERE item_id = ?", (item_id,)
        ).fetchone()
    return ExtractionCommitResult(
        status="extracted",
        item=_item(updated),
        memory_statuses=tuple(statuses),
        review_count=review_count,
        contradictions=contradictions,
    )


def resolve_review(
    database: Database,
    review_id: str,
    *,
    resolution: str,
    trace_id: str,
    core_token_budget: int,
    after_change: InjectionHook | None = None,
) -> ReviewResolution:
    """Resolve one review with its memory/core mutation in one transaction."""
    allowed = {
        "contradiction": {"superseded", "tombstoned", "dismissed"},
        "core_promotion": {"promoted", "tombstoned", "dismissed"},
        "sensitivity": {"promoted", "tombstoned", "dismissed"},
    }
    now = utc_now()
    promoted_memory_id: str | None = None
    core_version: int | None = None
    with transaction(database) as connection:
        row = connection.execute(
            "SELECT * FROM memory_review WHERE review_id = ?", (review_id,)
        ).fetchone()
        if row is None:
            raise LookupError(review_id)
        if row["resolved_at"] is not None:
            raise ValueError("review is already resolved")
        reason = row["reason"]
        if resolution not in allowed[reason]:
            raise ValueError(f"invalid resolution for {reason}")
        memory_row = connection.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (row["memory_id"],)
        ).fetchone()
        if memory_row is None:
            raise LookupError(row["memory_id"])

        if resolution == "superseded":
            promoted = memories.promote_external_as_user_in_transaction(
                connection, row["memory_id"], trace_id=trace_id
            )
            promoted_memory_id = promoted.memory_id
        elif resolution == "tombstoned":
            memories.tombstone_in_transaction(connection, row["memory_id"], trace_id=trace_id)
        elif resolution == "promoted" and reason == "sensitivity":
            connection.execute(
                "UPDATE memories SET sensitivity = 'personal', injection_allowed = 1 "
                "WHERE memory_id = ? AND tombstoned = 0",
                (row["memory_id"],),
            )
        elif resolution == "promoted":
            value = memory_row["value"]
            line = f"[{memory_row['subject_key']}] {value}"
            previous = connection.execute(
                "SELECT content FROM core_memory WHERE pending_review = 0 "
                "ORDER BY version DESC LIMIT 1"
            ).fetchone()
            old_content = previous["content"] if previous is not None else ""
            content = (
                old_content
                if line in old_content.splitlines()
                else "\n".join(part for part in (old_content, line) if part)
            )
            if estimate_tokens(content) > core_token_budget:
                raise ValueError("core memory exceeds token budget")
            core_version = connection.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM core_memory"
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO core_memory(version, content, diff, created_by, pending_review, "
                "created_at) VALUES (?, ?, NULL, 'user', 0, ?)",
                (core_version, content, now),
            )
            connection.execute("UPDATE sessions SET core_memory_version = ?", (core_version,))
            events.append(
                connection,
                trace_id=trace_id,
                event_type="core_memory_written",
                payload={
                    "created_by": "user",
                    "pending_review": False,
                    "review_id": review_id,
                    "version": core_version,
                },
            )

        if after_change is not None:
            after_change(connection)
        connection.execute(
            "UPDATE memory_review SET resolved_at = ?, resolution = ? WHERE review_id = ?",
            (now, resolution, review_id),
        )
        events.append(
            connection,
            trace_id=trace_id,
            event_type="memory_review_resolved",
            payload={
                "memory_id": row["memory_id"],
                "resolution": resolution,
                "review_id": review_id,
                **(
                    {"promoted_memory_id": promoted_memory_id}
                    if promoted_memory_id is not None
                    else {}
                ),
                **({"core_version": core_version} if core_version is not None else {}),
            },
        )
        updated = connection.execute(
            "SELECT * FROM memory_review WHERE review_id = ?", (review_id,)
        ).fetchone()
    return ReviewResolution(
        review=_review(updated),
        promoted_memory_id=promoted_memory_id,
        core_version=core_version,
    )
