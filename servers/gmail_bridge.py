"""Narrow stdlib-only stdio MCP bridge for one Gmail mailbox, read-only.

The bridge exposes exactly two reads — a bounded listing and one message's
detail — over the `gmail.readonly` scope. It never sends, modifies, trashes,
or labels anything, and it cannot return a message body: reads ask Gmail for
`format=metadata`, and the projection then names every field it emits, so a
provider that answers with more than was asked for still yields metadata only.
That is `BUILD_SPEC_PHASE7.md` §9 ("no full mail bodies, attachments, or
binary content in v1") expressed where it can actually be enforced.

OAuth material arrives only through MCP_CREDENTIAL, access tokens live in
process memory, redirects are refused, and observations are redacted and
capped before they reach the harness gateway. The credential is a *separate*
refresh token from the calendar bridge's, minted from the same Google OAuth
client under this one scope, so neither mailbox nor calendar authority is
reachable through the other's token.

The OAuth refresh here deliberately mirrors `gcal_bridge.py` rather than
sharing it: `http_bridge.py` holds what is identical for every provider, and
authentication is named there as what stays in the provider adapter.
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
    redact,
)
from stdio_mcp import run_server

SERVER_NAME = "nous-gmail-bridge"
SERVER_VERSION = "1.0.0"
OUTPUT_LIMIT_BYTES = 200_000
# A listing costs one request per message — Gmail's list returns ids only, and
# metadata comes from a per-id read — so the ceiling is a latency budget as
# much as a size one.
MAX_MESSAGES = 50
DEFAULT_MESSAGES = 25
PAGE_SIZE = 100
# Independent of the token stream, so a provider dribbling one id per page
# cannot hold the call open indefinitely.
MAX_PAGES = 10

# Gmail's machine-assigned bulk categories. Primary is their complement by
# default; Updates alone may be opted in for transactional confirmations.
EXCLUDED_CATEGORIES = ("promotions", "social", "updates", "forums")

# Requested per read, and the only headers either projection reads. A listing
# asks for less than the detail read for the same reason it drops the snippet.
LIST_HEADERS = ("From", "Subject")
DETAIL_HEADERS = ("From", "Subject", "To", "Cc")

MAX_ADDRESS_CHARS = 2_000
MAX_SUBJECT_CHARS = 2_000
MAX_SNIPPET_CHARS = 1_000
MAX_LABELS = 50

# Gmail ids are hex today, but the pattern's job is not to predict Google's
# id format — it is to guarantee that an id taken from a listing and pasted
# into a URL path cannot carry a slash, a dot segment, or a query.
_MESSAGE_ID_RE = re.compile(r"^[0-9A-Za-z_-]{5,256}$")

_access_token = ""
_access_token_expiry = 0.0


def _base_origin(value: str) -> str:
    return base_origin(value, message="base must be one HTTPS origin without credentials")


def _pinned_user(value: str) -> str:
    """`me` only: the mailbox is whichever account the credential belongs to.

    Accepting an address here would make the reachable mailbox an argument
    rather than a property of the token.
    """
    if value != "me":
        raise argparse.ArgumentTypeError("--user must be me")
    return value


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--api-base", required=True, type=_base_origin)
    parser.add_argument("--token-base", required=True, type=_base_origin)
    parser.add_argument("--user", required=True, type=_pinned_user)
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

    The secret set is dynamic — it grows an access token once one has been
    fetched — so it is recomputed per call rather than bound at startup.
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
    config: argparse.Namespace, path: str, query: list[tuple[str, str]], token: str
) -> dict[str, Any]:
    url = f"{config.api_base}{path}?{urlencode(query)}"
    headers = {"accept": "application/json", "authorization": f"Bearer {token}"}
    return read_json(Request(url, headers=headers, method="GET"))


def _api_request(
    config: argparse.Namespace, path: str, query: list[tuple[str, str]]
) -> dict[str, Any]:
    """Call the API once, refreshing the token and retrying exactly one 401."""
    token = _token(config)
    try:
        return _api_request_once(config, path, query, token)
    except UpstreamHTTPError as error:
        if error.status != 401:
            raise
    return _api_request_once(config, path, query, _token(config, force=True))


def _messages_path(config: argparse.Namespace) -> str:
    return f"/gmail/v1/users/{quote(config.user, safe='')}/messages"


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


def _headers(value: dict[str, Any]) -> dict[str, str]:
    """Index the requested headers by lowercased name, first occurrence winning.

    A message can carry the same header twice; taking the first match keeps
    one repeated header from becoming a second projected value.
    """
    payload = value.get("payload")
    rows = payload.get("headers") if isinstance(payload, dict) else None
    result: dict[str, str] = {}
    if not isinstance(rows, list):
        return result
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        item = row.get("value")
        if isinstance(name, str) and isinstance(item, str) and name.lower() not in result:
            result[name.lower()] = item
    return result


def _received_at(value: dict[str, Any]) -> str:
    """Gmail's `internalDate` (epoch milliseconds) as an RFC 3339 UTC instant.

    The `Date` header is sender-supplied free text in a format that varies and
    can be absent or a lie; `internalDate` is Google's own receipt time, and
    normalizing it here means a caller never parses a date out of prose.
    """
    raw = value.get("internalDate")
    if isinstance(raw, bool) or not isinstance(raw, str | int):
        return ""
    try:
        milliseconds = int(raw)
    except ValueError:
        return ""
    try:
        moment = dt.datetime.fromtimestamp(milliseconds // 1000, dt.UTC)
    except (OSError, OverflowError, ValueError):
        return ""
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _labels(value: dict[str, Any]) -> list[str]:
    rows = value.get("labelIds")
    if not isinstance(rows, list):
        return []
    return [item[:100] for item in rows[:MAX_LABELS] if isinstance(item, str)]


def _project_message(value: object, *, summary_only: bool = False) -> dict[str, Any]:
    """Normalize one upstream message onto a fixed, body-free field set.

    Named fields only, in both directions: nothing Gmail sends outside this
    set survives — not `payload.body`, not `parts`, not an `attachmentId` —
    and nothing absent turns into a missing key.

    `summary_only` is the listing projection, which additionally drops the
    snippet and the recipients. The gateway recognizes exactly this fixed
    six-field shape and can redact one unsafe field without erasing the fact
    that the message matched. A snippet is arbitrary sender-controlled text,
    so it remains available only through the single-message detail read;
    unknown listing shapes still fail closed at the gateway.
    """
    if not isinstance(value, dict):
        raise BridgeError("upstream_invalid_shape")
    headers = _headers(value)

    def clean(name: str, maximum: int) -> str:
        item = value.get(name)
        return item[:maximum] if isinstance(item, str) else ""

    projected = {
        "from": headers.get("from", "")[:MAX_ADDRESS_CHARS],
        "label_ids": _labels(value),
        "message_id": clean("id", 256),
        "received_at": _received_at(value),
        "subject": headers.get("subject", "")[:MAX_SUBJECT_CHARS],
        "thread_id": clean("threadId", 256),
    }
    if summary_only:
        return projected
    return {
        **projected,
        "cc": headers.get("cc", "")[:MAX_ADDRESS_CHARS],
        "snippet": clean("snippet", MAX_SNIPPET_CHARS),
        "to": headers.get("to", "")[:MAX_ADDRESS_CHARS],
    }


def _list_message_ids(
    config: argparse.Namespace, query: list[tuple[str, str]], limit: int
) -> tuple[list[str], bool]:
    """Follow `nextPageToken` until the query is exhausted or `limit` is hit.

    Returns the ids and whether upstream had more to give. That flag is the
    only honest completeness signal available: the caller cannot tell a query
    that matched nothing from one whose matches were never fetched, and
    reporting the second as the first is how a calendar window lost a whole
    day (`task_e1b96871`, 2026-07-31).

    One id past `limit` is requested deliberately — seeing it is what proves
    truncation, rather than inferring it from a full page.
    """
    path = _messages_path(config)
    ids: list[str] = []
    token = ""
    for _ in range(MAX_PAGES):
        page = list(query)
        page.append(("maxResults", str(min(PAGE_SIZE, limit + 1 - len(ids)))))
        if token:
            page.append(("pageToken", token))
        response = _api_request(config, path, page)
        rows = response.get("messages", [])
        if not isinstance(rows, list):
            raise BridgeError("upstream_invalid_shape")
        for row in rows:
            if not isinstance(row, dict):
                raise BridgeError("upstream_invalid_shape")
            identifier = row.get("id")
            if not isinstance(identifier, str) or _MESSAGE_ID_RE.fullmatch(identifier) is None:
                raise BridgeError("upstream_invalid_shape")
            ids.append(identifier)
        if len(ids) > limit:
            return ids[:limit], True
        token = response.get("nextPageToken", "")
        if not isinstance(token, str):
            raise BridgeError("upstream_invalid_shape")
        if not token:
            return ids, False
    return ids[:limit], True


def _metadata(config: argparse.Namespace, message_id: str, headers: tuple[str, ...]) -> Any:
    query = [("format", "metadata")]
    query.extend(("metadataHeaders", name) for name in headers)
    path = f"{_messages_path(config)}/{quote(message_id, safe='')}"
    return _api_request(config, path, query)


def _render(value: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Render one payload as both text and `structuredContent`.

    Both, always. Where a bridge sends text alone the gateway falls back to it
    (`harness/tools/gateway.py`), so `mcp_result` reaches the harness as a
    serialized JSON string; the evidence resolver walks dicts and lists only,
    so a string ends the walk and no `mcp_result.<field>` criterion can ever
    resolve.
    """
    redacted = _redact(value)
    assert isinstance(redacted, dict)
    text = encoded(redacted)
    if len(text.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    return text, redacted


def tool_list_messages(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    _reject_unknown(arguments, {"query", "max_results", "include_updates"})
    query_text = _optional_string(arguments, "query", 1_000)
    include_updates = arguments.get("include_updates", False)
    if not isinstance(include_updates, bool):
        raise BridgeError("invalid_argument:include_updates")
    if include_updates and (query_text is None or not query_text.strip()):
        raise BridgeError("invalid_argument:query")
    max_results = arguments.get("max_results", DEFAULT_MESSAGES)
    if (
        isinstance(max_results, bool)
        or not isinstance(max_results, int)
        or not 1 <= max_results <= MAX_MESSAGES
    ):
        raise BridgeError("invalid_argument:max_results")
    # Spam, trash, and Gmail's machine-assigned bulk categories are excluded
    # at the provider rather than filtered after the fact, so their content
    # never enters this process at all.
    #
    # Primary is stated as the absence of the four bulk categories rather than
    # as `category:primary` because the two are not equivalent: uncategorized
    # mail matches no positive `category:` term. Transactional confirmations
    # are frequently machine-labelled Updates, so callers may opt that one
    # category in explicitly; promotions, social, and forums stay unreachable.
    # The caller's own query is parenthesized because Gmail's OR binds looser
    # than juxtaposition: `-category:promotions from:a OR from:b` would list
    # promotions from `b`.
    terms = [
        f"-category:{name}"
        for name in EXCLUDED_CATEGORIES
        if name != "updates" or not include_updates
    ]
    if query_text is not None:
        terms.append(f"({query_text})")
    query = [("includeSpamTrash", "false"), ("q", " ".join(terms))]
    ids, more = _list_message_ids(config, query, max_results)
    results = [
        _project_message(_metadata(config, identifier, LIST_HEADERS), summary_only=True)
        for identifier in ids
    ]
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


def tool_get_message(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    _reject_unknown(arguments, {"message_id"})
    message_id = _required_string(arguments, "message_id", 256, pattern=_MESSAGE_ID_RE)
    try:
        response = _metadata(config, message_id, DETAIL_HEADERS)
    except UpstreamHTTPError as error:
        if error.status == 404:
            raise BridgeError("message_not_found") from None
        raise
    return _render({"message": _project_message(response)})


_MESSAGE_ID_SCHEMA = {
    "type": "string",
    "pattern": "^[0-9A-Za-z_-]{5,256}$",
    "maxLength": 256,
}

# Every tool here is a read, and unlike the calendar bridge there is no write
# to distinguish them from. The annotation is a claim this bridge makes about
# itself and carries no authority in the harness — Phase 5 §6 treats server
# annotations as third-party claims, and every MCP tool is registered
# `external` with `confirmation_policy: "always"` regardless.
_READ = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}

TOOLS: dict[str, tuple[str, dict[str, Any], Any, dict[str, Any]]] = {
    "list_messages": (
        "List Gmail. Primary default excludes spam/trash/promotions/social/updates/"
        "forums. Reservation discovery: set `include_updates:true`, max_results 50, "
        "and query `(reservation OR reserva OR booking) newer_than:14d`; preserve OR "
        "because bare terms are literal AND. Gmail labels confirmations Updates. If "
        "`truncated`, split with `after:YYYY/MM/DD before:YYYY/MM/DD`. Returns "
        "`results`,`truncated`; rows have from, subject, received_at, message_id. "
        "`redacted_fields` means matched; use safe fields.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 1000},
                "include_updates": {"type": "boolean", "default": False},
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_MESSAGES,
                    "default": DEFAULT_MESSAGES,
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        tool_list_messages,
        _READ,
    ),
    "get_message": (
        "Get one message's metadata by its id. Returns `message`, an object "
        "with from, to, cc, subject, label_ids, received_at, message_id, "
        "thread_id, and Gmail's own short snippet — so the subject is at "
        "`message.subject`. Never returns the message body or any attachment.",
        {
            "type": "object",
            "properties": {"message_id": _MESSAGE_ID_SCHEMA},
            "required": ["message_id"],
            "additionalProperties": False,
        },
        tool_get_message,
        _READ,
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
