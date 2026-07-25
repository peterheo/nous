"""The trust ledger: per (tool, argument-shape) evidence (PHASE9 §6.2).

Counts are *computed*, never stored as authority: they derive from completed,
confirmation-gated actions joined to corrections at read time. The model never
contributes to them, and self-reported success never counts — only a receipt
does.

Eligibility unlocks nothing. It makes a pair visible in the operator's report
(§6.2); creating a grant is an operator act, and its surface is M36.
"""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from harness.grants import shapes
from harness.store.db import Database

_SECONDS_PER_DAY = 86400.0


@dataclass(frozen=True, slots=True)
class PairEvidence:
    tool_id: str
    shape_sha256: str
    shape: shapes.Shape
    clean: int
    corrections: int
    first_at: str | None
    last_at: str | None
    span_days: float
    reset_at: str | None
    eligible: bool


def _parse(timestamp: str) -> datetime:
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def _rows(database: Database) -> list[dict]:
    """Every confirmation-gated execution that actually completed.

    Ungated calls are no evidence of *earned confirmation*, and a gated call
    without `confirmed_at` never passed the gate this phase would relax.
    """
    with closing(database.connect()) as connection:
        rows = connection.execute(
            "SELECT a.action_id, a.tool_id, a.arguments, a.created_at, "
            "(SELECT MIN(c.created_at) FROM corrections c WHERE c.action_id = a.action_id) "
            "AS corrected_at "
            "FROM actions a "
            "WHERE a.status = 'completed' AND a.requires_confirmation = 1 "
            "AND a.confirmed_at IS NOT NULL "
            "ORDER BY a.created_at, a.action_id"
        ).fetchall()
    return [dict(row) for row in rows]


def evidence(
    database: Database, *, min_clean: int, min_days: int, max_corrections: int
) -> list[PairEvidence]:
    """Return one evidence row per (tool, shape) pair with gated history.

    A correction resets the pair's window (§6.6): clean executions are counted
    only after the most recent correction was *recorded*, which is the stricter
    of the two readings — the operator's confirmations before a discovered
    fault are not retroactively trustworthy. Reinstatement therefore requires
    fresh eligibility over a fresh window, exactly as §6.6 says.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    group_shapes: dict[tuple[str, str], shapes.Shape] = {}
    for row in _rows(database):
        shape = shapes.exact_shape(json.loads(row["arguments"]))
        key = (row["tool_id"], shapes.digest(shape))
        groups.setdefault(key, []).append(row)
        group_shapes.setdefault(key, shape)

    results: list[PairEvidence] = []
    for (tool_id, shape_sha256), rows in sorted(groups.items()):
        corrected = [row["corrected_at"] for row in rows if row["corrected_at"] is not None]
        reset_at = max(corrected) if corrected else None
        window = [
            row
            for row in rows
            if row["corrected_at"] is None and (reset_at is None or row["created_at"] > reset_at)
        ]
        first_at = window[0]["created_at"] if window else None
        last_at = window[-1]["created_at"] if window else None
        span_days = (
            (_parse(last_at) - _parse(first_at)).total_seconds() / _SECONDS_PER_DAY
            if first_at and last_at
            else 0.0
        )
        # Corrections inside the surviving window: zero by construction, since
        # the window opens after the newest correction. Enforced rather than
        # assumed, so a future change to the reset rule cannot silently widen
        # eligibility.
        in_window = sum(1 for row in window if row["corrected_at"] is not None)
        results.append(
            PairEvidence(
                tool_id=tool_id,
                shape_sha256=shape_sha256,
                shape=group_shapes[(tool_id, shape_sha256)],
                clean=len(window),
                corrections=len(corrected),
                first_at=first_at,
                last_at=last_at,
                span_days=span_days,
                reset_at=reset_at,
                eligible=(
                    len(window) >= min_clean
                    and span_days >= min_days
                    and in_window <= max_corrections
                ),
            )
        )
    return results


def eligible(
    database: Database, *, min_clean: int, min_days: int, max_corrections: int
) -> list[PairEvidence]:
    """Return only the pairs that qualify. Qualifying grants nothing (§6.2)."""
    return [
        row
        for row in evidence(
            database,
            min_clean=min_clean,
            min_days=min_days,
            max_corrections=max_corrections,
        )
        if row.eligible
    ]
