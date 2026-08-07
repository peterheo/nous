"""Operator-only CLI for the Phase 9 trust ledger and standing grants.

`report` shows the eligibility ledger and `correct` records a correction; the
`list` / `grant` / `revoke` / `reinstate` subcommands are the §6.3 management
surface. A grant is named by the pair's ledger digest, never by a hand-written
shape, so this CLI cannot widen authority even by mistake.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx

from harness.config import load
from harness.store.grants import CORRECTION_KINDS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect standing-grant eligibility and record corrections."
    )
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report", help="eligibility ledger by (tool, argument shape)")
    report.add_argument(
        "--eligible-only", action="store_true", help="hide pairs still accumulating evidence"
    )
    correct = commands.add_parser("correct", help="record a correction against an action")
    correct.add_argument("action_id")
    correct.add_argument("--kind", choices=CORRECTION_KINDS, required=True)
    commands.add_parser("list", help="standing grants and today's budget use")
    grant = commands.add_parser("grant", help="grant standing authority over an eligible pair")
    grant.add_argument("tool_id")
    grant.add_argument("--shape", required=True, help="the pair's shape_sha256 from `report`")
    grant.add_argument("--daily-budget", type=int, default=None)
    revoke = commands.add_parser("revoke", help="revoke a grant; terminal")
    revoke.add_argument("grant_id")
    reinstate = commands.add_parser(
        "reinstate", help="reinstate a suspended grant against fresh eligibility"
    )
    reinstate.add_argument("grant_id")
    return parser


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "report":
        response = client.get(
            "/grants/eligibility",
            params={"eligible_only": "true"} if args.eligible_only else None,
        )
    elif args.command == "correct":
        response = client.post(
            "/grants/corrections", json={"action_id": args.action_id, "kind": args.kind}
        )
    elif args.command == "list":
        response = client.get("/grants")
    elif args.command == "grant":
        response = client.post(
            "/grants",
            json={
                "tool_id": args.tool_id,
                "shape_sha256": args.shape,
                "daily_budget": args.daily_budget,
            },
        )
    else:
        response = client.post(f"/grants/{args.grant_id}/{args.command}")
    if response.status_code == 409:
        # Refusal is the expected outcome of most grant requests (§6.3), so it
        # is reported as a result rather than raised as a failure — an operator
        # who cannot see *which* rule refused them cannot act on it.
        return {"refused": response.json().get("detail", "unknown")}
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
