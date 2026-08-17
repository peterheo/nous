"""Operator-only CLI for MCP server lifecycle and policy management."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage operator-ratified MCP servers.")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    add = commands.add_parser("add")
    add.add_argument("name")
    transport = add.add_mutually_exclusive_group(required=True)
    transport.add_argument("--url")
    transport.add_argument("--command", dest="executable")
    add.add_argument("--arg", action="append", default=[])
    add.add_argument("--env", action="append", default=[])
    add.add_argument("--credential-ref")
    add.add_argument("--purpose", required=True)
    for name in ("remove", "enable", "disable", "test"):
        command = commands.add_parser(name)
        command.add_argument("name")
    policy = commands.add_parser("policy")
    policy.add_argument("name")
    policy.add_argument("tool")
    policy.add_argument("--confirmation", choices=("always", "not_required"))
    policy.add_argument("--receipt", choices=("transactional", "verifiable"))
    policy.add_argument("--verify-tool")
    policy.add_argument("--verify-key-param")
    policy.add_argument("--timeout", type=float)
    policy.add_argument("--output-limit", type=int)
    policy.add_argument("--data-category", action="append")
    policy.add_argument(
        "--parallel-safe",
        action="store_true",
        help="assert this tool is safe to run concurrently; requires "
        "--confirmation not_required and an acknowledged snapshot",
    )
    policy.add_argument(
        "--read-only",
        action="store_true",
        help="assert this tool performs no external mutation, exempting its plan "
        "steps from the asserted-criterion gate rule; requires an acknowledged "
        "snapshot and is never taken from the server's own readOnlyHint",
    )
    ack = commands.add_parser("ack")
    ack.add_argument("name")
    ack.add_argument("tool")
    return parser


def _env(values: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for value in values:
        key, separator, item = value.partition("=")
        if not separator or not key:
            raise ValueError("--env requires NAME=VALUE")
        result[key] = item
    return result


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "list":
        response = client.get("/mcp/servers")
    elif args.command == "add":
        payload = {
            "name": args.name,
            "transport": "http" if args.url else "stdio",
            "url": args.url,
            "command": args.executable,
            "args": args.arg,
            "env": _env(args.env),
            "credential_ref": args.credential_ref,
            "purpose": args.purpose,
        }
        response = client.post("/mcp/servers", json=payload)
    elif args.command == "remove":
        response = client.delete(f"/mcp/servers/{args.name}")
    elif args.command in {"enable", "disable", "test"}:
        response = client.post(f"/mcp/servers/{args.name}/{args.command}")
    elif args.command == "policy":
        response = client.put(
            f"/mcp/servers/{args.name}/policy/{args.tool}",
            json={
                "confirmation_policy": args.confirmation,
                "receipt_class": args.receipt,
                "verify_tool": args.verify_tool,
                "verify_key_param": args.verify_key_param,
                "timeout_s": args.timeout,
                "output_limit_bytes": args.output_limit,
                "data_categories": args.data_category,
                "parallel_safe": args.parallel_safe,
                "external_read_only": args.read_only,
            },
        )
    else:
        response = client.post(f"/mcp/servers/{args.name}/ack/{args.tool}")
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
