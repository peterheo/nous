"""Narrow stdlib-only stdio MCP bridge for one Google Calendar.

The bridge exposes two reads and three attendee-free writes against the
operator's primary calendar. OAuth material arrives only through
MCP_CREDENTIAL, access
tokens live in process memory, redirects are refused, and observations are
redacted and capped before they reach the harness gateway.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request

from http_bridge import (
    BridgeError,
    UpstreamHTTPError,
    base_origin,
    encoded,
    read_json,
    read_no_content,
    redact,
)
from stdio_mcp import run_server

SERVER_NAME = "nous-gcal-bridge"
SERVER_VERSION = "1.2.0"
OUTPUT_LIMIT_BYTES = 200_000
MAX_WINDOW = dt.timedelta(days=62)
# One listing answer is bounded by events, not by pages. Google returns a page
# and a token; asking for a single page made every window longer than ~25
# events answer with its own prefix (`task_e1b96871`, 2026-07-31).
MAX_EVENTS = 250
PAGE_SIZE = 250
# Independent of the token stream, so a provider dribbling one event per page
# cannot hold the call open indefinitely.
MAX_PAGES = 10

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_EVENT_ID_RE = re.compile(r"^[0-9a-v]{5,1024}$")

_access_token = ""
_access_token_expiry = 0.0


def _base_origin(value: str) -> str:
    return base_origin(value, message="base must be one HTTPS origin without credentials")


def _primary_calendar(value: str) -> str:
    if value != "primary":
        raise argparse.ArgumentTypeError("--calendar must be primary")
    return value


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--api-base", required=True, type=_base_origin)
    parser.add_argument("--token-base", required=True, type=_base_origin)
    parser.add_argument("--calendar", required=True, type=_primary_calendar)
    return parser.parse_args(argv)


def _credential() -> dict[str, str]:
    raw = os.environ.get("MCP_CREDENTIAL", "")
    if not raw:
        raise BridgeError("credential_required")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise BridgeError("invalid_credential") from None
    if not isinstance(value, dict) or set(value) != {
        "client_id",
        "client_secret",
        "refresh_token",
    }:
        raise BridgeError("invalid_credential")
    result: dict[str, str] = {}
    for name in ("client_id", "client_secret", "refresh_token"):
        item = value.get(name)
        if not isinstance(item, str) or not item or len(item) > 16_384:
            raise BridgeError("invalid_credential")
        result[name] = item
    return result


def _secret_values() -> tuple[str, ...]:
    values: list[str] = []
    raw = os.environ.get("MCP_CREDENTIAL", "")
    try:
        credential = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        credential = None
    if isinstance(credential, dict):
        values.extend(
            item
            for name in ("client_id", "client_secret", "refresh_token")
            if isinstance((item := credential.get(name)), str) and item
        )
    if _access_token:
        values.append(_access_token)
    return tuple(sorted(set(values), key=len, reverse=True))


def _redact(value: object) -> object:
    """Scrub every credential this bridge holds, including the live token.

    Unlike the single-key bridges the secret set is dynamic — it grows an
    access token once one has been fetched — so it is recomputed per call
    rather than bound at startup.
    """
    return redact(value, _secret_values())


def _redact_text(text: str) -> str:
    clean = _redact(text)
    assert isinstance(clean, str)
    return clean


def _refresh_access_token(config: argparse.Namespace) -> str:
    global _access_token, _access_token_expiry
    credential = _credential()
    body = urlencode(
        {
            "client_id": credential["client_id"],
            "client_secret": credential["client_secret"],
            "grant_type": "refresh_token",
            "refresh_token": credential["refresh_token"],
        }
    ).encode("ascii")
    request = Request(
        f"{config.token_base}/token",
        data=body,
        headers={
            "accept": "application/json",
            "content-type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        response = read_json(request)
    except UpstreamHTTPError as error:
        raise BridgeError(f"token_http_error:{error.status}") from None
    token = response.get("access_token")
    expires_in = response.get("expires_in", 3600)
    if (
        not isinstance(token, str)
        or not token
        or isinstance(expires_in, bool)
        or not isinstance(expires_in, int | float)
        or expires_in <= 0
    ):
        raise BridgeError("token_invalid_response")
    _access_token = token
    _access_token_expiry = time.monotonic() + float(expires_in)
    return token


def _token(config: argparse.Namespace, *, force: bool = False) -> str:
    if not force and _access_token and time.monotonic() < _access_token_expiry - 60:
        return _access_token
    return _refresh_access_token(config)


def _api_request_once(
    config: argparse.Namespace,
    method: str,
    path: str,
    *,
    query: list[tuple[str, str]] | None,
    payload: dict[str, Any] | None,
    token: str,
    no_content: bool,
) -> dict[str, Any] | None:
    url = f"{config.api_base}{path}"
    if query:
        url = f"{url}?{urlencode(query)}"
    data = encoded(payload).encode("utf-8") if payload is not None else None
    headers = {"accept": "application/json", "authorization": f"Bearer {token}"}
    if data is not None:
        headers["content-type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    if no_content:
        read_no_content(request)
        return None
    return read_json(request)


def _api_call(
    config: argparse.Namespace,
    method: str,
    path: str,
    *,
    query: list[tuple[str, str]] | None,
    payload: dict[str, Any] | None,
    no_content: bool,
) -> dict[str, Any] | None:
    """Call the API once, refreshing the token and retrying exactly one 401."""
    token = _token(config)
    try:
        return _api_request_once(
            config, method, path, query=query, payload=payload, token=token, no_content=no_content
        )
    except UpstreamHTTPError as error:
        if error.status != 401:
            raise
    token = _token(config, force=True)
    return _api_request_once(
        config, method, path, query=query, payload=payload, token=token, no_content=no_content
    )


def _api_request(
    config: argparse.Namespace,
    method: str,
    path: str,
    *,
    query: list[tuple[str, str]] | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = _api_call(config, method, path, query=query, payload=payload, no_content=False)
    if response is None:  # pragma: no cover - the JSON path always returns an object
        raise BridgeError("upstream_invalid_shape")
    return response


def _api_no_content(
    config: argparse.Namespace,
    method: str,
    path: str,
    *,
    query: list[tuple[str, str]] | None = None,
) -> None:
    """Call an endpoint whose success is HTTP 204 with no body."""
    _api_call(config, method, path, query=query, payload=None, no_content=True)


def _reject_unknown(arguments: dict[str, Any], allowed: set[str]) -> None:
    unknown = set(arguments) - allowed
    if unknown:
        raise BridgeError(f"invalid_argument:{sorted(unknown)[0]}")


def _required_string(
    arguments: dict[str, Any], name: str, maximum: int, *, pattern: re.Pattern[str] | None = None
) -> str:
    value = arguments.get(name)
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or (pattern is not None and pattern.fullmatch(value) is None)
    ):
        raise BridgeError(f"invalid_argument:{name}")
    return value


def _optional_string(arguments: dict[str, Any], name: str, maximum: int) -> str | None:
    if name not in arguments:
        return None
    value = arguments[name]
    if not isinstance(value, str) or len(value) > maximum:
        raise BridgeError(f"invalid_argument:{name}")
    return value


def _parse_datetime(value: str, name: str) -> dt.datetime:
    if _DATETIME_RE.fullmatch(value) is None:
        raise BridgeError(f"invalid_argument:{name}")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise BridgeError(f"invalid_argument:{name}") from None
    if parsed.utcoffset() is None:
        raise BridgeError(f"invalid_argument:{name}")
    return parsed


def _event_time(value: str, name: str) -> tuple[dict[str, str], dt.date | dt.datetime]:
    if _DATE_RE.fullmatch(value):
        try:
            parsed_date = dt.date.fromisoformat(value)
        except ValueError:
            raise BridgeError(f"invalid_argument:{name}") from None
        return {"date": value}, parsed_date
    parsed_datetime = _parse_datetime(value, name)
    return {"dateTime": value}, parsed_datetime


def _event_bounds(start: str, end: str) -> tuple[dict[str, str], dict[str, str]]:
    start_value, start_parsed = _event_time(start, "start")
    end_value, end_parsed = _event_time(end, "end")
    if type(start_parsed) is not type(end_parsed) or start_parsed >= end_parsed:
        raise BridgeError("invalid_argument:end")
    return start_value, end_value


def _same_event_time(existing: object, expected: object) -> bool:
    if not isinstance(existing, dict) or not isinstance(expected, dict):
        return False
    if "date" in expected:
        return existing.get("date") == expected["date"]
    existing_raw = existing.get("dateTime")
    expected_raw = expected.get("dateTime")
    if not isinstance(existing_raw, str) or not isinstance(expected_raw, str):
        return False
    try:
        return _parse_datetime(existing_raw, "existing_time") == _parse_datetime(
            expected_raw, "expected_time"
        )
    except BridgeError:
        return False


def _same_created_event(existing: object, expected: dict[str, Any]) -> bool:
    if not isinstance(existing, dict) or existing.get("status") == "cancelled":
        return False
    return bool(
        existing.get("id") == expected["id"]
        and existing.get("summary", "") == expected["summary"]
        and existing.get("description", "") == expected.get("description", "")
        and existing.get("location", "") == expected.get("location", "")
        and _same_event_time(existing.get("start"), expected["start"])
        and _same_event_time(existing.get("end"), expected["end"])
    )


def _event_id(arguments: dict[str, Any]) -> str:
    return _required_string(arguments, "event_id", 1024, pattern=_EVENT_ID_RE)


def _project_event(value: object, *, summary_only: bool = False) -> dict[str, str]:
    """Normalize one upstream event.

    `summary_only` is the listing projection. The gateway drops a whole
    results[] item when the detector fires anywhere inside it, so each field a
    listing carries is a field that can cost the caller an entire event — and
    a Zoom link's `pwd=` query reads as high entropy. A schedule listing needs
    no prose, and `get_event` remains the detail read for one known id.
    """
    if not isinstance(value, dict):
        raise BridgeError("upstream_invalid_shape")

    def clean(name: str, maximum: int) -> str:
        item = value.get(name)
        return item[:maximum] if isinstance(item, str) else ""

    def boundary(name: str) -> str:
        item = value.get(name)
        if not isinstance(item, dict):
            return ""
        raw = item.get("dateTime", item.get("date", ""))
        return raw[:100] if isinstance(raw, str) else ""

    projected = {
        "end": boundary("end"),
        "event_id": clean("id", 1024),
        "start": boundary("start"),
        "status": clean("status", 100),
        "summary": clean("summary", 2_000),
    }
    if summary_only:
        return projected
    return {
        **projected,
        "description": clean("description", 20_000),
        "location": clean("location", 2_000),
    }


def _list_event_pages(
    config: argparse.Namespace, query: list[tuple[str, str]], limit: int
) -> tuple[list[Any], bool]:
    """Follow `nextPageToken` until the window is covered or `limit` is hit.

    Returns the rows and whether upstream had more to give. That flag is the
    only honest completeness signal available: the caller cannot tell a window
    with no events from a window whose events were never fetched, and
    answering "no events" for the second is how Friday went missing.

    One row past `limit` is requested deliberately — seeing it is what proves
    truncation, rather than inferring it from a full page.
    """
    calendar = quote(config.calendar, safe="")
    path = f"/calendar/v3/calendars/{calendar}/events"
    rows: list[Any] = []
    token = ""
    for _ in range(MAX_PAGES):
        page = list(query)
        page.append(("maxResults", str(min(PAGE_SIZE, limit + 1 - len(rows)))))
        if token:
            page.append(("pageToken", token))
        response = _api_request(config, "GET", path, query=page)
        items = response.get("items", [])
        if not isinstance(items, list):
            raise BridgeError("upstream_invalid_shape")
        rows.extend(items)
        if len(rows) > limit:
            return rows[:limit], True
        token = response.get("nextPageToken", "")
        if not isinstance(token, str):
            raise BridgeError("upstream_invalid_shape")
        if not token:
            return rows, False
    return rows[:limit], True


def _render(value: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Render one calendar payload as both text and `structuredContent`.

    Both, always. Where a bridge sends text alone the gateway falls back to it
    (`harness/tools/gateway.py`), so `mcp_result` reaches the harness as a
    serialized JSON string; the evidence resolver walks dicts and lists only,
    so a string ends the walk and no `mcp_result.<field>` criterion can ever
    resolve. Since `P3_SIDE_EFFECT_VERIFIABILITY` requires an observational
    criterion on exactly the steps that write to a calendar, that combination
    made every such step unsatisfiable — `task_5c3dc0b5` (2026-07-29) burned
    its whole step budget failing to prove an event it had already created.
    The search bridges gained `structuredContent` on 2026-07-19 for a
    different reason (per-result redaction); the calendar was left behind.
    """
    redacted = _redact(value)
    assert isinstance(redacted, dict)
    text = encoded(redacted)
    if len(text.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    return text, redacted


def tool_list_events(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    _reject_unknown(arguments, {"time_min", "time_max", "query", "max_results"})
    time_min = _required_string(arguments, "time_min", 100)
    time_max = _required_string(arguments, "time_max", 100)
    minimum = _parse_datetime(time_min, "time_min")
    maximum = _parse_datetime(time_max, "time_max")
    if maximum <= minimum or maximum - minimum > MAX_WINDOW:
        raise BridgeError("invalid_argument:time_max")
    query_text = _optional_string(arguments, "query", 1_000)
    max_results = arguments.get("max_results", MAX_EVENTS)
    if (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or not 1 <= max_results <= MAX_EVENTS
    ):
        raise BridgeError("invalid_argument:max_results")
    query = [
        ("timeMin", time_min),
        ("timeMax", time_max),
        ("singleEvents", "true"),
        ("orderBy", "startTime"),
    ]
    if query_text is not None:
        query.append(("q", query_text))
    rows, more = _list_event_pages(config, query, max_results)
    results = [_project_event(row, summary_only=True) for row in rows]
    value: dict[str, Any] = {"results": results, "truncated": more}
    redacted = _redact(value)
    assert isinstance(redacted, dict)
    rendered = encoded(redacted)
    while len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES and redacted["results"]:
        redacted["results"].pop()
        redacted["truncated"] = True
        rendered = encoded(redacted)
    if len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    return rendered, redacted


def tool_get_event(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any] | None]:
    _reject_unknown(arguments, {"event_id"})
    event_id = _event_id(arguments)
    calendar = quote(config.calendar, safe="")
    response = _api_request(
        config,
        "GET",
        f"/calendar/v3/calendars/{calendar}/events/{quote(event_id, safe='')}",
    )
    return _render({"event": _project_event(response)})


def tool_create_event(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any] | None]:
    allowed = {"event_id", "summary", "start", "end", "description", "location"}
    _reject_unknown(arguments, allowed)
    event_id = _event_id(arguments)
    summary = _required_string(arguments, "summary", 2_000)
    start = _required_string(arguments, "start", 100)
    end = _required_string(arguments, "end", 100)
    start_value, end_value = _event_bounds(start, end)
    payload: dict[str, Any] = {
        "id": event_id,
        "summary": summary,
        "start": start_value,
        "end": end_value,
    }
    for name, maximum in (("description", 20_000), ("location", 2_000)):
        value = _optional_string(arguments, name, maximum)
        if value is not None:
            payload[name] = value
    calendar = quote(config.calendar, safe="")
    try:
        response = _api_request(
            config,
            "POST",
            f"/calendar/v3/calendars/{calendar}/events",
            query=[("sendUpdates", "none")],
            payload=payload,
        )
    except UpstreamHTTPError as error:
        if error.status == 409:
            existing = _api_request(
                config,
                "GET",
                f"/calendar/v3/calendars/{calendar}/events/{quote(event_id, safe='')}",
            )
            if not _same_created_event(existing, payload):
                raise BridgeError("event_id_collision") from None
            return _render({"event": _project_event(existing), "idempotent_replay": True})
        raise
    return _render({"event": _project_event(response)})


