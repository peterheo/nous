"""Operator-only CLI for memory lifecycle: expiry, digests, and partitions."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect and reverse memory lifecycle state.")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report")
    stale_list = commands.add_parser("stale-list")
    stale_list.add_argument("--query", "-q")
    stale_list.add_argument("--status", choices=("stale", "archived", "all"), default="stale")
    set_status = commands.add_parser("set-status")
    set_status.add_argument("memory_id")
    set_status.add_argument("status", choices=("active", "stale", "archived"))
    set_partition = commands.add_parser("set-partition")
    set_partition.add_argument("memory_id")
    set_partition.add_argument("partition", choices=("personal", "work"))
    session_partition = commands.add_parser("session-partition")
    session_partition.add_argument("session_id")
    session_partition.add_argument("partition", choices=("personal", "work"))
    digest_list = commands.add_parser("digest-list")
    digest_list.add_argument("--status", choices=("open", "reviewed"))
    digest_resolve = commands.add_parser("digest-resolve")
    digest_resolve.add_argument("digest_id")
    digest_resolve.add_argument("memory_id_a")
    digest_resolve.add_argument("memory_id_b")
    digest_resolve.add_argument(
        "--resolution",
        choices=("superseded_a", "superseded_b", "kept_both"),
        required=True,
    )
    return parser


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "report":
        response = client.get("/lifecycle/report")
    elif args.command == "stale-list":
        params: dict[str, str] = {"lifecycle": args.status}
        if args.query:
            params["q"] = args.query
        response = client.get("/memory", params=params)
    elif args.command == "set-partition":
        response = client.post(
            f"/memory/{args.memory_id}/partition", json={"partition": args.partition}
        )
    elif args.command == "session-partition":
        response = client.post(
            f"/session/{args.session_id}/partition", json={"partition": args.partition}
        )
    elif args.command == "digest-list":
        response = client.get(
            "/lifecycle/digests", params={"status": args.status} if args.status else None
        )
    elif args.command == "digest-resolve":
        response = client.post(
            f"/lifecycle/digest/{args.digest_id}/resolve",
            json={
                "memory_id_a": args.memory_id_a,
                "memory_id_b": args.memory_id_b,
                "resolution": args.resolution,
            },
        )
    else:
        response = client.post(f"/memory/{args.memory_id}/lifecycle", json={"status": args.status})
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
