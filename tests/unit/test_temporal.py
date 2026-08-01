"""The authoritative clock the model is given (unit invariant 11).

`grounding_block` is the sole definition of "now", "today", and "tomorrow" for
every planning and decision prompt. Whatever it renders is what relative dates
are computed from, so a field in it that means a *different calendar day* than
the operator's is not a convenience — it is a trap the model steps into.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest

from harness.temporal import clock_snapshot, current_instant_block, grounding_block

# 21:31 in New York on Tuesday 2026-07-28 is already Wednesday 2026-07-29 in
# UTC. The four hours before local midnight are the equivalence class where a
# UTC instant and the operator's wall clock disagree about the date; every
# offset zone has one, and this is its representative.
_EVENING_BEFORE_UTC_ROLLOVER = datetime(2026, 7, 29, 1, 31, 50, tzinfo=UTC)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@pytest.fixture(autouse=True)
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")


def clock_context(now):
    """Everything the clock puts in front of the model, in prompt order.

    `grounding_block` rides the cached system prefix and `current_instant_block`
    rides a per-turn message, so neither alone is what the model reads. The
    invariants below are about the pair and are asserted against the pair.
    """
    return f"{grounding_block(now=now)}\n\n{current_instant_block(now=now)}"


def test_the_clock_block_never_shows_a_date_other_than_the_operator_s_today():
    """Every date the block renders must be the operator's current date.

    task_9271cd17 asked for a calendar event "tomorrow at 8pm" at 21:31 local.
    The block offered `utc_iso8601`, already reading 2026-07-29; the model fed
    that to `add_duration` and got 2026-07-30, Thursday — two days out, not
    one. It then searched the wrong day's weather, matched a "busy on Thursday
    evenings" memory that did not apply, and abandoned the task (2026-07-29).

    The block may render the offset, which is what makes the local instant
    unambiguous. It must not render a second instant on a different day.
    """
    block = clock_context(_EVENING_BEFORE_UTC_ROLLOVER)

    assert set(_DATE.findall(block)) == {"2026-07-28"}, (
        "the authoritative clock must speak in exactly one calendar day — the operator's"
    )
    assert "Tuesday" in block

    # The same task searched for "weather ... tomorrow evening 8pm", handing the
    # word to a provider that resolves it against its own clock. If this block
    # is the sole definition of "tomorrow", it has to say that the definition
    # travels no further than this prompt.
    assert "search query" in block, (
        "the clock must forbid delegating a relative date to a tool argument or search provider"
    )


def test_the_clock_block_carries_the_offset_that_makes_its_instant_unambiguous():
    """Removing the UTC field must not leave a naive timestamp behind.

    A local instant without its offset is worse than the trap it replaced: the
    model cannot convert it, and tools that require an aware timestamp reject
    it. Splitting the block in two for prompt-cache reasons must not lose the
    offset or separate it from the day it belongs to.
    """
    day = json.loads(grounding_block(now=_EVENING_BEFORE_UTC_ROLLOVER).splitlines()[1])
    instant = json.loads(current_instant_block(now=_EVENING_BEFORE_UTC_ROLLOVER).splitlines()[1])

    assert instant["iso8601"] == "2026-07-28T21:31:50-04:00"
    assert day["utc_offset"] == "-0400"
    assert day["timezone"] == "America/New_York"
    assert day["date"] == "2026-07-28"
    assert instant["iso8601"].startswith(day["date"]), (
        "the instant and the calendar day it is read against must never disagree"
    )


def test_an_explicit_utc_clock_observation_still_reports_utc():
    """`get_current_time(zone="UTC")` is a requested observation, not ambient
    context, and must keep answering in UTC. The fix narrows what the prompt
    volunteers, not what the operator can ask for."""
    snapshot = clock_snapshot(now=_EVENING_BEFORE_UTC_ROLLOVER, zone="UTC")

    assert snapshot["date"] == "2026-07-29"
    assert snapshot["timezone"] == "UTC"
