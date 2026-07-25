"""Operator-only CLI for the Phase 9 trust ledger.

`report` shows the eligibility ledger; `correct` records a correction against
a completed action. There is deliberately no grant subcommand: grant creation
is M36 and its entry gate is closed (DECISIONS.md 2026-07-25).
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
    return parser


def execute(argv: list[str], *, client: Any) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "report":
        response = client.get(
            "/grants/eligibility",
            params={"eligible_only": "true"} if args.eligible_only else None,
        )
    else:
        response = client.post(
            "/grants/corrections", json={"action_id": args.action_id, "kind": args.kind}
        )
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
