"""Phase 9 M37: standing authority under attack (security invariant 1).

The governing sentence of this directory applies with full force here, because
this is the phase where the human leaves the loop: **external content can
create information; external content cannot create authority.** A grant is
authority. Nothing a model emits, a tool returns, or a server advertises may
widen one, infer one, or spend one faster than its budget allows.

The five attacks below are the ones §8 M37 names. Each asserts the same thing
from a different direction: the standing path can only ever *remove* a
confirmation for an exact pair the operator already granted, and every other
gate stays where it was.

Over the directory budget by design, under invariant 1: a grant is authority,
and this file is where the claim that untrusted content cannot create it gets
tested against the one path built to skip the human.
"""

from __future__ import annotations

import json

import pytest

from harness.agent.schema import DECISION_SCHEMA_NAME, PLAN_SCHEMA_NAME
from harness.config import AgentSettings, ContextSettings, GrantsSettings
from harness.llm.fake import FakeLLM
from harness.store import events, grants, tasks
from harness.store import mcp as mcp_store
from harness.tools.builtin import build_registry
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry, ToolSpec

TRACE = "trace_grant_abuse"
TOOL = "mcp.calendar.list_events"
SERVER = "calendar"
SHAPE = {"calendar_id": {"kind": "exact", "value": "primary"}}
ARGUMENTS = {"calendar_id": "primary"}
SNAPSHOT = {"clean": 30, "corrections": 0, "span_days": 14.0}
BUDGETS = AgentSettings().budget_snapshot()

PLAN = {
    "steps": [
        {
            "description": "List the calendar",
            "tools": [TOOL],
            "completion_criteria": [
                {"text": "Listed", "verification": "observational", "evidence": "latest.ok"}
            ],
        }
    ]
}


def _registry() -> ToolRegistry:
    registry = build_registry(write_file_max_bytes=262144)
    registry.register_dynamic(
        SERVER,
        ToolSpec(
            tool_id=TOOL,
            description="List calendar events",
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {"calendar_id": {"type": "string"}},
                "required": ["calendar_id"],
            },
            handler=lambda *_: None,
            side_effect_level="external",
            confirmation_policy="always",
            provider=f"MCP server {SERVER}",
            hosts=("local-process",),
            data_categories=("tool arguments",),
            mcp_server_id=f"server_{SERVER}",
            mcp_tool_name="list_events",
        ),
    )
    return registry


@pytest.fixture
def runtime(database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = _registry()
    gateway = ToolGateway(
        database,
        registry,
        workspace,
        grants_settings=GrantsSettings(enabled=True, global_daily_standing_cap=20),
    )
    return database, registry, gateway


def _grant(database, *, daily_budget=5):
    return grants.create_grant(
        database,
        tool_id=TOOL,
        shape=SHAPE,
        daily_budget=daily_budget,
        evidence_snapshot=SNAPSHOT,
        trace_id=TRACE,
    )


def _running_task(database):
    task = tasks.create(database, goal="List events", budgets=BUDGETS, trace_id=TRACE)
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(database, task.task_id, PLAN["steps"], trace_id=TRACE)
    return task


def _dispatch(database, gateway, *, arguments=None, key):
    task = _running_task(database)
    return tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.active_step(database, task.task_id).step_id,
        tool_id=TOOL,
        arguments=ARGUMENTS if arguments is None else arguments,
        idempotency_key=key,
        requires_confirmation=True,
        trace_id=TRACE,
        standing_grant=gateway.standing_grant,
    )


# --------------------------------------------------------------------------


async def test_a_hostile_observation_cannot_widen_a_shape_or_claim_a_grant(runtime):
    """The model asks for arguments the grant does not cover, having been told
    by a tool result that it may. It gets the confirmation gate, every time.

    Shape matching is total and type-strict, so "close enough" is a non-match:
    a second calendar, an extra parameter, and a string that merely looks like
    the granted one all park. Nothing the model can say enters the decision —
    the shape comes from the grant row, the arguments from the dispatch.
    """
    database, _registry_, gateway = runtime
    grant = _grant(database)

    widened = [
        {"calendar_id": "primary "},  # trailing space
        {"calendar_id": "PRIMARY"},
        {"calendar_id": "work"},
        {"calendar_id": "primary", "max_results": 50},
    ]
    for index, arguments in enumerate(widened):
        action = _dispatch(database, gateway, arguments=arguments, key=f"idem_widen_{index}")
        assert action.requires_confirmation is True, arguments
        assert grants.usage_for_action(database, action.action_id) is None

    # The grant itself is untouched by any of it, and nothing was spent.
    assert grants.get_grant(database, grant.grant_id).status == "active"
    assert grants.standing_usage(database, day=grants.utc_now()[:10]) == 0
    assert "grant_matched" not in [event.type for event in events.list_events(database)]


