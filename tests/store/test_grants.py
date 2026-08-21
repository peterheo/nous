"""Phase 9 correction and trust-ledger persistence (store invariant 10).

The suite rebuild accidentally omitted this durable evidence contract. These
two tests are the budget exception: M36 will trust this ledger when deciding
whether an operator may create standing authority.
"""

from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.grants import ledger, shapes
from harness.store import events, grants, tasks
from tests.support.crash import Crash, crash_now

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_grants"
CALENDAR = "mcp.gcal.list_events"
SEARCH = "mcp.exa.search"
THRESHOLDS = {"min_clean": 3, "min_days": 2, "max_corrections": 0}


def _record_action(
    database,
    monkeypatch,
    *,
    tool_id,
    arguments,
    created_at,
    requires_confirmation=True,
    complete=True,
):
    # The clock is faked in every module that stamps a row on this path:
    # task creation, the plan revision, and the action itself.
    for module in ("tasks", "plans", "actions"):
        monkeypatch.setattr(f"harness.store.{module}.utc_now", lambda: created_at)
    task = tasks.create(database, goal="Exercise a tool", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Call it", "tools": [tool_id], "completion_criteria": []}],
        trace_id=TRACE,
    )
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.active_step(database, task.task_id).step_id,
        tool_id=tool_id,
        arguments=arguments,
        idempotency_key=f"idem_{task.task_id}",
        requires_confirmation=requires_confirmation,
        trace_id=TRACE,
    )
    if requires_confirmation:
        tasks.confirm_action(database, task.task_id, action.action_id, trace_id=TRACE)
    if complete:
        tasks.complete_action(
            database,
            action.action_id,
            receipt={"ok": True, "output": {}},
            ok=True,
            trace_id=TRACE,
        )
    return action.action_id


def _pair(rows, tool_id, arguments):
    digest = shapes.digest(shapes.exact_shape(arguments))
    return next(
        (row for row in rows if row.tool_id == tool_id and row.shape_sha256 == digest),
        None,
    )


def test_correction_rolls_back_then_appends_and_resets_only_its_pair(database, monkeypatch):
    calendar_actions = []
    for day in (10, 11, 12):
        created_at = f"2026-07-{day}T00:00:00Z"
        calendar_actions.append(
            _record_action(
                database,
                monkeypatch,
                tool_id=CALENDAR,
                arguments={"calendar_id": "primary"},
                created_at=created_at,
            )
        )
        _record_action(
            database,
            monkeypatch,
            tool_id=SEARCH,
            arguments={"query": "weather"},
            created_at=created_at,
        )

    before = ledger.evidence(database, **THRESHOLDS)
    assert _pair(before, CALENDAR, {"calendar_id": "primary"}).eligible
    assert _pair(before, SEARCH, {"query": "weather"}).eligible

    monkeypatch.setattr(grants, "utc_now", lambda: "2026-07-12T12:00:00Z")
    with pytest.raises(ValueError, match="unknown correction kind"):
        grants.record_correction(
            database, action_id=calendar_actions[-1], kind="invented", trace_id=TRACE
        )
    with pytest.raises(LookupError, match="action_missing"):
        grants.record_correction(database, action_id="action_missing", kind="flag", trace_id=TRACE)
    with pytest.raises(Crash):
        grants.record_correction(
            database,
            action_id=calendar_actions[-1],
            kind="flag",
            trace_id=TRACE,
            after_change=crash_now,
        )

    assert grants.list_corrections(database) == []
    assert not [
        event for event in events.list_events(database) if event.type == "correction_recorded"
    ]
    after_crash = ledger.evidence(database, **THRESHOLDS)
    assert _pair(after_crash, CALENDAR, {"calendar_id": "primary"}).eligible
    assert _pair(after_crash, SEARCH, {"query": "weather"}).eligible

    correction = grants.record_correction(
        database, action_id=calendar_actions[-1], kind="flag", trace_id=TRACE
    )

    after = ledger.evidence(database, **THRESHOLDS)
    calendar = _pair(after, CALENDAR, {"calendar_id": "primary"})
    search = _pair(after, SEARCH, {"query": "weather"})
    assert (calendar.clean, calendar.corrections, calendar.eligible) == (0, 1, False)
    assert search.eligible
    assert grants.list_corrections(database, action_id=calendar_actions[-1]) == [correction]
    (recorded,) = [
        event for event in events.list_events(database) if event.type == "correction_recorded"
    ]
    assert recorded.payload == {
        "action_id": calendar_actions[-1],
        "tool_id": CALENDAR,
        "kind": "flag",
        "correction_id": correction.correction_id,
    }

    monkeypatch.setattr(grants, "utc_now", lambda: "2026-07-12T13:00:00Z")
    appended = grants.record_correction(
        database, action_id=calendar_actions[-2], kind="edit", trace_id=TRACE
    )

    assert grants.list_corrections(database) == [correction, appended]
    correction_events = [
        event for event in events.list_events(database) if event.type == "correction_recorded"
    ]
    assert [event.payload["correction_id"] for event in correction_events] == [
        correction.correction_id,
        appended.correction_id,
    ]
    assert grants.list_grants(database) == []


def test_ledger_counts_only_clean_confirmed_exact_pair_history(database, monkeypatch):
    for day in (10, 11, 12):
        _record_action(
            database,
            monkeypatch,
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary"},
            created_at=f"2026-07-{day}T00:00:00Z",
        )
        _record_action(
            database,
            monkeypatch,
            tool_id=CALENDAR,
            arguments={"calendar_id": "primary", "date": f"2026-07-{day}"},
            created_at=f"2026-07-{day}T01:00:00Z",
        )

    _record_action(
        database,
        monkeypatch,
        tool_id=CALENDAR,
        arguments={"calendar_id": "primary"},
        created_at="2026-07-13T00:00:00Z",
        requires_confirmation=False,
    )
    _record_action(
        database,
        monkeypatch,
        tool_id=CALENDAR,
        arguments={"calendar_id": "primary"},
        created_at="2026-07-14T00:00:00Z",
        complete=False,
    )

    rows = ledger.evidence(database, **THRESHOLDS)
    primary = _pair(rows, CALENDAR, {"calendar_id": "primary"})
    variants = [
        row for row in rows if row.tool_id == CALENDAR and row.shape_sha256 != primary.shape_sha256
    ]
    assert (primary.clean, primary.span_days, primary.eligible) == (3, 2.0, True)
    assert len(variants) == 3
    assert all(row.clean == 1 and not row.eligible for row in variants)