def tool_update_event(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any] | None]:
    allowed = {"event_id", "summary", "start", "end", "description", "location"}
    _reject_unknown(arguments, allowed)
    event_id = _event_id(arguments)
    payload: dict[str, Any] = {}
    for name, maximum in (
        ("summary", 2_000),
        ("description", 20_000),
        ("location", 2_000),
    ):
        value = _optional_string(arguments, name, maximum)
        if value is not None:
            payload[name] = value
    start_raw = arguments.get("start")
    end_raw = arguments.get("end")
    if "start" in arguments and not isinstance(start_raw, str):
        raise BridgeError("invalid_argument:start")
    if "end" in arguments and not isinstance(end_raw, str):
        raise BridgeError("invalid_argument:end")
    if isinstance(start_raw, str) and isinstance(end_raw, str):
        payload["start"], payload["end"] = _event_bounds(start_raw, end_raw)
    else:
        if isinstance(start_raw, str):
            payload["start"] = _event_time(start_raw, "start")[0]
        if isinstance(end_raw, str):
            payload["end"] = _event_time(end_raw, "end")[0]
    if not payload:
        raise BridgeError("invalid_argument:update")
    calendar = quote(config.calendar, safe="")
    response = _api_request(
        config,
        "PATCH",
        f"/calendar/v3/calendars/{calendar}/events/{quote(event_id, safe='')}",
        query=[("sendUpdates", "none")],
        payload=payload,
    )
    return _render({"event": _project_event(response)})


