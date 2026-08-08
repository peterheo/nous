"""Narrow stdlib-only stdio MCP bridge for a self-hosted Firecrawl API.

The operator supplies one base origin by argv. User-provided page URLs remain
JSON request data sent to that origin; this process never fetches them itself.
It exposes only scrape and search, performs no filesystem writes, follows no
redirects, and emits at most 200,000 bytes for any successful tool result.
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

SERVER_NAME = "nous-firecrawl-bridge"
SERVER_VERSION = "1.1.0"
OUTPUT_LIMIT_BYTES = 200_000


def _base_origin(value: str) -> str:
    return base_origin(value, message="--base must be one HTTP(S) origin without credentials")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--base", required=True, type=_base_origin)
    return parser.parse_args(argv)


def _render_scrape(*, title: str, url: str, markdown: str, credential: str) -> str:
    value = redact(
        {"markdown": markdown, "title": title, "truncated": False, "url": url}, (credential,)
    )
    rendered = encoded(value)
    if len(rendered.encode("utf-8")) <= OUTPUT_LIMIT_BYTES:
        return rendered

    assert isinstance(value, dict)
    content = str(value["markdown"])
    low, high = 0, len(content)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = dict(value, markdown=content[:middle], truncated=True)
        if len(encoded(candidate).encode("utf-8")) <= OUTPUT_LIMIT_BYTES:
            low = middle
        else:
            high = middle - 1
    return encoded(dict(value, markdown=content[:low], truncated=True))


def _post(config: argparse.Namespace, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    credential = os.environ.get("MCP_CREDENTIAL", "")
    headers = {"accept": "application/json", "content-type": "application/json"}
    if credential:
        headers["authorization"] = f"Bearer {credential}"
    request = Request(
        f"{config.base}{path}",
        data=encoded(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    value = read_json(request)
    # Firecrawl reports refusals in-band with HTTP 200, so this stays here
    # rather than in the shared reader.
    if value.get("success") is False:
        raise BridgeError("upstream_rejected_request")
    return value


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


def _limit(arguments: dict[str, Any]) -> int:
    value = arguments.get("limit", 5)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
        raise BridgeError("invalid_argument:limit")
    return value


def tool_scrape(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    url = _public_url(arguments)
    response = _post(config, "/v1/scrape", {"url": url, "formats": ["markdown"]})
    data = response.get("data")
    if not isinstance(data, dict):
        raise BridgeError("upstream_invalid_shape")
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    title = clean_string(metadata.get("title"), maximum=2000)
    source_url = clean_string(metadata.get("sourceURL"), maximum=4096) or url
    markdown = data.get("markdown")
    if not isinstance(markdown, str):
        raise BridgeError("upstream_invalid_shape")
    rendered = _render_scrape(
        title=title,
        url=source_url,
        markdown=markdown,
        credential=os.environ.get("MCP_CREDENTIAL", ""),
    )
    structured = json.loads(rendered)
    assert isinstance(structured, dict)
    return rendered, structured


def tool_search(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    query = required_string(arguments, "query", 10_000)
    limit = _limit(arguments)
    response = _post(config, "/v1/search", {"query": query, "limit": limit})
    rows = response.get("data")
    if isinstance(rows, dict):
        rows = rows.get("web")
    if not isinstance(rows, list):
        raise BridgeError("upstream_invalid_shape")
    results: list[dict[str, str]] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        result = {
            "description": clean_string(
                row.get("description") or row.get("snippet"), maximum=12_000
            ),
            "title": clean_string(row.get("title"), maximum=2000),
            "url": clean_string(row.get("url"), maximum=4096),
        }
        results.append(result)
    # structuredContent mirrors the text so the harness gateway can redact a
    # single dirty result instead of failing the whole observation when one
    # URL trips the entropy detector.
    value = redact({"results": results}, (os.environ.get("MCP_CREDENTIAL", ""),))
    rendered = encoded(value)
    if len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    assert isinstance(value, dict)
    return rendered, value


TOOLS: dict[str, tuple[str, dict[str, Any], Any]] = {
    "scrape": (
        "Fetch one operator-requested public page through self-hosted Firecrawl and return capped markdown.",
        {
            "type": "object",
            "properties": {"url": {"type": "string", "maxLength": 4096}},
            "required": ["url"],
            "additionalProperties": False,
        },
        tool_scrape,
    ),
    "search": (
        "Search the public web through self-hosted Firecrawl; returns titles, URLs, and snippets only.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 10000},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        tool_search,
    ),
}


def main() -> None:
    run_server(
        config=_parse_args(sys.argv[1:]),
        tools=TOOLS,
        server_name=SERVER_NAME,
        server_version=SERVER_VERSION,
        bridge_error=BridgeError,
        # Every request is built from scratch — a fresh urllib Request and the
        # credential read from the environment — so this bridge holds no mutable
        # state for concurrent calls to race. Matches the host's batch width cap.
        max_workers=4,
    )


if __name__ == "__main__":
    main()
