"""Persistence for operator-ratified ingestion sources, items, and reviews."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

from harness.ids import new_id, utc_now
from harness.store import events
from harness.store.db import Database, transaction

InjectionHook = Callable[[sqlite3.Connection], None]
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CONTENT_HASH = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVITIES = frozenset({"public", "personal", "sensitive"})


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


def _source(row: sqlite3.Row) -> IngestSource:
    return IngestSource(**dict(row))


def _item(row: sqlite3.Row) -> IngestItem:
    return IngestItem(**dict(row))


def _review(row: sqlite3.Row) -> MemoryReview:
    return MemoryReview(**dict(row))


def create_source(
    database: Database,
    *,
    name: str,
    transport: str,
    transport_ref: str,
    purpose: str,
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
            "schedule_id, sensitivity_default, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source_id,
                normalized_name,
                transport,
                normalized_ref,
                normalized_purpose,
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
