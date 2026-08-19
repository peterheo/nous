"""The shared entry point for the operator CLIs that talk to the local API.

Eight of these CLIs are the same program with a different argument parser and
a different `execute`: parse known args, load the config (which fails fast on a
broken one), open one `httpx.Client` pointed at the configured server with the
bearer token if there is one, run the command, and print whatever JSON comes
back. That `main` was copied verbatim into all eight until 2026-08-19.

`jobs` deliberately does not use this: it opens the database directly rather
than going through the API, so it has no client to build.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

import httpx

from harness.config import load

__all__ = ["run_http_cli"]

# `execute` takes the raw argv rather than the parsed namespace because each
# CLI re-parses under its own subcommand dispatch, and takes the client as a
# keyword so tests can drive it against a TestClient without a live server.
Execute = Callable[..., Any]


def run_http_cli(parser: argparse.ArgumentParser, execute: Execute) -> None:
    args, _remaining = parser.parse_known_args()
    settings = load(args.config)
    headers = (
        {"Authorization": f"Bearer {settings.server.bearer_token}"}
        if settings.server.bearer_token
        else {}
    )
    with httpx.Client(
        base_url=f"http://{settings.server.host}:{settings.server.port}",
        headers=headers,
        timeout=settings.llm.timeout_s,
    ) as client:
        result = execute(sys.argv[1:], client=client)
    if result is not None:
        print(json.dumps(result, indent=2, sort_keys=True))