def tool_delete_event(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any] | None]:
    """Cancel one event on the pinned calendar by its stable event ID.

    The only tool here that destroys calendar data, and the only one that lets
    the harness retract a write it should not have made — until 2026-07-29 an
    uncommanded `create_event` could be undone only by hand.

    Two upstream absences are deliberately not the same answer. A 410 means the
    event existed and is already cancelled, so the caller's intent holds and a
    retry after an ambiguous failure resolves to the same success. A 404 means
    no such event, which is a wrong `event_id` rather than a completed
    deletion, and calling it success would report a removal that never
    happened.
    """
    _reject_unknown(arguments, {"event_id"})
    event_id = _event_id(arguments)
    calendar = quote(config.calendar, safe="")
    path = f"/calendar/v3/calendars/{calendar}/events/{quote(event_id, safe='')}"
    already_cancelled = False
    try:
        _api_no_content(config, "DELETE", path, query=[("sendUpdates", "none")])
    except UpstreamHTTPError as error:
        if error.status == 404:
            raise BridgeError("event_not_found") from None
        if error.status != 410:
            raise
        already_cancelled = True
    value: dict[str, Any] = {"event": {"event_id": event_id, "status": "cancelled"}}
    if already_cancelled:
        value["idempotent_replay"] = True
    return _render(value)


