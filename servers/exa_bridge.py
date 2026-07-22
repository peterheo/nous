"""Narrow stdlib-only stdio MCP bridge for Exa search and contents APIs.

The operator supplies one base origin by argv and the harness injects the Exa
key only as MCP_CREDENTIAL. This process exposes two read-only tools, follows
no redirects, performs no filesystem writes, and caps every successful result
at 200,000 bytes before it reaches the harness gateway.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PROTOCOL_VERSION = "2025-11-25"
SERVER_NAME = "nous-exa-bridge"
SERVER_VERSION = "1.1.0"
OUTPUT_LIMIT_BYTES = 200_000
UPSTREAM_LIMIT_BYTES = 5_000_000


class BridgeError(RuntimeError):
    """A stable, credential-free error safe to return over MCP."""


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
        raise argparse.ArgumentTypeError("--base must be one HTTP(S) origin without credentials")
    return value.rstrip("/")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--base", required=True, type=_base_origin)
    return parser.parse_args(argv)


def _clean_string(value: object, *, maximum: int) -> str:
    return value[:maximum] if isinstance(value, str) else ""


def _redact(value: object, credential: str) -> object:
    if not credential:
        return value
    if isinstance(value, str):
        return value.replace(credential, "[REDACTED]")
    if isinstance(value, list):
        return [_redact(item, credential) for item in value]
    if isinstance(value, dict):
        return {str(key): _redact(item, credential) for key, item in value.items()}
    return value


def _encoded(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _render_contents(result: dict[str, Any], credential: str) -> str:
    value = _redact({"results": [result], "truncated": False}, credential)
    rendered = _encoded(value)
    if len(rendered.encode("utf-8")) <= OUTPUT_LIMIT_BYTES:
        return rendered

    assert isinstance(value, dict)
    rows = value["results"]
    assert isinstance(rows, list) and isinstance(rows[0], dict)
    content = str(rows[0]["text"])
    low, high = 0, len(content)
    while low < high:
        middle = (low + high + 1) // 2
        candidate_row = dict(rows[0], text=content[:middle])
        candidate = {"results": [candidate_row], "truncated": True}
        if len(_encoded(candidate).encode("utf-8")) <= OUTPUT_LIMIT_BYTES:
            low = middle
        else:
            high = middle - 1
    return _encoded({"results": [dict(rows[0], text=content[:low])], "truncated": True})


def _post(config: argparse.Namespace, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    credential = os.environ.get("MCP_CREDENTIAL", "")
    if not credential:
        raise BridgeError("credential_required")
    request = Request(
        f"{config.base}{path}",
        data=_encoded(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "content-type": "application/json",
            "x-api-key": credential,
        },
        method="POST",
    )
    try:
        with build_opener(_NoRedirects).open(request, timeout=30) as response:
            body = response.read(UPSTREAM_LIMIT_BYTES + 1)
    except HTTPError as error:
        raise BridgeError(f"upstream_http_error:{error.code}") from None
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


def _required_string(arguments: dict[str, Any], name: str, maximum: int) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise BridgeError(f"invalid_argument:{name}")
    return value


def _public_url(arguments: dict[str, Any]) -> str:
    value = _required_string(arguments, "url", 4096)
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise BridgeError("invalid_argument:url")
    hostname = str(parsed.hostname).casefold()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise BridgeError("private_target_denied")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise BridgeError("private_target_denied")
    return value


def _result_count(arguments: dict[str, Any]) -> int:
    value = arguments.get("num_results", 5)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
        raise BridgeError("invalid_argument:num_results")
    return value


def tool_search(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    query = _required_string(arguments, "query", 10_000)
    count = _result_count(arguments)
    response = _post(
        config,
        "/search",
        {"query": query, "numResults": count, "contents": {"text": False}},
    )
    rows = response.get("results")
    if not isinstance(rows, list):
        raise BridgeError("upstream_invalid_shape")
    results: list[dict[str, Any]] = []
    for row in rows[:count]:
        if not isinstance(row, dict):
            continue
        results.append(
            {
                "author": _clean_string(row.get("author"), maximum=2000),
                "published_date": _clean_string(row.get("publishedDate"), maximum=100),
                "score": row.get("score") if isinstance(row.get("score"), int | float) else None,
                "title": _clean_string(row.get("title"), maximum=2000),
                "url": _clean_string(row.get("url"), maximum=4096),
            }
        )
    # structuredContent mirrors the text so the harness gateway can redact a
    # single dirty result instead of failing the whole observation when one
    # URL trips the entropy detector.
    value = _redact({"results": results}, os.environ.get("MCP_CREDENTIAL", ""))
    rendered = _encoded(value)
    if len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    assert isinstance(value, dict)
    return rendered, value


def tool_get_contents(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    url = _public_url(arguments)
    response = _post(config, "/contents", {"ids": [url], "text": True})
    rows = response.get("results")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise BridgeError("upstream_invalid_shape")
    row = rows[0]
    text = row.get("text")
    if not isinstance(text, str):
        raise BridgeError("upstream_invalid_shape")
    rendered = _render_contents(
        {
            "text": text,
            "title": _clean_string(row.get("title"), maximum=2000),
            "url": _clean_string(row.get("url"), maximum=4096) or url,
        },
        os.environ.get("MCP_CREDENTIAL", ""),
    )
    structured = json.loads(rendered)
    assert isinstance(structured, dict)
    return rendered, structured


TOOLS: dict[str, tuple[str, dict[str, Any], Any]] = {
    "search": (
        "Search the public web with Exa semantic search; returns metadata without page text.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 10000},
                "num_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        tool_search,
    ),
    "get_contents": (
        "Fetch capped text for one public result URL through the Exa contents API.",
        {
            "type": "object",
            "properties": {"url": {"type": "string", "maxLength": 4096}},
            "required": ["url"],
            "additionalProperties": False,
        },
        tool_get_contents,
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
        outcome = entry[2](config, arguments)
    except BridgeError as error:
        text = str(error)
        credential = os.environ.get("MCP_CREDENTIAL", "")
        if credential:
            text = text.replace(credential, "[REDACTED]")
        _tool_result(request_id, text=text, is_error=True)
    except Exception:
        _tool_result(request_id, text="bridge_internal_error", is_error=True)
    else:
        text, structured = outcome if isinstance(outcome, tuple) else (outcome, None)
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
                                "readOnlyHint": True,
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
