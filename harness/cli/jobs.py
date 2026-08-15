"""Operator-only CLI for the background job queue.

A job that exhausts ``max_attempts`` becomes ``status='dead'`` and nothing ever
showed it again — no CLI, no endpoint, no count. This is that surface: list the
queue, read why one died, and put it back.

Store-only by design. Requeue is an operator act by construction: there is no
HTTP endpoint for it, so no tool-execution context can reach the transition.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any

from harness.config import load
from harness.store import db, events, jobs

STATUSES = ("queued", "running", "done", "dead")
_FAILURE_TYPES = ("job_failed", "job_dead")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect and requeue background jobs.")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--database", default="harness.db")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="queue depth, plus recent jobs of one status")
    listing.add_argument("--status", choices=STATUSES)
    listing.add_argument("--limit", type=int, default=50)
    show = commands.add_parser("show", help="one job with the events explaining its failures")
    show.add_argument("job_id")
    requeue = commands.add_parser("requeue", help="return a dead job to the queue")
    requeue.add_argument("job_id")
    discard = commands.add_parser("discard", help="drop a dead job that will never be requeued")
    discard.add_argument("job_id")
    return parser


def execute(argv: list[str], *, database: db.Database) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "list":
        report: dict[str, Any] = {"counts": jobs.status_counts(database)}
        if args.status:
            report["jobs"] = [
                asdict(job) for job in jobs.list_by_status(database, args.status, limit=args.limit)
            ]
        return report
    if args.command == "show":
        job = jobs.get(database, args.job_id)
        if job is None:
            raise SystemExit(f"unknown job {args.job_id}")
        failures = [
            asdict(event)
            for event in events.list_by_types(database, _FAILURE_TYPES)
            if event.payload.get("job_id") == job.job_id
        ]
        return {"job": asdict(job), "events": failures}
    action = jobs.discard if args.command == "discard" else jobs.requeue
    try:
        return {"job": asdict(action(database, args.job_id))}
    except LookupError as error:
        raise SystemExit(f"unknown job {args.job_id}") from error
    except ValueError as error:
        raise SystemExit(str(error)) from error


def main() -> None:
    parser = _parser()
    args, _remaining = parser.parse_known_args()
    load(args.config)  # fail fast on a broken config, exactly like the other CLIs
    result = execute(sys.argv[1:], database=db.Database(args.database))
    if result is not None:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
