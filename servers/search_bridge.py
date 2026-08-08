"""Narrow stdlib-only stdio MCP bridge for the configured search worker.

Wraps the same Cloudflare Worker the built-in `web_search` tool calls, exposing
it as one read-only MCP tool so search sits behind the same policy, drift
detection, and snapshot acking as the other providers. The operator supplies
the base origin by argv and the harness injects the bearer token only as
MCP_CREDENTIAL. This process exposes one tool, follows no redirects, performs
no filesystem writes, and caps every successful result before it reaches the
harness gateway.

Deliberately no richer than the worker it fronts: the upstream returns
``{title, url, snippet}`` per result and no date, so this bridge cannot supply
one either (DECISIONS.md 2026-07-29). `structuredContent` mirrors the text so
the gateway drops a single detector-tripping result rather than the whole
observation, which is the M14 semantics the search bridges gained on
2026-07-19.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any
from urllib.parse import urlencode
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

SERVER_NAME = "nous-search-bridge"
SERVER_VERSION = "1.0.0"
OUTPUT_LIMIT_BYTES = 200_000
MAX_RESULTS = 10
# Cloudflare answers urllib's default `Python-urllib/3.12` with 403 regardless
# of the bearer token — verified against the live worker during the attach
# ceremony, where an explicit agent returned 200 for the same credential. The
# other bridges have not needed one because they front api.exa.ai and a
# loopback Firecrawl, neither behind bot protection.
USER_AGENT = f"{SERVER_NAME}/{SERVER_VERSION}"


def _base_origin(value: str) -> str:
    return base_origin(value, message="--base must be one HTTP(S) origin without credentials")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--base", required=True, type=_base_origin)
    return parser.parse_args(argv)


def _get(config: argparse.Namespace, path: str, query: list[tuple[str, str]]) -> dict[str, Any]:
    credential = os.environ.get("MCP_CREDENTIAL", "")
    if not credential:
        raise BridgeError("credential_required")
    request = Request(
        f"{config.base}{path}?{urlencode(query)}",
        headers={
            "accept": "application/json",
            "authorization": f"Bearer {credential}",
            "user-agent": USER_AGENT,
        },
        method="GET",
    )
    return read_json(request)


def _result_count(arguments: dict[str, Any]) -> int:
    value = arguments.get("num_results", 8)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_RESULTS:
        raise BridgeError("invalid_argument:num_results")
    return value


def tool_search(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    query = required_string(arguments, "query", 400)
    count = _result_count(arguments)
    response = _get(config, "/search", [("q", query)])
    rows = response.get("results")
    if not isinstance(rows, list):
        raise BridgeError("upstream_invalid_shape")
    results: list[dict[str, Any]] = []
    for row in rows[:count]:
        if not isinstance(row, dict):
            continue
        results.append(
            {
                "snippet": clean_string(row.get("snippet"), maximum=4000),
                "title": clean_string(row.get("title"), maximum=2000),
                "url": clean_string(row.get("url"), maximum=4096),
            }
        )
    value = redact({"results": results}, (os.environ.get("MCP_CREDENTIAL", ""),))
    rendered = encoded(value)
    if len(rendered.encode("utf-8")) > OUTPUT_LIMIT_BYTES:
        raise BridgeError("output_limit_exceeded")
    assert isinstance(value, dict)
    return rendered, value


TOOLS: dict[str, tuple[str, dict[str, Any], Any]] = {
    "search": (
        "Search current public information through the configured worker; returns title, URL, "
        "and an undated cached snippet per result. Snippets carry no crawl time, so they cannot "
        "settle a question about a specific date — fetch the page for that.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 400},
                "num_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_RESULTS,
                    "default": 8,
                },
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
