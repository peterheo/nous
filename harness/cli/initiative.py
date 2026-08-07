"""Operator CLI for Phase 11 class ratification, mute, and inbox."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load
from harness.initiative.classes import CONTRACTS, PRIORITIES


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage assistant-originated operator messages.")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    ratify = commands.add_parser("ratify")
    ratify.add_argument("class_id", choices=tuple(CONTRACTS))
    ratify.add_argument("--priority", choices=tuple(PRIORITIES), required=True)
    ratify.add_argument("--daily-budget", type=int)
    for name in ("mute", "unmute", "retire"):
        command = commands.add_parser(name)
        command.add_argument("class_id")
    commands.add_parser("mute-all")
    commands.add_parser("unmute-all")
    inbox = commands.add_parser("inbox")
    inbox.add_argument("--unread-only", action="store_true")
    read = commands.add_parser("read")
    read.add_argument("message_id")
    return parser


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "status":
        response = client.get("/initiative")
    elif args.command == "ratify":
        response = client.post(
            "/initiative/classes",
            json={
                "class_id": args.class_id,
                "daily_budget": args.daily_budget,
                "priority": args.priority,
            },
        )
    elif args.command in {"mute", "unmute", "retire"}:
        response = client.post(f"/initiative/classes/{args.class_id}/{args.command}")
    elif args.command == "mute-all":
        response = client.post("/initiative/mute")
    elif args.command == "unmute-all":
        response = client.post("/initiative/unmute")
    elif args.command == "inbox":
        response = client.get(
            "/initiative/inbox",
            params={"unread_only": "true"} if args.unread_only else None,
        )
    else:
        response = client.post(f"/initiative/inbox/{args.message_id}/read")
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