_EVENT_ID_SCHEMA = {
    "type": "string",
    "format": "base32hex_id",
    "pattern": "^[0-9a-v]{5,1024}$",
    "maxLength": 1024,
}
_CREATE_EVENT_ID_SCHEMA = {
    **_EVENT_ID_SCHEMA,
    "x-nous-generated": "idempotency-sha256-hex-32",
}
_TIME_SCHEMA = {
    "type": "string",
    "maxLength": 100,
    "description": "YYYY-MM-DD for all-day events, or RFC 3339 with an explicit UTC offset.",
}

# Create and update are non-destructive by MCP's meaning of the word: create is
# idempotent on a caller-supplied event ID and update patches only four fields
# of an existing event. Neither deletes nor overwrites unrelated calendar data,
# so each carries an explicit annotation rather than the read-only default.
# `delete_event` is the one tool that removes data and says so. The annotation
# is a claim this bridge makes about itself and carries no authority in the
# harness — Phase 5 §6 treats server annotations as third-party claims, and
# every MCP tool is registered `external` with `confirmation_policy: "always"`
# regardless of what is asserted here.
_READ = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}
_WRITE = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}
_DESTRUCTIVE = {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True}

TOOLS: dict[str, tuple[str, dict[str, Any], Any, dict[str, Any]]] = {
    "list_events": (
        "List events in a bounded RFC 3339 time window on the pinned calendar. "
        "Returns summary, start, end, status and event_id per event; call "
        "get_event for one event's description and location. The whole window "
        "is fetched, so `truncated` is true only when events were genuinely "
        "left out — when it is true the listing is a prefix, not the window.",
        {
            "type": "object",
            "properties": {
                "time_min": {"type": "string", "maxLength": 100},
                "time_max": {"type": "string", "maxLength": 100},
                "query": {"type": "string", "maxLength": 1000},
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_EVENTS,
                    "default": MAX_EVENTS,
                },
            },
            "required": ["time_min", "time_max"],
            "additionalProperties": False,
        },
        tool_list_events,
        _READ,
    ),
    "get_event": (
        "Get one event by its stable event ID from the pinned calendar.",
        {
            "type": "object",
            "properties": {"event_id": _EVENT_ID_SCHEMA},
            "required": ["event_id"],
            "additionalProperties": False,
        },
        tool_get_event,
        _READ,
    ),
    "create_event": (
        "Create an attendee-free event with an infrastructure-generated idempotent event ID.",
        {
            "type": "object",
            "properties": {
                "event_id": _CREATE_EVENT_ID_SCHEMA,
                "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
                "start": _TIME_SCHEMA,
                "end": _TIME_SCHEMA,
                "description": {"type": "string", "maxLength": 20000},
                "location": {"type": "string", "maxLength": 2000},
            },
            "required": ["event_id", "summary", "start", "end"],
            "additionalProperties": False,
        },
        tool_create_event,
        _WRITE,
    ),
    "update_event": (
        "Patch only title, times, description, or location on one pinned-calendar event.",
        {
            "type": "object",
            "properties": {
                "event_id": _EVENT_ID_SCHEMA,
                "summary": {"type": "string", "maxLength": 2000},
                "start": _TIME_SCHEMA,
                "end": _TIME_SCHEMA,
                "description": {"type": "string", "maxLength": 20000},
                "location": {"type": "string", "maxLength": 2000},
            },
            "required": ["event_id"],
            "additionalProperties": False,
        },
        tool_update_event,
        _WRITE,
    ),
    "delete_event": (
        "Permanently cancel one event on the pinned calendar by its stable event ID.",
        {
            "type": "object",
            "properties": {"event_id": _EVENT_ID_SCHEMA},
            "required": ["event_id"],
            "additionalProperties": False,
        },
        tool_delete_event,
        _DESTRUCTIVE,
    ),
}


def main() -> None:
    run_server(
        config=_parse_args(sys.argv[1:]),
        tools=TOOLS,
        server_name=SERVER_NAME,
        server_version=SERVER_VERSION,
        bridge_error=BridgeError,
        redact=_redact_text,
    )


if __name__ == "__main__":
    main()
