"""CLI for creating and controlling bounded agent tasks."""

from __future__ import annotations

import argparse
import json
import os
import sys
from importlib import metadata

import httpx

from harness.cli.agent_ui import AgentUI, run_shell
from harness.cli.console import Console
from harness.cli.history import PromptHistory, default_history_file
from harness.config import load


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="nous",
        description="Talk to and manage your local Nous agent.",
        epilog="Run without a command to open the interactive agent.",
    )
    parser.add_argument(
        "--config",
        # NOUS_CONFIG lets the installed `nous` command run from any directory.
        default=os.environ.get("NOUS_CONFIG", "config.toml"),
    )
    parser.add_argument("--no-color", action="store_true", help="disable ANSI color")
    commands = parser.add_subparsers(dest="command")
    run = commands.add_parser("run", help="create a task and follow it interactively")
    run.add_argument("goal", nargs="?")
    run.add_argument("--session-id")
    run.add_argument("--poll", type=float, default=0.5)
    run.add_argument(
        "--no-color", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS
    )
    watch = commands.add_parser("watch", help="attach to a durable task")
    watch.add_argument("task_id")
    watch.add_argument("--poll", type=float, default=0.5)
    watch.add_argument(
        "--no-color", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS
    )
    shell = commands.add_parser("shell", help="open a Codex-style interactive task shell")
    shell.add_argument("--session-id")
    shell.add_argument("--poll", type=float, default=0.5)
    shell.add_argument(
        "--no-color", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS
    )
    create = commands.add_parser("create")
    create.add_argument("goal")
    create.add_argument("--session-id")
    status = commands.add_parser("status")
    status.add_argument("task_id")
    listing = commands.add_parser("list")
    listing.add_argument("--status")
    confirm = commands.add_parser("confirm")
    confirm.add_argument("task_id")
    confirm.add_argument("action_id")
    reply = commands.add_parser("reply")
    reply.add_argument("task_id")
    reply.add_argument("answer")
    cancel = commands.add_parser("cancel")
    cancel.add_argument("task_id")
    args = parser.parse_args()
    if args.command is None:
        args.command = "shell"
        args.poll = 0.5
        args.session_id = None
    if getattr(args, "poll", 0.5) <= 0:
        parser.error("--poll must be positive")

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
        if args.command in {"run", "watch", "shell"}:
            console = Console(
                color=False if args.no_color else None,
                history=PromptHistory(default_history_file()),
            )
            try:
                version = metadata.version("local-assistant-harness")
            except metadata.PackageNotFoundError:
                version = "dev"
            ui = AgentUI(
                client,
                console=console,
                workspace=settings.workspace.root,
                poll_interval=args.poll,
                meta={
                    "version": version,
                    "model": settings.llm.model,
                    "endpoint": f"{settings.server.host}:{settings.server.port}",
                },
            )
            try:
                if args.command == "watch":
                    ui.watch(args.task_id)
                elif args.command == "shell":
                    run_shell(ui, session_id=args.session_id)
                else:
                    goal = args.goal
                    if goal is None:
                        try:
                            goal = console.prompt(
                                f"What would you like me to do?\n"
                                f"{console.palette.paint('accent', '❯')} "
                            ).strip()
                        except (EOFError, KeyboardInterrupt):
                            console.line()
                            return
                    if not goal:
                        parser.error("goal must not be empty")
                    task_id = ui.create(goal, session_id=args.session_id)
                    ui.watch(task_id)
            except RuntimeError as error:
                console.error(f"Error: {error}")
                sys.exit(1)
            return
        if args.command == "create":
            response = client.post("/task", json={"goal": args.goal, "session_id": args.session_id})
        elif args.command == "status":
            response = client.get(f"/task/{args.task_id}")
        elif args.command == "list":
            response = client.get("/tasks", params={"status": args.status} if args.status else None)
        elif args.command == "confirm":
            response = client.post(
                f"/task/{args.task_id}/confirm", json={"action_id": args.action_id}
            )
        elif args.command == "reply":
            response = client.post(f"/task/{args.task_id}/reply", json={"answer": args.answer})
        else:
            response = client.post(f"/task/{args.task_id}/cancel")
        response.raise_for_status()
        print(json.dumps(response.json(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
