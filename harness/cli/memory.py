"""CLI for memory and core-digest inspection and management."""

from __future__ import annotations

import argparse
import json

import httpx

from harness.config import load


def _client(config_path: str) -> httpx.Client:
    settings = load(config_path)
    headers = (
        {"Authorization": f"Bearer {settings.server.bearer_token}"}
        if settings.server.bearer_token
        else {}
    )
    return httpx.Client(
        base_url=f"http://{settings.server.host}:{settings.server.port}",
        headers=headers,
        timeout=settings.llm.timeout_s,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect and manage assistant memory.")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    list_command = commands.add_parser("list")
    list_command.add_argument("--query", "-q")
    search = commands.add_parser("search")
    search.add_argument("query")
    create = commands.add_parser("create")
    create.add_argument("subject_key")
    create.add_argument("value")
    create.add_argument("--pin", action="store_true")
    edit = commands.add_parser("edit")
    edit.add_argument("memory_id")
    edit.add_argument("value")
    pin = commands.add_parser("pin")
    pin.add_argument("memory_id")
    pin.add_argument("--off", action="store_true")
    delete = commands.add_parser("delete")
    delete.add_argument("memory_id")
    provenance = commands.add_parser("provenance")
    provenance.add_argument("memory_id")
    commands.add_parser("core")
    commands.add_parser("core-pending")
    core_edit = commands.add_parser("core-edit")
    core_edit.add_argument("content")
    commands.add_parser("core-approve")
    args = parser.parse_args()

    with _client(args.config) as client:
        if args.command in {"list", "search"}:
            query = args.query
            response = client.get("/memory", params={"q": query} if query else None)
        elif args.command == "create":
            response = client.post(
                "/memory",
                json={
                    "subject_key": args.subject_key,
                    "value": args.value,
                    "pinned_by_user": args.pin,
                },
            )
        elif args.command == "edit":
            response = client.patch(f"/memory/{args.memory_id}", json={"value": args.value})
        elif args.command == "pin":
            response = client.patch(
                f"/memory/{args.memory_id}", json={"pinned_by_user": not args.off}
            )
        elif args.command == "delete":
            response = client.delete(f"/memory/{args.memory_id}")
        elif args.command == "provenance":
            response = client.get(f"/memory/{args.memory_id}/provenance")
        elif args.command == "core":
            response = client.get("/core-memory")
        elif args.command == "core-pending":
            response = client.get("/core-memory/pending")
        elif args.command == "core-edit":
            response = client.put("/core-memory", json={"content": args.content})
        else:
            response = client.post("/core-memory/approve")
        response.raise_for_status()
        if response.content:
            print(json.dumps(response.json(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
