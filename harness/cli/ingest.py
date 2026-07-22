"""Operator-only CLI for ingestion sources and the memory review queue."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage operator-ratified ingestion sources.")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("source-list")
    source_add = commands.add_parser("source-add")
    source_add.add_argument("name")
    source_add.add_argument("--transport", choices=("mcp", "web_fetch"), required=True)
    source_add.add_argument("--ref", required=True)
    source_add.add_argument("--purpose", required=True)
    source_add.add_argument("--tool", action="append", default=[])
    source_add.add_argument("--schedule")
    source_add.add_argument(
        "--sensitivity", choices=("public", "personal", "sensitive"), default="personal"
    )
    source_disable = commands.add_parser("source-disable")
    source_disable.add_argument("source")
    source_tools = commands.add_parser("source-tools")
    source_tools.add_argument("source")
    source_tools.add_argument("--tool", action="append", default=[], required=True)
    source_tools.add_argument("--purpose")
    commands.add_parser("review-list")
    review_resolve = commands.add_parser("review-resolve")
    review_resolve.add_argument("review")
    review_resolve.add_argument(
        "--resolution",
        choices=("promoted", "superseded", "tombstoned", "dismissed"),
        required=True,
    )
    return parser


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "source-list":
        response = client.get("/ingest/source")
    elif args.command == "source-add":
        response = client.post(
            "/ingest/source",
            json={
                "name": args.name,
                "transport": args.transport,
                "transport_ref": args.ref,
                "purpose": args.purpose,
                "tools": args.tool,
                "schedule_id": args.schedule,
                "sensitivity_default": args.sensitivity,
            },
        )
    elif args.command == "source-disable":
        response = client.post(f"/ingest/source/{args.source}/disable")
    elif args.command == "source-tools":
        response = client.put(
            f"/ingest/source/{args.source}/tools",
            json={"tools": args.tool, "purpose": args.purpose},
        )
    elif args.command == "review-resolve":
        response = client.post(
            f"/ingest/review/{args.review}/resolve",
            json={"resolution": args.resolution},
        )
    else:
        response = client.get("/ingest/review")
    response.raise_for_status()
    return response.json() if response.content else None


def main() -> None:
    parser = _parser()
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


if __name__ == "__main__":
    main()
