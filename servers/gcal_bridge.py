"""Narrow stdlib-only stdio MCP bridge for one Google Calendar.

The bridge exposes two reads and two attendee-free writes against the operator's
primary calendar. OAuth material arrives only through MCP_CREDENTIAL, access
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
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PROTOCOL_VERSION = "2025-11-25"
SERVER_NAME = "nous-gcal-bridge"
SERVER_VERSION = "1.0.0"
OUTPUT_LIMIT_BYTES = 200_000
UPSTREAM_LIMIT_BYTES = 5_000_000
MAX_WINDOW = dt.timedelta(days=62)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_EVENT_ID_RE = re.compile(r"^[0-9a-v]{5,1024}$")

_access_token = ""
_access_token_expiry = 0.0


class BridgeError(RuntimeError):
    """A stable, credential-free error safe to return over MCP."""


class UpstreamHTTPError(BridgeError):
    def __init__(self, status: int) -> None:
        super().__init__(f"upstream_http_error:{status}")
        self.status = status


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _base_origin(value: str) -> str:
    parsed = urlsplit(value)
    local_http = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"}
    if (
        parsed.scheme not in {"http", "https"}
        or (parsed.scheme == "http" and not local_http)
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise argparse.ArgumentTypeError("base must be one HTTPS origin without credentials")
    return value.rstrip("/")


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


def _encoded(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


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
    secrets = _secret_values()
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _redact(item) for key, item in value.items()}
    return value


def _read_json(request: Request) -> dict[str, Any]:
    try:
        with build_opener(_NoRedirects).open(request, timeout=30) as response:
            body = response.read(UPSTREAM_LIMIT_BYTES + 1)
    except HTTPError as error:
        raise UpstreamHTTPError(error.code) from None
    except (URLError, OSError):
        raise BridgeError("upstream_transport_error") from None
    if len(body) > UPSTREAM_LIMIT_BYTES:
        raise BridgeError("upstream_response_too_large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BridgeError("upstream_invalid_json") from None
    if not isinstance(value, dict):
        raise BridgeError("upstream_invalid_shape")
    return value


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
        response = _read_json(request)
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
) -> dict[str, Any]:
    url = f"{config.api_base}{path}"
    if query:
        url = f"{url}?{urlencode(query)}"
    data = _encoded(payload).encode("utf-8") if payload is not None else None
    headers = {"accept": "application/json", "authorization": f"Bearer {token}"}
    if data is not None:
        headers["content-type"] = "application/json"
    return _read_json(Request(url, data=data, headers=headers, method=method))


def _api_request(
    config: argparse.Namespace,
    method: str,
    path: str,
    *,
    query: list[tuple[str, str]] | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    token = _token(config)
    try:
        return _api_request_once(config, method, path, query=query, payload=payload, token=token)
    except UpstreamHTTPError as error:
        if error.status != 401:
            raise
    token = _token(config, force=True)
    return _api_request_once(config, method, path, query=query, payload=payload, token=token)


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


def _project_event(value: object) -> dict[str, str]:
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

    return {
        "description": clean("description", 20_000),
        "end": boundary("end"),
        "event_id": clean("id", 1024),
        "location": clean("location", 2_000),
        "start": boundary("start"),
        "status": clean("status", 100),
        "summary": clean("summary", 2_000),
    }


def _render(value: dict[str, Any], *, structured: bool) -> tuple[str, dict[str, Any] | None]:
    redacted = _redact(value)
    assert isinstance(redacted, dict)
    text = _encoded(redacted)
    if len(text.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    return text, redacted if structured else None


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
    max_results = arguments.get("max_results", 25)
    if (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or not 1 <= max_results <= 25
    ):
        raise BridgeError("invalid_argument:max_results")
    query = [
        ("timeMin", time_min),
        ("timeMax", time_max),
        ("singleEvents", "true"),
        ("orderBy", "startTime"),
        ("maxResults", str(max_results)),
    ]
    if query_text is not None:
        query.append(("q", query_text))
    calendar = quote(config.calendar, safe="")
    response = _api_request(config, "GET", f"/calendar/v3/calendars/{calendar}/events", query=query)
    rows = response.get("items", [])
    if not isinstance(rows, list):
        raise BridgeError("upstream_invalid_shape")
    results = [_project_event(row) for row in rows[:max_results]]
    value: dict[str, Any] = {"results": results, "truncated": len(rows) > max_results}
    redacted = _redact(value)
    assert isinstance(redacted, dict)
    rendered = _encoded(redacted)
    while len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES and redacted["results"]:
        redacted["results"].pop()
        redacted["truncated"] = True
        rendered = _encoded(redacted)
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
    return _render({"event": _project_event(response)}, structured=False)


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
            return _render(
                {"event": _project_event(existing), "idempotent_replay": True},
                structured=False,
            )
        raise
    return _render({"event": _project_event(response)}, structured=False)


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
    return _render({"event": _project_event(response)}, structured=False)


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

TOOLS: dict[str, tuple[str, dict[str, Any], Any, bool]] = {
    "list_events": (
        "List up to 25 events in a bounded RFC 3339 time window on the pinned calendar.",
        {
            "type": "object",
            "properties": {
                "time_min": {"type": "string", "maxLength": 100},
                "time_max": {"type": "string", "maxLength": 100},
                "query": {"type": "string", "maxLength": 1000},
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 25,
                    "default": 25,
                },
            },
            "required": ["time_min", "time_max"],
            "additionalProperties": False,
        },
        tool_list_events,
        True,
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
        True,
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
        False,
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
        False,
    ),
}


def _respond(request_id: Any, result: dict[str, Any]) -> None:
    sys.stdout.write(_encoded({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n")
    sys.stdout.flush()


def _respond_error(request_id: Any, code: int, message: str) -> None:
    payload = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    sys.stdout.write(_encoded(payload) + "\n")
    sys.stdout.flush()


def _tool_result(
    request_id: Any,
    *,
    text: str,
    is_error: bool,
    structured: dict[str, Any] | None = None,
) -> None:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        result["structuredContent"] = structured
    _respond(request_id, result)


def _call(config: argparse.Namespace, request_id: Any, params: object) -> None:
    if not isinstance(params, dict):
        _tool_result(request_id, text="invalid_call", is_error=True)
        return
    entry = TOOLS.get(params.get("name"))
    if entry is None:
        _tool_result(request_id, text="unknown_tool", is_error=True)
        return
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        _tool_result(request_id, text="invalid_arguments", is_error=True)
        return
    try:
        text, structured = entry[2](config, arguments)
    except BridgeError as error:
        clean = _redact(str(error))
        assert isinstance(clean, str)
        _tool_result(request_id, text=clean, is_error=True)
    except Exception:
        _tool_result(request_id, text="bridge_internal_error", is_error=True)
    else:
        _tool_result(request_id, text=text, is_error=False, structured=structured)


def main() -> None:
    config = _parse_args(sys.argv[1:])
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue
        request_id = message["id"]
        method = message.get("method")
        if method == "initialize":
            _respond(
                request_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )
        elif method == "ping":
            _respond(request_id, {})
        elif method == "tools/list":
            _respond(
                request_id,
                {
                    "tools": [
                        {
                            "name": name,
                            "description": entry[0],
                            "inputSchema": entry[1],
                            "annotations": {
                                "readOnlyHint": entry[3],
                                "destructiveHint": False,
                                "openWorldHint": True,
                            },
                        }
                        for name, entry in TOOLS.items()
                    ]
                },
            )
        elif method == "tools/call":
            _call(config, request_id, message.get("params"))
        else:
            _respond_error(request_id, -32601, f"method not found: {method}")


if __name__ == "__main__":
    main()
