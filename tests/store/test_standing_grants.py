"""Phase 9 M36: standing grants, the budgeted standing path, and forfeiture.

Every contract here is a §5.1 transaction contract or a §6 behavioral one. The
budget is *computed* from `grant_usage` rows rather than stored as a counter,
so the exactly-once decrement under crash injection is a property of the schema
rather than of careful bookkeeping: the usage row and the action it belongs to
commit together or neither exists.

Over the directory budget by design, under invariant 11: this is the only
mechanism in the system that lets an external mutation run with no human in the
loop, and the §11 negative-path ratio applies to it in full.
"""

from __future__ import annotations

import pytest

from harness.config import AgentSettings
from harness.grants import shapes
from harness.store import events, grants, tasks
from tests.support.crash import Crash, crash_now

BUDGETS = AgentSettings().budget_snapshot()
TRACE = "trace_standing"
CALENDAR = "mcp.gcal.list_events"
SEARCH = "mcp.exa.search"
SHAPE = {"calendar_id": {"kind": "exact", "value": "primary"}}
SNAPSHOT = {"clean": 30, "corrections": 0, "span_days": 14.0}


def _grant(database, *, tool_id=CALENDAR, shape=None, daily_budget=5):
    return grants.create_grant(
        database,
        tool_id=tool_id,
        shape=SHAPE if shape is None else shape,
        daily_budget=daily_budget,
        evidence_snapshot=SNAPSHOT,
        trace_id=TRACE,
    )


def _running_task(database, tool_id=CALENDAR):
    task = tasks.create(database, goal="Exercise a tool", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Call it", "tools": [tool_id], "completion_criteria": []}],
        trace_id=TRACE,
    )
    return task


class _CrashAfterUsage:
    """The standing path, crashing after its usage row is written.

    Faithful to a process death between the `grant_usage` insert and the
    `COMMIT` — the only window in which a budget could be double-counted.
    """

    def __init__(self, inner):
        self._inner = inner

    def resolve(self, *args, **kwargs):
        return self._inner.resolve(*args, **kwargs)

    def record(self, *args, **kwargs):
        self._inner.record(*args, **kwargs)
        raise Crash("injected crash")


def _dispatch(database, task, *, tool_id=CALENDAR, arguments=None, key=None, hooks=None):
    return tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.active_step(database, task.task_id).step_id,
        tool_id=tool_id,
        arguments={"calendar_id": "primary"} if arguments is None else arguments,
        idempotency_key=key or f"idem_{task.task_id}",
        requires_confirmation=True,
        trace_id=TRACE,
        standing_grant=hooks,
    )


def _settle(database, action_id, *, ok=True):
    tasks.complete_action(
        database,
        action_id,
        receipt={"ok": ok, "output": {}},
        ok=ok,
        trace_id=TRACE,
    )


def _types(database):
    return [event.type for event in events.list_events(database)]


# --- §6.1/§6.3 creation ------------------------------------------------------


def test_created_grant_is_active_shaped_and_audited_without_leaking_values(database):
    grant = _grant(database)

    assert grant.status == "active"
    assert grant.shape_sha256 == shapes.digest(SHAPE)
    assert grants.get_grant(database, grant.grant_id) == grant
    assert grants.list_grants(database, status="active") == [grant]
    (created,) = [e for e in events.list_events(database) if e.type == "grant_created"]
    assert created.payload == {
        "grant_id": grant.grant_id,
        "tool_id": CALENDAR,
        "shape_sha256": grant.shape_sha256,
        "daily_budget": 5,
        "clean": 30,
    }
    assert "primary" not in str(created.payload)


def test_creation_refuses_unbounded_shapes_and_rolls_back_on_crash(database):
    for bad in (
        {},
        {"calendar_id": {"kind": "wildcard"}},
        {"calendar_id": {"kind": "exact"}},
        {"calendar_id": {"kind": "enum", "values": []}},
        {"span": {"kind": "range", "min": 9, "max": 1}},
    ):
        with pytest.raises(ValueError):
            grants.create_grant(
                database,
                tool_id=CALENDAR,
                shape=bad,
                daily_budget=5,
                evidence_snapshot=SNAPSHOT,
                trace_id=TRACE,
            )

    with pytest.raises(Crash):
        grants.create_grant(
            database,
            tool_id=CALENDAR,
            shape=SHAPE,
            daily_budget=5,
            evidence_snapshot=SNAPSHOT,
            trace_id=TRACE,
            after_change=crash_now,
        )

    assert grants.list_grants(database) == []
    assert "grant_created" not in _types(database)


def test_a_second_active_grant_on_the_same_pair_is_refused(database):
    _grant(database)
    with pytest.raises(ValueError, match="already granted"):
        _grant(database)


