"""M35 acceptance: ledger computation matches hand-computed fixtures (PHASE9 §6.2).

Every count here is computed by hand in the test, never read back from the
implementation. The ledger is derived from receipts joined to corrections at
read time; nothing self-reports.
"""

from __future__ import annotations

from harness.grants import ledger, shapes
from harness.store import grants

TRACE = "trace_00000001"
CALENDAR = "mcp.gcal.list_events"
SEARCH = "mcp.exa.search"

# Thresholds are passed explicitly so the fixtures stay hand-computable and
# independent of the shipped placeholder defaults.
SMALL = {"min_clean": 3, "min_days": 2, "max_corrections": 0}


def _pair(evidence, tool_id, arguments):
    digest = shapes.digest(shapes.exact_shape(arguments))
    for row in evidence:
        if row.tool_id == tool_id and row.shape_sha256 == digest:
            return row
    return None


def test_clean_count_and_span_are_computed_from_receipts(database, seed_action):
    for day in (10, 12, 14):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
    evidence = ledger.evidence(database, **SMALL)
    row = _pair(evidence, CALENDAR, {"calendar_id": "primary"})

    assert row.clean == 3
    assert row.corrections == 0
    assert row.first_at == "2026-07-10T00:00:00Z"
    assert row.last_at == "2026-07-14T00:00:00Z"
    assert row.span_days == 4.0
    assert row.eligible is True


def test_distinct_argument_shapes_are_distinct_pairs(database, seed_action):
    """The finding that gated M36: near-unique arguments never accumulate."""
    for day in (10, 11, 12, 13, 14):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary", "date": f"2026-07-{day}"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
    evidence = ledger.evidence(database, **SMALL)
    calendar_rows = [row for row in evidence if row.tool_id == CALENDAR]

    assert len(calendar_rows) == 5
    assert all(row.clean == 1 for row in calendar_rows)
    assert all(row.eligible is False for row in calendar_rows)


def test_span_shorter_than_min_days_is_ineligible(database, seed_action):
    for hour in (1, 2, 3, 4):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-10T0{hour}:00:00Z",
        )
    row = _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"})
    assert row.clean == 4
    assert row.span_days < 1
    assert row.eligible is False


def test_count_below_min_clean_is_ineligible(database, seed_action):
    for day in (10, 14):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
    row = _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"})
    assert row.clean == 2
    assert row.span_days == 4.0
    assert row.eligible is False


def test_a_correction_resets_the_evidence_window(database, seed_action, monkeypatch):
    """§6.6: a correction resets the pair's evidence; it re-earns from scratch.

    The window opens when the correction was *recorded*, not when the bad
    execution ran: confirmations given before a fault was discovered are not
    retroactively trustworthy.
    """
    early = [
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
        for day in (10, 11, 12)
    ]
    row = _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"})
    assert row.eligible is True

    monkeypatch.setattr(grants, "utc_now", lambda: "2026-07-12T00:00:00Z")
    grants.record_correction(database, action_id=early[-1], kind="undo", trace_id=TRACE)
    monkeypatch.undo()

    row = _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"})
    assert row.corrections == 1
    assert row.clean == 0
    assert row.eligible is False
    assert row.reset_at == "2026-07-12T00:00:00Z"

    # Executions before the reset never count again; the window re-earns.
    for day in (20, 21, 22):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
    row = _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"})
    assert row.clean == 3
    assert row.first_at == "2026-07-20T00:00:00Z"
    assert row.span_days == 2.0
    assert row.eligible is True


def test_correction_on_one_pair_does_not_touch_another(database, seed_action, monkeypatch):
    """§9: no trust transfer across tools or shapes."""
    monkeypatch.setattr(grants, "utc_now", lambda: "2026-07-12T00:00:00Z")
    corrected = None
    for day in (10, 11, 12):
        corrected = seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
        seed_action(
            tool_id=SEARCH,
            arguments={"query": "weather"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
    grants.record_correction(database, action_id=corrected, kind="flag", trace_id=TRACE)

    evidence = ledger.evidence(database, **SMALL)
    assert _pair(evidence, CALENDAR, {"calendar_id": "primary"}).eligible is False
    assert _pair(evidence, SEARCH, {"query": "weather"}).eligible is True


def test_only_confirmation_gated_completions_count(database, seed_action):
    """Ungated and unfinished actions are not evidence of earned confirmation."""
    for day in (10, 11, 12):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
            requires_confirmation=False,
        )
    for day, status in ((13, "failed"), (14, "cancelled"), (15, "pending")):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
            status=status,
        )
    assert _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"}) is None


def test_a_gated_completion_without_confirmation_is_not_clean(database, seed_action):
    for day in (10, 11, 12):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
            confirmed=False,
        )
    assert _pair(ledger.evidence(database, **SMALL), CALENDAR, {"calendar_id": "primary"}) is None


def test_eligible_returns_exactly_the_qualifying_pairs(database, seed_action):
    for day in (10, 11, 12):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
    seed_action(tool_id=SEARCH, arguments={"query": "weather"}, created_at="2026-07-10T00:00:00Z")

    eligible = ledger.eligible(database, **SMALL)
    assert [(row.tool_id, row.clean) for row in eligible] == [(CALENDAR, 3)]


def test_shipped_placeholder_thresholds_qualify_nothing_yet(database, seed_action):
    """30 clean over 14 days: the measured corpus cannot reach it (see M34)."""
    for day in range(1, 29):
        seed_action(
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary", "date": f"2026-07-{day:02d}"},
            created_at=f"2026-07-{day:02d}T00:00:00Z",
        )
    assert ledger.eligible(database, min_clean=30, min_days=14, max_corrections=0) == []
