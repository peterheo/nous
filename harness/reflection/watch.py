"""Crossing detection for governance watches (§6.1).

Detection is not activation. Everything here stamps a row and appends an event;
nothing in the running system changes because a watch crossed, because a
crossing is a fact awaiting the §7.1 protocol by hand.

The comparison itself lives with the caller, not here. A watch's `threshold` is
the operator's own prose — "three consecutive amber posture reports", "90 days
since the last RISKS review" — and each kind's metric comes from a different
generator that already knows how to read it. Inventing a threshold grammar the
machine parses would put the machine in the position of deciding what a ratified
line means, which is exactly the authority this phase does not take. So the
caller measures and says whether it crossed; this module records that it was
asked, and makes the crossing durable exactly once.
"""

from __future__ import annotations

from harness.store import reflection
from harness.store.db import Database


def evaluate_watch(
    database: Database,
    watch_id: str,
    *,
    crossed: bool,
    trace_id: str,
) -> bool:
    """Record one evaluation of a watch; return whether a crossing was newly stamped.

    A watch already crossed is left alone: `crossed_at` is write-once, and the
    evaluation timestamp still moves so the cadence report shows the check ran.
    """
    watch = reflection.get_watch(database, watch_id)
    if watch.crossed_at is not None or not crossed:
        reflection.record_evaluation(database, watch_id, trace_id=trace_id)
        return False
    reflection.record_crossing(database, watch_id, trace_id=trace_id)
    return True


def unacked_crossings(database: Database) -> list[reflection.GovernanceWatch]:
    """Crossed watches the operator has not yet acknowledged — the digest's core."""
    return [
        watch
        for watch in reflection.list_watches(database)
        if watch.crossed_at is not None and watch.acked_at is None
    ]