# --- §6.1/§5.1 the standing path --------------------------------------------


def test_matching_dispatch_runs_unattended_and_commits_its_usage_and_event(database):
    grant = _grant(database)
    hooks = grants.standing_path(global_cap=20)
    task = _running_task(database)

    action = _dispatch(database, task, hooks=hooks)

    assert action.requires_confirmation is False
    assert action.confirmed_at is None
    assert tasks.get(database, task.task_id).status == "waiting_for_tool"
    assert grants.usage_for_action(database, action.action_id) == grant.grant_id
    (matched,) = [e for e in events.list_events(database) if e.type == "grant_matched"]
    assert matched.payload == {
        "action_id": action.action_id,
        "grant_id": grant.grant_id,
        "tool_id": CALENDAR,
        "shape_sha256": grant.shape_sha256,
    }
    assert "confirmation_required" not in _types(database)


def test_every_non_match_takes_the_confirmation_path_silently(database):
    _grant(database)
    hooks = grants.standing_path(global_cap=20)

    for index, (tool_id, arguments) in enumerate(
        [
            # A different tool, an extra parameter, a missing parameter, a
            # different value, and a same-looking value of another type.
            (SEARCH, {"calendar_id": "primary"}),
            (CALENDAR, {"calendar_id": "primary", "max_results": 10}),
            (CALENDAR, {}),
            (CALENDAR, {"calendar_id": "work"}),
            (CALENDAR, {"calendar_id": 1}),
        ]
    ):
        task = _running_task(database, tool_id)
        action = _dispatch(
            database,
            task,
            tool_id=tool_id,
            arguments=arguments,
            key=f"idem_nonmatch_{index}",
            hooks=hooks,
        )
        assert action.requires_confirmation is True, (tool_id, arguments)
        assert grants.usage_for_action(database, action.action_id) is None
        assert tasks.get(database, task.task_id).status == "waiting_for_user"

    assert "grant_matched" not in _types(database)


def test_a_suspended_or_revoked_grant_matches_nothing(database):
    grant = _grant(database)
    hooks = grants.standing_path(global_cap=20)
    grants.suspend_grant(database, grant.grant_id, reason="operator", trace_id=TRACE)

    action = _dispatch(database, _running_task(database), hooks=hooks, key="idem_suspended")
    assert action.requires_confirmation is True

    grants.revoke_grant(database, grant.grant_id, trace_id=TRACE)
    action = _dispatch(database, _running_task(database), hooks=hooks, key="idem_revoked")
    assert action.requires_confirmation is True
    assert "grant_matched" not in _types(database)


# --- §6.4 budgets ------------------------------------------------------------


def test_per_grant_budget_parks_at_the_boundary_and_counts_exactly_once(database, monkeypatch):
    grant = _grant(database, daily_budget=2)
    hooks = grants.standing_path(global_cap=20)
    for module in (tasks, grants):
        monkeypatch.setattr(module, "utc_now", lambda: "2026-08-05T09:00:00Z")

    for index in range(2):
        task = _running_task(database)
        action = _dispatch(database, task, hooks=hooks, key=f"idem_budget_{index}")
        assert action.requires_confirmation is False
        _settle(database, action.action_id)

    assert grants.standing_usage(database, grant_id=grant.grant_id, day="2026-08-05") == 2

    task = _running_task(database)
    parked = _dispatch(database, task, hooks=hooks, key="idem_budget_over")
    assert parked.requires_confirmation is True
    assert tasks.get(database, task.task_id).status == "waiting_for_user"
    assert grants.usage_for_action(database, parked.action_id) is None
    (exhausted,) = [e for e in events.list_events(database) if e.type == "grant_budget_exhausted"]
    assert exhausted.payload == {
        "grant_id": grant.grant_id,
        "tool_id": CALENDAR,
        "scope": "grant",
        "used": 2,
        "cap": 2,
    }

    # The next UTC day is a fresh budget; the grant itself never changed.
    for module in (tasks, grants):
        monkeypatch.setattr(module, "utc_now", lambda: "2026-08-06T09:00:00Z")
    action = _dispatch(database, _running_task(database), hooks=hooks, key="idem_budget_next_day")
    assert action.requires_confirmation is False
    assert grants.get_grant(database, grant.grant_id).status == "active"


