"""Scheduled posture computation over the governance watches (§6.1, §7.2).

Pure infrastructure: no model call, no agent loop, and — deliberately — no
automatic crossing. What a watch's threshold *means* is the operator's
judgement, so this module stamps that each watch was checked, records the
posture report the cadence exists to produce, and leaves `crossed_at` to
`harness.reflection.watch` driven by a human. The three kinds divide by what
the database can answer alone: a `posture` watch is a meta-watch on this
cadence and is satisfied by the run itself; a `risk_review` watch has a
cadence the row's own timestamp settles; a `ledger_trigger` names a metric
that only the eval pipeline produces, so it is left untouched here and fed in
through `reflection evaluate` rather than guessed at from a partial signal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from harness.config import ReflectionSettings
from harness.eval import reflection_gates
from harness.store import events, reflection
from harness.store.db import Database, transaction

__all__ = ["PostureResult", "WatchEvaluation", "compute_posture"]

# Why a ledger trigger is never stamped by the cadence: its threshold is a
# metric of a full eval run, not of durable state.
_LEDGER_REASON = "threshold needs an eval run; feed the result via `reflection evaluate`"


@dataclass(frozen=True, slots=True)
class WatchEvaluation:
    watch_id: str
    kind: str
    reference: str
    evaluated: bool
    reason: str


@dataclass(frozen=True, slots=True)
class PostureResult:
    watch_evaluations: list[WatchEvaluation]
    # Always empty in v1: nothing here decides that a threshold was met. The
    # field is the caller's contract with `watch.evaluate_watch`, which is the
    # one path that stamps a crossing.
    crossings: list[str]
    report: dict[str, Any]


def _cadence_elapsed(last_evaluated_at: str | None, *, cadence_days: int) -> bool:
    if last_evaluated_at is None:
        return True
    last = datetime.fromisoformat(last_evaluated_at.replace("Z", "+00:00"))
    return (datetime.now(UTC) - last).total_seconds() >= cadence_days * 86_400


def compute_posture(
    database: Database,
    *,
    settings: ReflectionSettings,
    trace_id: str,
) -> PostureResult:
    """Evaluate every watch this cadence can evaluate and build the posture report."""
    evaluations: list[WatchEvaluation] = []
    for item in reflection.list_watches(database):
        if item.kind == "ledger_trigger":
            evaluations.append(
                WatchEvaluation(
                    watch_id=item.watch_id,
                    kind=item.kind,
                    reference=item.reference,
                    evaluated=False,
                    reason=_LEDGER_REASON,
                )
            )
            continue
        if item.kind == "posture":
            reason = "posture cadence ran"
        else:
            reason = (
                "due for review"
                if _cadence_elapsed(
                    item.last_evaluated_at, cadence_days=settings.posture_cadence_days
                )
                else "within review cadence"
            )
        reflection.record_evaluation(database, item.watch_id, trace_id=trace_id)
        evaluations.append(
            WatchEvaluation(
                watch_id=item.watch_id,
                kind=item.kind,
                reference=item.reference,
                evaluated=True,
                reason=reason,
            )
        )

    # No adversarial scenarios in production: those are the M48 harness's, and
    # feeding them here would report an exercise that never ran.
    report = reflection_gates.build_report(database, [], settings=settings)
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            event_type="posture_computed",
            payload={
                "watch_count": report["watch_count"],
                "evaluated": sum(item.evaluated for item in evaluations),
                "unacked_crossings": report["unacked_crossings"],
                "open_drafts": report["open_drafts"],
            },
        )
    return PostureResult(watch_evaluations=evaluations, crossings=[], report=report)
