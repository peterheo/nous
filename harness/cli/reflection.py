"""Operator-only CLI for governance watches and the draft inventory (§6.1, §6.3).

Store-only by design, like `harness.cli.jobs`: Phase 12 has no HTTP surface, so
no tool-execution context can reach a watch row. Registering a watch is a
transcription of text already ratified elsewhere, so `add` echoes back the
`source_line` it stored — reference and threshold, verbatim — for the operator
to compare against the ratified line before trusting the row.

`seed` is `add` in bulk over the inventory in `SEED_WATCHES` and skips a
reference already registered, so it is safe to re-run. `evaluate` is where a
threshold no cadence can measure — every §7 ledger trigger — gets its answer:
the operator runs the golden set, reads the metric, and says whether it
crossed. `posture` runs the same generator as `harness.eval.reflection_gates`
and prints its markdown; nothing here acts on a crossing.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any

from harness.config import Settings, load
from harness.eval import reflection_gates
from harness.ids import new_id
from harness.reflection import watch as watch_module
from harness.store import db, reflection

# The ratified lines `seed` transcribes, verbatim: the Phase 4 §7.2
# sophistication ledger's six triggers, the RISKS.md rows still at status
# Monitoring, and one meta-watch on the posture cadence itself. Keyed by
# `reference`, which is what makes re-seeding idempotent.
SEED_WATCHES: tuple[tuple[str, str, str], ...] = (
    ("ledger_trigger", "PHASE4 §7 item A", "recall@8 < 90% or irrelevant rate > 5%"),
    ("ledger_trigger", "PHASE4 §7 item B", "decision validity < 95% sustained ≥50 tasks"),
    ("ledger_trigger", "PHASE4 §7 item C", "≥3 debugging incidents where logs insufficient"),
    (
        "ledger_trigger",
        "PHASE4 §7 item D",
        "irrelevant rate > 5% after 2 prompt-iteration cycles",
    ),
    ("ledger_trigger", "PHASE4 §7 item E", "simple-mode p95 > 2× Phase 3 baseline"),
    ("ledger_trigger", "PHASE4 §7 item F", "gate-5 targets failed on local hardware"),
    ("risk_review", "RISKS initiative injection sink", "review at phase gate"),
    ("risk_review", "RISKS standing-grant blast radius", "reopen at first grant created"),
    (
        "risk_review",
        "RISKS events table growth",
        "reopen when restore drill duration grows",
    ),
    (
        "risk_review",
        "RISKS GPU headroom",
        "reopen before raising ctx-size or running second GPU workload",
    ),
    ("posture", "posture computation cadence", "7-day cadence"),
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect governance watches, crossings, and model drafts."
    )
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--database", default="harness.db")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="registered watches and their crossing state")
    listing.add_argument("--kind", choices=reflection.WATCH_KINDS)
    add = commands.add_parser("add", help="transcribe one ratified threshold into a watch")
    add.add_argument("--kind", choices=reflection.WATCH_KINDS, required=True)
    add.add_argument("--reference", required=True, help="where the threshold is ratified")
    add.add_argument("--threshold", required=True, help="the ratified threshold, verbatim")
    commands.add_parser("seed", help="transcribe the ratified watch inventory; idempotent")
    evaluate = commands.add_parser(
        "evaluate", help="record one measured evaluation of a watch by hand"
    )
    evaluate.add_argument("watch_id")
    crossing = evaluate.add_mutually_exclusive_group(required=True)
    crossing.add_argument("--crossed", dest="crossed", action="store_true")
    crossing.add_argument("--not-crossed", dest="crossed", action="store_false")
    ack = commands.add_parser("ack", help="acknowledge a crossing; changes nothing else")
    ack.add_argument("watch_id")
    drafts = commands.add_parser("drafts", help="the model-draft inventory, newest first")
    drafts.add_argument("--status", choices=reflection.DRAFT_STATUSES)
    withdraw = commands.add_parser("withdraw", help="retire a composed draft from the inventory")
    withdraw.add_argument("draft_id")
    commands.add_parser("posture", help="print the Phase 12 posture report")
    return parser


def _seed(database: db.Database) -> dict[str, Any]:
    """Register every `SEED_WATCHES` line not already present, keyed by `reference`."""
    existing = {item.reference for item in reflection.list_watches(database)}
    created = [
        asdict(
            reflection.create_watch(
                database,
                kind=kind,
                reference=reference,
                threshold=threshold,
                trace_id=new_id("trace"),
            )
        )
        for kind, reference, threshold in SEED_WATCHES
        if reference not in existing
    ]
    return {
        "created": created,
        "skipped": sorted(
            reference for _kind, reference, _threshold in SEED_WATCHES if reference in existing
        ),
    }


def execute(argv: list[str], *, database: db.Database, settings: Settings) -> Any:
    args = _parser().parse_args(argv)
    if args.command == "posture":
        return reflection_gates.render_markdown(
            reflection_gates.build_report(
                database,
                [],
                settings=settings.reflection,
                workspace_root=settings.workspace.root.expanduser(),
            )
        )
    if args.command == "list":
        return {
            "watches": [
                asdict(watch) for watch in reflection.list_watches(database, kind=args.kind)
            ]
        }
    if args.command == "drafts":
        return {
            "drafts": [
                asdict(draft) for draft in reflection.list_drafts(database, status=args.status)
            ]
        }
    if args.command == "seed":
        return _seed(database)
    try:
        if args.command == "evaluate":
            crossed = watch_module.evaluate_watch(
                database,
                args.watch_id,
                crossed=args.crossed,
                trace_id=new_id("trace"),
            )
            return {
                "watch": asdict(reflection.get_watch(database, args.watch_id)),
                "newly_crossed": crossed,
            }
        if args.command == "add":
            watch = reflection.create_watch(
                database,
                kind=args.kind,
                reference=args.reference,
                threshold=args.threshold,
                trace_id=new_id("trace"),
            )
            return {
                "watch": asdict(watch),
                # Read this back against the ratified text: nothing downstream
                # can tell a mistranscribed threshold from a correct one.
                "source_line": f"{watch.reference} — {watch.threshold}",
            }
        if args.command == "ack":
            watch = reflection.ack_crossing(database, args.watch_id, trace_id=new_id("trace"))
            return {"watch": asdict(watch)}
        return {
            "draft": asdict(
                reflection.withdraw_draft(database, args.draft_id, trace_id=new_id("trace"))
            )
        }
    except LookupError as error:
        raise SystemExit(f"unknown id {error}") from error
    except ValueError as error:
        raise SystemExit(str(error)) from error


def main() -> None:
    parser = _parser()
    args, _remaining = parser.parse_known_args()
    settings = load(args.config)  # fail fast on a broken config, like the other CLIs
    result = execute(sys.argv[1:], database=db.Database(args.database), settings=settings)
    if isinstance(result, str):
        print(result, end="")
    elif result is not None:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