def test_global_cap_parks_across_grants(database, monkeypatch):
    _grant(database)
    _grant(database, tool_id=SEARCH, shape={"query": {"kind": "exact", "value": "weather"}})
    hooks = grants.standing_path(global_cap=1)
    for module in (tasks, grants):
        monkeypatch.setattr(module, "utc_now", lambda: "2026-08-05T09:00:00Z")

    first = _dispatch(database, _running_task(database), hooks=hooks, key="idem_global_1")
    assert first.requires_confirmation is False

    second = _dispatch(
        database,
        _running_task(database, SEARCH),
        tool_id=SEARCH,
        arguments={"query": "weather"},
        key="idem_global_2",
        hooks=hooks,
    )
    assert second.requires_confirmation is True
    (exhausted,) = [e for e in events.list_events(database) if e.type == "grant_budget_exhausted"]
    assert exhausted.payload["scope"] == "global"


def test_a_crashed_dispatch_consumes_no_budget(database, monkeypatch):
    grant = _grant(database, daily_budget=1)
    hooks = grants.standing_path(global_cap=20)
    for module in (tasks, grants):
        monkeypatch.setattr(module, "utc_now", lambda: "2026-08-05T09:00:00Z")
    task = _running_task(database)

    with pytest.raises(Crash):
        _dispatch(database, task, hooks=_CrashAfterUsage(hooks), key="idem_crash")

    assert tasks.list_actions(database, task.task_id) == []
    assert grants.standing_usage(database, grant_id=grant.grant_id, day="2026-08-05") == 0
    assert "grant_matched" not in _types(database)
    action = _dispatch(database, _running_task(database), hooks=hooks, key="idem_after_crash")
    assert action.requires_confirmation is False


# --- §6.6 forfeiture ---------------------------------------------------------


def test_a_correction_on_a_matched_action_suspends_its_grant_atomically(database):
    grant = _grant(database)
    hooks = grants.standing_path(global_cap=20)
    action = _dispatch(database, _running_task(database), hooks=hooks)
    _settle(database, action.action_id)

    with pytest.raises(Crash):
        grants.record_correction(
            database,
            action_id=action.action_id,
            kind="undo",
            trace_id=TRACE,
            after_change=crash_now,
        )
    assert grants.get_grant(database, grant.grant_id).status == "active"

    grants.record_correction(database, action_id=action.action_id, kind="undo", trace_id=TRACE)

    suspended = grants.get_grant(database, grant.grant_id)
    assert (suspended.status, suspended.suspended_reason) == ("suspended", "correction")
    (event,) = [e for e in events.list_events(database) if e.type == "grant_suspended"]
    assert event.payload == {
        "grant_id": grant.grant_id,
        "tool_id": CALENDAR,
        "reason": "correction",
    }


def test_three_consecutive_tool_failures_suspend_before_the_next_dispatch(database):
    grant = _grant(database, daily_budget=20)
    hooks = grants.standing_path(global_cap=20)

    # A success inside the run breaks the streak; only the tail counts.
    for index, ok in enumerate((False, False, True)):
        action = _dispatch(
            database, _running_task(database), hooks=hooks, key=f"idem_mixed_{index}"
        )
        assert action.requires_confirmation is False
        _settle(database, action.action_id, ok=ok)

    for index in range(3):
        action = _dispatch(database, _running_task(database), hooks=hooks, key=f"idem_fail_{index}")
        assert action.requires_confirmation is False
        _settle(database, action.action_id, ok=False)

    parked = _dispatch(database, _running_task(database), hooks=hooks, key="idem_after_failures")

    assert parked.requires_confirmation is True
    assert grants.usage_for_action(database, parked.action_id) is None
    forfeited = grants.get_grant(database, grant.grant_id)
    assert (forfeited.status, forfeited.suspended_reason) == ("suspended", "consecutive_failures")


def test_reinstatement_is_an_operator_act_and_revocation_is_terminal(database):
    grant = _grant(database)
    grants.suspend_grant(database, grant.grant_id, reason="correction", trace_id=TRACE)

    # Suspension is idempotent in effect but not a transition to repeat: only
    # an active grant may be suspended, so the second call names the fault.
    with pytest.raises(ValueError, match="not active"):
        grants.suspend_grant(database, grant.grant_id, reason="correction", trace_id=TRACE)

    grants.reinstate_grant(database, grant.grant_id, evidence_snapshot=SNAPSHOT, trace_id=TRACE)
    reinstated = grants.get_grant(database, grant.grant_id)
    assert (reinstated.status, reinstated.suspended_reason) == ("active", None)
    (event,) = [e for e in events.list_events(database) if e.type == "grant_reinstated"]
    assert event.payload["grant_id"] == grant.grant_id

    grants.revoke_grant(database, grant.grant_id, trace_id=TRACE)
    for act in (
        lambda: grants.reinstate_grant(
            database, grant.grant_id, evidence_snapshot=SNAPSHOT, trace_id=TRACE
        ),
        lambda: grants.suspend_grant(database, grant.grant_id, reason="correction", trace_id=TRACE),
    ):
        with pytest.raises(ValueError, match="revoked"):
            act()
