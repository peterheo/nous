"""Operator-only CLI for task templates and cron schedules."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load
from harness.initiative.classes import CONTRACTS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage operator-ratified task schedules.")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("template-list")
    template_add = commands.add_parser("template-add")
    template_add.add_argument("name")
    template_add.add_argument("--goal", required=True)
    template_add.add_argument("--purpose", required=True)
    template_add.add_argument("--budget", action="append", default=[])
    # Binding a template to a ratified class is what lets a scheduled task
    # surface a message at all; `pending_message_action` joins on this column.
    template_add.add_argument("--message-class", choices=tuple(CONTRACTS))
    template_remove = commands.add_parser("template-remove")
    template_remove.add_argument("template")
    commands.add_parser("schedule-list")
    schedule_add = commands.add_parser("schedule-add")
    schedule_add.add_argument("template")
    schedule_add.add_argument("--cron", required=True)
    schedule_add.add_argument("--enable", action="store_true")
    for name in ("schedule-remove", "schedule-enable", "schedule-disable"):
        command = commands.add_parser(name)
        command.add_argument("schedule")
    return parser


def _budgets(values: list[str]) -> dict[str, int] | None:
    result: dict[str, int] = {}
    for value in values:
        key, separator, raw = value.partition("=")
        if not separator or not key:
            raise ValueError("--budget requires NAME=INTEGER")
        try:
            result[key] = int(raw)
        except ValueError as error:
            raise ValueError("--budget requires NAME=INTEGER") from error
    return result or None


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "template-list":
        response = client.get("/template")
    elif args.command == "template-add":
        response = client.post(
            "/template",
            json={
                "name": args.name,
                "goal_template": args.goal,
                "purpose": args.purpose,
                "budget_overrides": _budgets(args.budget),
                "message_class_id": args.message_class,
            },
        )
    elif args.command == "template-remove":
        response = client.delete(f"/template/{args.template}")
    elif args.command == "schedule-list":
        response = client.get("/schedule")
    elif args.command == "schedule-add":
        response = client.post(
            "/schedule",
            json={
                "template_id": args.template,
                "cron_expr": args.cron,
                "enabled": args.enable,
                "overlap_policy": "skip",
            },
        )
    elif args.command == "schedule-remove":
        response = client.delete(f"/schedule/{args.schedule}")
    else:
        operation = args.command.removeprefix("schedule-")
        response = client.post(f"/schedule/{args.schedule}/{operation}")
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
