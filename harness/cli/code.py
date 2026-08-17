"""Operator CLI for code project roots — Phase 13 §6.1.

`register` is the ratification act and deliberately lands the row disabled, so
a mistyped path is inert rather than live. `enable` is the second, separate
act. Nothing here is reachable by the model or by a companion token; these are
thin wrappers over the operator-only `/code/projects` routes.

`diff` and `revert` read a task's snapshot. `revert` is the only destructive
subcommand in the phase and the only one that discards work: it requires
`--yes`, and without it prints the diff and stops. The harness never reverts by
itself (§9), so this is the single path by which a task's work disappears, and
it is deliberately one the operator has to mean.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load
from harness.store.code_projects import DEFAULT_PROTECTED_GLOBS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Register and police the project roots Nous may edit.",
        epilog=(
            "Registration authorizes mutation inside a directory. These paths are "
            "never writable inside one: " + ", ".join(DEFAULT_PROTECTED_GLOBS)
        ),
    )
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("list", help="every registered project, oldest first")

    register = commands.add_parser("register", help="ratify a project root; it lands disabled")
    register.add_argument("root_path", help="absolute path to a git work tree")
    register.add_argument("--name", required=True)
    register.add_argument("--purpose", required=True, help="why this root was ratified")
    register.add_argument(
        "--protect",
        action="append",
        default=[],
        metavar="GLOB",
        help="widen the protected set; the default floor always applies",
    )

    enable = commands.add_parser("enable", help="allow tasks to bind to this project")
    enable.add_argument("project_id")

    disable = commands.add_parser("disable", help="stop new calls resolving against it")
    disable.add_argument("project_id")

    diff = commands.add_parser("diff", help="what a task changed, against its base commit")
    diff.add_argument("task_id")

    revert = commands.add_parser("revert", help="discard a task's work back to its base commit")
    revert.add_argument("task_id")
    revert.add_argument(
        "--yes",
        action="store_true",
        help="actually discard; without it the diff is shown and nothing changes",
    )
    return parser


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "register":
        response = client.post(
            "/code/projects",
            json={
                "name": args.name,
                "root_path": args.root_path,
                "purpose": args.purpose,
                "protected_globs": args.protect,
            },
        )
        if response.status_code == 422:
            # A refused root is the ordinary case while an operator is finding
            # the right path, so it is reported rather than raised — and it
            # names which rule refused it.
            return {"refused": response.json().get("detail", "unknown")}
    elif args.command in {"enable", "disable"}:
        response = client.post(
            f"/code/projects/{args.project_id}/enable",
            json={"enabled": args.command == "enable"},
        )
    elif args.command == "diff":
        response = client.get(f"/code/tasks/{args.task_id}/diff")
    elif args.command == "revert":
        preview = client.get(f"/code/tasks/{args.task_id}/diff")
        preview.raise_for_status()
        if not args.yes:
            # Refusing to guess is the whole point: this is the one command
            # that destroys work, so it shows what would go and stops.
            return {
                "would_discard": preview.json()["changed_files"],
                "stat": preview.json()["stat"],
                "confirm_with": f"nous code revert {args.task_id} --yes",
            }
        response = client.post(f"/code/tasks/{args.task_id}/revert")
    else:
        response = client.get("/code/projects")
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