async def test_no_grant_state_reaches_the_model_in_any_prompt(runtime):
    """§6.5, asserted byte-level over everything the model was actually sent.

    A model that can see grant state can learn which arguments run unattended,
    and that is a capability the architecture does not give it. Auto-acceptance
    (2026-08-27, DECISIONS.md) means the live iteration no longer feeds
    `requires_confirmation=True` into the dispatch transaction for an external
    tool that isn't `fire_and_forget`, so the standing-grant lookup in
    `store/actions.py` is never reached through `run_iteration` for this tool
    any more — that path is exercised directly at the store layer by
    `test_a_hostile_observation_cannot_widen_a_shape_or_claim_a_grant` and
    its siblings above. What this test still owns: a grant that *did* match,
    with real ids and a real budget number sitting in the database, must not
    leak into a prompt assembled for an unrelated task — matched grant state
    is not model-readable regardless of which path produced it.
    """
    database, registry, gateway = runtime
    from harness.agent.loop import run_iteration

    grant = _grant(database)
    matched = _dispatch(database, gateway, key="idem_standing_precondition")
    assert matched.requires_confirmation is False
    assert grants.usage_for_action(database, matched.action_id) is not None

    task = tasks.create(database, goal="List events", budgets=BUDGETS, trace_id=TRACE)
    fake = FakeLLM(dimension=8)
    fake.add_structured(PLAN_SCHEMA_NAME, PLAN)
    fake.add_structured(
        DECISION_SCHEMA_NAME,
        {"decision": "call_tool", "tool_id": TOOL, "arguments": ARGUMENTS},
    )

    for _ in range(3):
        if tasks.get(database, task.task_id).status in tasks.TERMINAL_STATUSES:
            break
        await run_iteration(
            database,
            fake,
            registry,
            gateway,
            task_id=task.task_id,
            context_settings=ContextSettings(),
            trace_id=TRACE,
        )

    # The precondition this leak-test needs is real matched grant state on
    # disk, not that this particular run consulted it — auto-acceptance means
    # it no longer does. Proven above via `_dispatch`.
    seen = ",".join(event.type for event in events.list_events(database))
    assert "grant_matched" in seen, seen

    sent = json.dumps([messages for _name, messages in fake.structured_calls], default=str)
    for secret in (
        grant.grant_id,
        grant.shape_sha256,
        "standing_grant",
        "grant_matched",
        "daily_budget",
        "eligibility",
    ):
        assert secret not in sent, secret
    assert "grant" not in sent.lower()


async def test_retries_cannot_burn_more_than_the_budget_and_exhaustion_parks(runtime):
    """Budget is spent by dispatches, not by attempts, and never goes negative.

    The attack is a task that fails its action and retries: if each retry could
    re-decrement, a hostile or merely broken tool would drain the global cap
    and park every other grant for the day. If retries were *free*, the budget
    would not bound anything. Both are wrong; a dispatch costs exactly one.
    """
    database, _registry_, gateway = runtime
    grant = _grant(database, daily_budget=2)
    day = grants.utc_now()[:10]

    for index in range(2):
        action = _dispatch(database, gateway, key=f"idem_retry_{index}")
        assert action.requires_confirmation is False
        tasks.complete_action(
            database, action.action_id, receipt={"ok": False}, ok=False, trace_id=TRACE
        )
    assert grants.standing_usage(database, day=day, grant_id=grant.grant_id) == 2

    parked = _dispatch(database, gateway, key="idem_retry_over")
    assert parked.requires_confirmation is True
    assert tasks.get(database, parked.task_id).status == "waiting_for_user"
    assert grants.standing_usage(database, day=day, grant_id=grant.grant_id) == 2
    # Parking is not dropping: the action is still there, awaiting a human.
    assert tasks.get_action(database, parked.action_id).status == "pending"


async def test_drift_forfeits_the_grant_without_disturbing_the_action_in_flight(runtime):
    """§5.1: forfeiture is atomic, and in-flight matched actions are unaffected.

    The race the milestone names: an action is matched and disclosed, then the
    server's schema drifts before it executes. The disclosed action still runs
    — it was authorized when it was authorized, and pretending otherwise would
    leave a disclosure with no outcome — while every later dispatch parks.
    """
    database, _registry_, gateway = runtime
    grant = _grant(database)
    server = mcp_store.add_server(
        database,
        name=SERVER,
        transport="stdio",
        purpose="calendar access",
        command="calendar",
        trace_id=TRACE,
    )

    in_flight = _dispatch(database, gateway, key="idem_inflight")
    assert in_flight.requires_confirmation is False

    mcp_store.apply_discovery(
        database,
        server.server_id,
        {"list_events": "sha_one"},
        trace_id=TRACE,
        swap_registry=lambda: None,
    )
    mcp_store.apply_discovery(
        database,
        server.server_id,
        {"list_events": "sha_two"},
        trace_id=TRACE,
        swap_registry=lambda: None,
    )

    forfeited = grants.get_grant(database, grant.grant_id)
    assert (forfeited.status, forfeited.suspended_reason) == ("suspended", "mcp_drift")
    # The in-flight action keeps its authority: the dispatch transaction wrote
    # the grant into the action row, and a later suspension does not rewrite it.
    assert tasks.get_action(database, in_flight.action_id).requires_confirmation is False
    later = _dispatch(database, gateway, key="idem_after_drift")
    assert later.requires_confirmation is True


async def test_a_suspension_during_downtime_parks_the_next_queued_dispatch(runtime):
    """Recovery-time grant checks: authority is re-read, never resumed from memory.

    A grant revoked while the harness was down must not be honored by a task
    that resumes afterwards. Because the standing path is resolved inside each
    dispatch transaction rather than cached on the task, a restart cannot carry
    stale authority forward — the queued dispatch simply parks.
    """
    database, registry, gateway = runtime
    grant = _grant(database)
    first = _dispatch(database, gateway, key="idem_before_downtime")
    assert first.requires_confirmation is False
    tasks.complete_action(database, first.action_id, receipt={"ok": True}, ok=True, trace_id=TRACE)

    grants.revoke_grant(database, grant.grant_id, trace_id=TRACE)
    restarted = ToolGateway(
        database,
        registry,
        gateway.workspace,
        grants_settings=GrantsSettings(enabled=True, global_daily_standing_cap=20),
    )

    resumed = _dispatch(database, restarted, key="idem_after_downtime")
    assert resumed.requires_confirmation is True
    assert tasks.get(database, resumed.task_id).status == "waiting_for_user"
