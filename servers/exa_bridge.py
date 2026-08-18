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
SERVER_VERSION = "1.3.0"
OUTPUT_LIMIT_BYTES = 200_000
# Exa's failure tags are screaming snake case (`CRAWL_LIVECRAWL_TIMEOUT`).
_TAG_CHARACTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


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


def _status_row(response: dict[str, Any]) -> dict[str, Any]:
    """Exa's per-item report for the one id we asked about, or an empty dict.

    `/contents` answers a fetch it could not perform with HTTP 200, an empty
    ``results``, and the reason here. Reading only ``results`` reports that as
    a malformed response, which is both wrong and useless to the caller.
    """
    rows = response.get("statuses")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return {}


def _failure_reason(response: dict[str, Any]) -> str:
    """Name the upstream failure without letting a provider string travel.

    A tag is an error body like any other — the place a credential is most
    likely to be echoed back — so only Exa's fixed token shape passes, and
    anything else degrades to a reason that still says which stage failed.
    """
    error = _status_row(response).get("error")
    tag = error.get("tag") if isinstance(error, dict) else None
    if isinstance(tag, str) and 0 < len(tag) <= 64 and set(tag) <= _TAG_CHARACTERS:
        return f"upstream_crawl_failed:{tag}"
    return "upstream_crawl_failed:unknown"


def tool_get_contents(
    config: argparse.Namespace, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    url = _public_url(arguments)
    # Omitted entirely, /contents serves Exa's stored crawl with nothing in the
    # response saying how old it is: a "weather tomorrow" task got a
    # three-month-old AccuWeather page, read the weekday off it, and reported it
    # as today's forecast (task_e3d5d58e, 2026-07-27). Demanding a live crawl
    # (`maxAgeHours: 0`) then made every page Exa cannot re-crawl unreadable
    # even when it held good text — 404 CRAWL_NOT_FOUND and 504
    # CRAWL_LIVECRAWL_TIMEOUT, three times in six minutes (task_64b8ac4a,
    # 2026-07-31). `livecrawl: "preferred"` was the answer to that and was the
    # wrong knob: it is Exa's deprecated spelling — the API 400s if it is sent
    # beside `maxAgeHours`, saying so — and the provider honours it as "cache is
    # fine", so 13 of the last 15 fetches came back cached and one served a
    # two-day-old page (action_6fec5, 2026-08-17). A nonzero bound is the only
    # setting that does both: over an hour old and Exa crawls, and a crawl it
    # cannot perform falls back to the cache instead of failing the fetch.
    # There is no crawl timestamp anywhere in the response, so `source` below
    # stays the whole staleness signal.
    response = _post(config, "/contents", {"ids": [url], "text": True, "maxAgeHours": 1})
    rows = response.get("results")
    if not isinstance(rows, list):
        raise BridgeError("upstream_invalid_shape")
    if not rows or not isinstance(rows[0], dict):
        # An empty result with a side channel explaining it is a well-formed
        # answer that failed, not a shape we failed to understand.
        raise BridgeError(
            _failure_reason(response) if _status_row(response) else "upstream_invalid_shape"
        )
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
            # "crawled" or "cached" — which one answered, so preferring a live
            # crawl instead of demanding one still leaves staleness observable.
            "source": clean_string(_status_row(response).get("source"), maximum=64),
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
        "Fetch capped text for one public result URL through the Exa contents API. "
        "The result's `source` says whether the page was crawled live or served from "
        "Exa's cache, and `published_date` when the page states one — check both before "
        "answering a question about a specific date.",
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
        # Every request is built from scratch — a fresh urllib Request and the
        # credential read from the environment — so this bridge holds no mutable
        # state for concurrent calls to race. Matches the host's batch width cap.
        max_workers=4,
    )


if __name__ == "__main__":
    main()
