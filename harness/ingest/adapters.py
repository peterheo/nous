"""Deterministic projections from allowlisted tool receipts into ingestion items."""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from harness.store import tasks
from harness.store.ingest import IngestSource

MAX_RECEIPT_TEXT_CHARS = 250_000
MAX_DOCUMENT_CHARS = 12_000
MAX_TITLE_CHARS = 2_000
MAX_SEARCH_RESULTS = 10
MAX_CALENDAR_RESULTS = 25
_CALENDAR_EVENT_ID = re.compile(r"^[0-9a-v]{5,1024}$")


@dataclass(frozen=True, slots=True)
class NormalizedItem:
    external_ref: str
    content: str
    seen_at: str
    expected_source_type: str | None = None


def _decode(value: object) -> object:
    if not isinstance(value, str):
        return value
    if len(value) > MAX_RECEIPT_TEXT_CHARS:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def _receipt_body(action: tasks.Action) -> object:
    receipt = action.receipt
    if (
        action.status != "completed"
        or not isinstance(receipt, dict)
        or receipt.get("ok") is not True
        or receipt.get("truncated") is True
    ):
        return None
    output: object = receipt.get("output")
    if not isinstance(output, dict):
        return None
    if "result" in output:
        output = output["result"]
    if not isinstance(output, dict):
        return None
    body = output.get("mcp_result", output.get("body"))
    return _decode(body)


def _public_reference(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > 4_096:
        return None
    normalized = value.strip()
    try:
        parsed = urlsplit(normalized)
    except ValueError:
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    hostname = parsed.hostname.casefold().rstrip(".")
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return None
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            return None
    return normalized


def _document(*, title: object, text: object) -> str | None:
    clean_title = title.strip()[:MAX_TITLE_CHARS] if isinstance(title, str) else ""
    clean_text = text.strip() if isinstance(text, str) else ""
    if not clean_text:
        return None
    if clean_title:
        available = max(0, MAX_DOCUMENT_CHARS - len(clean_title) - 2)
        return f"{clean_title}\n\n{clean_text[:available]}"
    return clean_text[:MAX_DOCUMENT_CHARS]


def _field_document(fields: tuple[tuple[str, object, int], ...]) -> str | None:
    lines: list[str] = []
    for label, value, maximum in fields:
        if isinstance(value, str):
            clean = value.strip()[:maximum]
        elif isinstance(value, int | float) and not isinstance(value, bool):
            clean = str(value)
        else:
            clean = ""
        if clean:
            lines.append(f"{label}: {clean}")
    content = "\n".join(lines)
    return content[:MAX_DOCUMENT_CHARS] if content else None


def _native_items(body: object, *, seen_at: str) -> tuple[NormalizedItem, ...]:
    if isinstance(body, list):
        values = body
    elif isinstance(body, dict) and isinstance(body.get("items"), list):
        values = body["items"]
    else:
        return ()
    items: list[NormalizedItem] = []
    for raw in values:
        if not isinstance(raw, dict) or any(
            name in raw for name in ("attachment", "attachments", "binary", "mail_body")
        ):
            continue
        external_ref = raw.get("external_ref")
        content = raw.get("content")
        observed = raw.get("seen_at", seen_at)
        if (
            not isinstance(external_ref, str)
            or not external_ref.strip()
            or not isinstance(content, str)
            or not content.strip()
            or not isinstance(observed, str)
            or not observed.strip()
        ):
            continue
        items.append(
            NormalizedItem(
                external_ref=external_ref.strip(),
                content=content.strip()[:MAX_DOCUMENT_CHARS],
                seen_at=observed.strip(),
            )
        )
    return tuple(items)


def _exa_contents(body: object, *, seen_at: str) -> tuple[NormalizedItem, ...]:
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        return ()
    items: list[NormalizedItem] = []
    for row in body["results"][:1]:
        if not isinstance(row, dict):
            continue
        external_ref = _public_reference(row.get("url"))
        content = _document(title=row.get("title"), text=row.get("text"))
        if external_ref is not None and content is not None:
            items.append(
                NormalizedItem(
                    external_ref=external_ref,
                    content=content,
                    seen_at=seen_at,
                    expected_source_type="external_document",
                )
            )
    return tuple(items)


def _firecrawl_scrape(body: object, *, seen_at: str) -> tuple[NormalizedItem, ...]:
    if not isinstance(body, dict):
        return ()
    external_ref = _public_reference(body.get("url"))
    content = _document(title=body.get("title"), text=body.get("markdown"))
    if external_ref is None or content is None:
        return ()
    return (
        NormalizedItem(
            external_ref=external_ref,
            content=content,
            seen_at=seen_at,
            expected_source_type="external_document",
        ),
    )


def _search_results(body: object, *, seen_at: str) -> tuple[NormalizedItem, ...]:
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        return ()
    items: list[NormalizedItem] = []
    for row in body["results"][:MAX_SEARCH_RESULTS]:
        if not isinstance(row, dict):
            continue
        external_ref = _public_reference(row.get("url"))
        content = _field_document(
            (
                ("Title", row.get("title"), MAX_TITLE_CHARS),
                ("Description", row.get("description"), 4_000),
                ("Author", row.get("author"), 2_000),
                ("Published", row.get("published_date"), 100),
                ("Score", row.get("score"), 100),
            )
        )
        if external_ref is not None and content is not None:
            items.append(
                NormalizedItem(
                    external_ref=external_ref,
                    content=content,
                    seen_at=seen_at,
                    expected_source_type="external_document",
                )
            )
    return tuple(items)


def _calendar_events(body: object, *, seen_at: str) -> tuple[NormalizedItem, ...]:
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        return ()
    items: list[NormalizedItem] = []
    for row in body["results"][:MAX_CALENDAR_RESULTS]:
        if not isinstance(row, dict):
            continue
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not _CALENDAR_EVENT_ID.fullmatch(event_id):
            continue
        content = _field_document(
            (
                ("Summary", row.get("summary"), 2_000),
                ("Start", row.get("start"), 100),
                ("End", row.get("end"), 100),
                ("Description", row.get("description"), 4_000),
                ("Location", row.get("location"), 2_000),
                ("Status", row.get("status"), 100),
            )
        )
        if content is not None:
            items.append(
                NormalizedItem(
                    external_ref=f"gcal:event:{event_id}",
                    content=content,
                    seen_at=seen_at,
                    expected_source_type="external_calendar",
                )
            )
    return tuple(items)


_ADAPTERS = {
    "mcp.exa.search": _search_results,
    "mcp.exa.get_contents": _exa_contents,
    "mcp.firecrawl.search": _search_results,
    "mcp.firecrawl.scrape": _firecrawl_scrape,
    "mcp.gcal.list_events": _calendar_events,
}


def normalize_action(action: tasks.Action, source: IngestSource) -> tuple[NormalizedItem, ...]:
    """Project one successful source action; unsupported shapes fail closed."""
    if source.transport == "mcp" and not any(
        action.tool_id.endswith(f".{name}") for name in source.tool_allowlist
    ):
        return ()
    body = _receipt_body(action)
    if body is None:
        return ()
    native = _native_items(body, seen_at=action.updated_at)
    if native:
        return native
    adapter = _ADAPTERS.get(action.tool_id)
    if adapter is None:
        return ()
    return adapter(body, seen_at=action.updated_at)
