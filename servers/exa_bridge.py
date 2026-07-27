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
from urllib.parse import urlsplit
from urllib.request import Request

from http_bridge import (
    BridgeError,
    base_origin,
    clean_string,
    encoded,
    read_json,
    redact,
    required_string,
)
from stdio_mcp import run_server

SERVER_NAME = "nous-exa-bridge"
SERVER_VERSION = "1.1.0"
OUTPUT_LIMIT_BYTES = 200_000


def _base_origin(value: str) -> str:
    return base_origin(value, message="--base must be one HTTP(S) origin without credentials")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--base", required=True, type=_base_origin)
    return parser.parse_args(argv)


def _render_contents(result: dict[str, Any], credential: str) -> str:
    value = redact({"results": [result], "truncated": False}, (credential,))
    rendered = encoded(value)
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
        if len(encoded(candidate).encode("utf-8")) <= OUTPUT_LIMIT_BYTES:
            low = middle
        else:
            high = middle - 1
    return encoded({"results": [dict(rows[0], text=content[:low])], "truncated": True})


def _post(config: argparse.Namespace, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    credential = os.environ.get("MCP_CREDENTIAL", "")
    if not credential:
        raise BridgeError("credential_required")
    request = Request(
        f"{config.base}{path}",
        data=encoded(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "content-type": "application/json",
            "x-api-key": credential,
        },
        method="POST",
    )
    return read_json(request)


def _public_url(arguments: dict[str, Any]) -> str:
    value = required_string(arguments, "url", 4096)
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
    query = required_string(arguments, "query", 10_000)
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
                "author": clean_string(row.get("author"), maximum=2000),
                "published_date": clean_string(row.get("publishedDate"), maximum=100),
                "score": row.get("score") if isinstance(row.get("score"), int | float) else None,
                "title": clean_string(row.get("title"), maximum=2000),
                "url": clean_string(row.get("url"), maximum=4096),
            }
        )
    # structuredContent mirrors the text so the harness gateway can redact a
    # single dirty result instead of failing the whole observation when one
    # URL trips the entropy detector.
    value = redact({"results": results}, (os.environ.get("MCP_CREDENTIAL", ""),))
    rendered = encoded(value)
    if len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    assert isinstance(value, dict)
    return rendered, value


def tool_get_contents(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    url = _public_url(arguments)
    # maxAgeHours=0 fetches the page now. Omitted, /contents serves Exa's stored
    # crawl with nothing in the response saying how old it is: a "weather
    # tomorrow" task got a three-month-old AccuWeather page, read the weekday
    # off it, and reported it to the user as today's forecast (task_e3d5d58e,
    # 2026-07-27). A fetch tool that silently answers from cache is worse than
    # one that fails, so prefer the live crawl and let a failure be visible.
    # `livecrawl` is the deprecated spelling of the same control.
    response = _post(config, "/contents", {"ids": [url], "text": True, "maxAgeHours": 0})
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
            "title": clean_string(row.get("title"), maximum=2000),
            "url": clean_string(row.get("url"), maximum=4096) or url,
            # Carried through so a stale page is legible as stale downstream;
            # `search` has always rendered it.
            "published_date": clean_string(row.get("publishedDate"), maximum=64),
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


def main() -> None:
    run_server(
        config=_parse_args(sys.argv[1:]),
        tools=TOOLS,
        server_name=SERVER_NAME,
        server_version=SERVER_VERSION,
        bridge_error=BridgeError,
    )


if __name__ == "__main__":
    main()
