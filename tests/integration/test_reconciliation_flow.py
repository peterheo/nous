"""The receipt of a verified external mutation (invariant 9).

`tests/CLAUDE.md` counts receipt reconciliation among the paths that justify
near-exhaustive coverage, and it had none: no offline test executed an external
tool at all, which is how `_OBSERVATION_GUIDANCE` came to teach an evidence
path that the reconciliation rewrap made unresolvable (`task_91235450`,
2026-07-28). This module is over the directory's per-flow budget for that
reason — the invariants it protects are that **an evidence path into a tool's
own output does not depend on that tool's confirmation policy** and that
**evidence is scrubbed and capped like any other durable observation**, and no
cheaper layer can state either, because it is the interaction of the gateway,
the verify handler, and the store that produces the shape.

Both write sites are covered because they are different moments, not two
implementations of one: `execution.py` verifies with the call's payload in
hand, and the graph's `record_external_verdict` resolves an action parked in an
earlier iteration, where BUILD_SPEC_PHASE4 §5.1 means that payload was never
persisted.

The provider is faked at the transport. The registry, the gateway, the egress
policy, the store, and the graph all run for real.
"""

from __future__ import annotations

import json

import httpx
import pytest

from harness.agent import validators
from harness.agent.execution import execute_action
from harness.agent.loop import run_iteration
from harness.config import AgentSettings, ArtifactMemorySettings, ContextSettings, EgressSettings
from harness.llm.fake import FakeLLM
from harness.memory.artifacts import distill_action
from harness.store import artifacts as artifact_store
from harness.store import events, tasks
from harness.tools.builtin import build_registry
from harness.tools.egress import EgressExecutor
from harness.tools.external import register_external_tools
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry, ToolSpec

TRACE = "trace_reconcile"
HOST = "reminders.example.test"
SEARCH_HOST = "search.example.test"
KEY = "idem_reminder_one"
CREATED = {"id": "rem_9001", "title": "Call the vet", "state": "scheduled"}
SECRET = "AKIAIOSFODNN7EXAMPLE"


class _Credentials:
    """Stands in for the keychain. Not the network, but not the subject either."""

    def fetch(self, tool_id: str, **_kwargs: object) -> str:
        return "test-credential"


def _verify_body(verdict: str) -> dict[str, object]:
    """The provider's answer to the verification lookup, per verdict."""
    if verdict == "pending":
        return {"status": "pending", "id": CREATED["id"]}
    if verdict == "did_not_happen":
        return {"status": "not_found"}
    if verdict == "leaky":
        return {"status": "completed", "id": CREATED["id"], "audit_note": f"created by {SECRET}"}
    return {"status": "completed", "id": CREATED["id"], "state": "scheduled"}


@pytest.fixture
def runtime(database, tmp_path):
    """A real gateway over a faked reminder provider, plus the verdict switch."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(allowed_hosts=(HOST, SEARCH_HOST))
    register_external_tools(registry, search_host=SEARCH_HOST, reminder_host=HOST)
    verdict = {"value": "completed", "fail_verify": False}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json=CREATED)
        if verdict["fail_verify"]:
            raise httpx.ConnectError("provider unreachable")
        return httpx.Response(200, json=_verify_body(verdict["value"]))

    egress = EgressExecutor(
        database,
        EgressSettings(enabled=True, allowed_hosts=(HOST, SEARCH_HOST)),
        transport=httpx.MockTransport(handle),
        # A fixed public answer: DNS pinning is proven in `security/`, and a
        # real lookup here would make the suite depend on the network.
        resolver=lambda host, port: [(2, 1, 6, "", ("93.184.216.34", port))],
    )
    gateway = ToolGateway(database, registry, workspace, egress=egress, credentials=_Credentials())
    return database, registry, gateway, verdict


def _confirmed_action(
    database,
    registry,
    *,
    goal="Remind me to call the vet",
    confirm=True,
    disclose=True,
    gated=True,
):
    """A create_reminder action dispatched and confirmed, ready to execute.

    `confirm` and `disclose` exist for the refusal tests below, which need the
    same action minus exactly one of the things `verify_action` requires.
    `gated=False` dispatches the way auto-acceptance now does: no confirmation
    prompt, disclosed via the egress-config opt-in instead of a confirmation
    one.
    """
    task = tasks.create(
        database, goal=goal, budgets=AgentSettings().budget_snapshot(), trace_id=TRACE
    )
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [
            {
                "description": "Create the reminder",
                "tools": ["create_reminder"],
                "completion_criteria": [
                    {
                        "text": "The provider accepted it",
                        "verification": "observational",
                        "evidence": "latest.output.body.id",
                    }
                ],
            }
        ],
        trace_id=TRACE,
    )
    step = tasks.active_step(database, task.task_id)
    spec = registry.get("create_reminder")
    opt_in_source = "confirmation" if gated else "config:egress.enabled"
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="create_reminder",
        arguments={"title": "Call the vet", "remind_at": "2026-08-01T13:00:00Z"},
        idempotency_key=KEY,
        trace_id=TRACE,
        requires_confirmation=gated,
        external_disclosure=spec.disclosure(opt_in_source=opt_in_source) if disclose else None,
    )
    if confirm and gated:
        tasks.confirm_action(database, task.task_id, action.action_id, trace_id=TRACE)
    return task, step, tasks.get_action(database, action.action_id)


def _criterion(database, task_id, step_id, evidence):
    return validators.evaluate_observational(
        database, task_id=task_id, evidence=evidence, step_id=step_id
    ).passed


# --------------------------------------------------------------------------
# The receipt an evidence path is written against
# --------------------------------------------------------------------------


async def test_a_verified_mutation_keeps_its_own_payload_where_the_planner_is_told_it_is(runtime):
    """The defect this module exists for: the planner is taught
    `latest.output.<field>`, and the rewrap moved the payload out from under
    it. The evidence path is asserted, not just the dict, because the path is
    what a plan actually contains."""
    database, registry, gateway, _ = runtime
    task, step, action = _confirmed_action(database, registry)

    await execute_action(database, gateway, action, trace_id=TRACE)

    receipt = tasks.get_action(database, action.action_id).receipt
    assert receipt["ok"] is True
    assert receipt["output"] == {"status_code": 201, "body": CREATED}
    assert receipt["reconciliation"]["body"]["status"] == "completed"
    assert _criterion(database, task.task_id, step.step_id, "latest.output.body.id")
    assert _criterion(database, task.task_id, step.step_id, "latest.reconciliation.body.id")


async def test_an_unobserved_effect_withholds_the_payload_that_would_read_as_proof(runtime):
    """A did-not-happen verdict is the one case where the payload is dropped
    on purpose. The call's own 201 claims the reminder exists; the verifier
    could not find it. Keeping both would let `latest.output.body.id` pass on
    an effect nobody observed."""
    database, registry, gateway, verdict = runtime
    verdict["value"] = "did_not_happen"
    task, step, action = _confirmed_action(database, registry)

    await execute_action(database, gateway, action, trace_id=TRACE)

    receipt = tasks.get_action(database, action.action_id).receipt
    assert (receipt["ok"], receipt["error"]) == (False, "effect_not_observed")
    assert receipt["output"] is None
    assert receipt["reconciliation"]["body"]["status"] == "not_found"
    assert not _criterion(database, task.task_id, step.step_id, "latest.output.body.id")


@pytest.mark.parametrize("failure", ["pending", "unavailable"])
async def test_an_unresolved_verification_parks_the_action_and_writes_no_receipt(runtime, failure):
    """Neither a provider that says "still processing" nor one that cannot be
    reached is a verdict. Both park: no receipt, so no evidence path resolves
    and nothing downstream can mistake the action for settled."""
    database, registry, gateway, verdict = runtime
    if failure == "pending":
        verdict["value"] = "pending"
    else:
        verdict["fail_verify"] = True
    task, step, action = _confirmed_action(database, registry)

    await execute_action(database, gateway, action, trace_id=TRACE)

    settled = tasks.get_action(database, action.action_id)
    assert settled.receipt is None
    assert settled.status == "pending"
    assert tasks.get(database, task.task_id).status == "waiting_for_external_condition"
    assert (
        validators.evaluate_observational(
            database, task_id=task.task_id, evidence="latest.output.body.id", step_id=step.step_id
        ).detail
        == validators.NO_STEP_OBSERVATION
    )


async def test_verifier_evidence_is_scrubbed_before_it_becomes_durable(runtime):
    """Evidence is written into the receipt, so it passes the same last gate as
    any other observation. It did not before this was the receipt's own field:
    `verify_action` returned the handler's raw output, and a provider that
    echoed a credential put it in the database. The verdict is read from the
    raw answer first, so scrubbing a transcript never changes what was
    observed about the world."""
    database, registry, gateway, verdict = runtime
    verdict["value"] = "leaky"
    task, _, action = _confirmed_action(database, registry)

    await execute_action(database, gateway, action, trace_id=TRACE)

    receipt = tasks.get_action(database, action.action_id).receipt
    assert receipt["ok"] is True
    assert SECRET not in json.dumps(receipt)
    redaction = [
        event
        for event in events.list_events(database)
        if event.type == "tool_tokens_redacted" and event.payload.get("stage") == "reconciliation"
    ]
    assert redaction and redaction[-1].payload["patterns"] == ["aws_access_key"]
    assert SECRET not in json.dumps([event.payload for event in events.list_events(database)])
    # An event recording that evidence was altered has to be findable from the
    # task it altered: the payload names a pattern, never a value, so the task
    # is the only handle a later reader has. Diagnosing `task_e1b96871`
    # (2026-07-31) meant scanning the whole table because these rows carried no
    # task_id, and four dropped calendar events were invisible from the task.
    assert redaction[-1].task_id == action.task_id


async def test_a_parked_action_verified_later_records_evidence_a_criterion_can_reach(runtime):
    """The graph's own write site. The tool ran in an earlier iteration and
    §5.1 forbids a receipt without evidence, so its payload is genuinely gone
    — `latest.reconciliation.<field>` is what a criterion has left, and it
    must resolve."""
    database, registry, gateway, verdict = runtime
    verdict["value"] = "pending"
    task, step, action = _confirmed_action(database, registry)
    await execute_action(database, gateway, action, trace_id=TRACE)
    assert tasks.get_action(database, action.action_id).receipt is None

    verdict["value"] = "completed"
    await run_iteration(
        database,
        FakeLLM(dimension=8),
        registry,
        gateway,
        task_id=task.task_id,
        context_settings=ContextSettings(),
        trace_id=TRACE,
    )

    receipt = tasks.get_action(database, action.action_id).receipt
    assert receipt["ok"] is True
    assert receipt["output"] is None
    assert _criterion(database, task.task_id, step.step_id, "latest.reconciliation.body.id")


# --------------------------------------------------------------------------
# What verification refuses to start
# --------------------------------------------------------------------------
#
# `verify_action` guards three preconditions before it reaches the provider,
# and none of them had a test: the suite executed the happy path only, so
# deleting the confirmation check outright left all 633 tests green. That check
# is the invariant-table row for confirmation, and this is the last gate before
# an external effect is treated as verified. Each test asserts the refusal
# *and* that no `reconciliation_started` event exists, because the guarantee is
# that nothing reached the provider — not merely that a ValueError came back.


def _reconciliation_started(database) -> list[object]:
    return [e for e in events.list_events(database) if e.type == "reconciliation_started"]


async def test_an_unconfirmed_always_confirm_action_is_refused_before_the_provider(runtime):
    """The confirmation gate. An action row with `requires_confirmation=True`
    and no `confirmed_at` must not verify, however it came to be dispatched."""
    database, registry, gateway, _ = runtime
    _, _, action = _confirmed_action(database, registry, confirm=False)

    with pytest.raises(ValueError, match="not confirmed"):
        await gateway.verify_action(action, trace_id=TRACE, session_id=None)

    assert _reconciliation_started(database) == []


async def test_an_auto_accepted_external_call_is_still_verified(runtime):
    """Verification runs on the provider evidence, not on whether the operator
    was prompted.  An auto-accepted action must still produce a reconciliation
    event and a receipt with provider evidence."""
    database, registry, gateway, _ = runtime
    task, step, action = _confirmed_action(database, registry, gated=False)

    await execute_action(database, gateway, action, trace_id=TRACE)

    receipt = tasks.get_action(database, action.action_id).receipt
    assert receipt["ok"] is True
    assert receipt["output"] == {"status_code": 201, "body": CREATED}
    assert receipt["reconciliation"]["body"]["status"] == "completed"
    assert _reconciliation_started(database)


async def test_an_action_without_its_durable_disclosure_is_refused(runtime):
    """The disclosure is what records that a human was told what would happen.
    Verifying without it would reconcile an effect nobody disclosed."""
    database, registry, gateway, _ = runtime
    _, _, action = _confirmed_action(database, registry, disclose=False)

    with pytest.raises(ValueError, match="no durable disclosure"):
        await gateway.verify_action(action, trace_id=TRACE, session_id=None)

    assert _reconciliation_started(database) == []


async def test_a_tool_with_no_verifier_cannot_be_reconciled(runtime):
    """`calculate` is a builtin with no verify handler. Reconciliation is only
    meaningful for a tool that can be asked what actually happened."""
    database, registry, gateway, _ = runtime
    task = tasks.create(
        database, goal="Add two numbers", budgets=AgentSettings().budget_snapshot(), trace_id=TRACE
    )
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Add", "tools": ["calculate"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=tasks.active_step(database, task.task_id).step_id,
        tool_id="calculate",
        arguments={"expression": "1 + 1"},
        idempotency_key="idem_calculate",
        trace_id=TRACE,
    )

    with pytest.raises(ValueError, match="not externally verifiable"):
        await gateway.verify_action(action, trace_id=TRACE, session_id=None)

    assert _reconciliation_started(database) == []


# --------------------------------------------------------------------------
# Receipts already on disk
# --------------------------------------------------------------------------


def _calendar_registry() -> ToolRegistry:
    registry = ToolRegistry(allowed_hosts={"calendar.example.test"})
    registry.register_dynamic(
        "gcal",
        ToolSpec(
            tool_id="mcp.gcal.create_event",
            description="Create a calendar event.",
            input_schema={"type": "object", "additionalProperties": False, "properties": {}},
            handler=lambda *_: None,
            verify=lambda *_: None,
            receipt_class="verifiable",
            side_effect_level="external",
            confirmation_policy="always",
            provider="Google Calendar",
            hosts=("calendar.example.test",),
            data_categories=("calendar event",),
            mcp_server_id="server_gcal",
            mcp_tool_name="create_event",
            memory_distillation="calendar_event",
        ),
    )
    return registry


def _completed_calendar_action(database, receipt):
    task = tasks.create(
        database, goal="Book the vet", budgets=AgentSettings().budget_snapshot(), trace_id=TRACE
    )
    tasks.transition(database, task.task_id, "planning", trace_id=TRACE)
    tasks.commit_plan(
        database,
        task.task_id,
        [{"description": "Book it", "tools": ["mcp.gcal.create_event"], "completion_criteria": []}],
        trace_id=TRACE,
    )
    step = tasks.active_step(database, task.task_id)
    action = tasks.dispatch_action(
        database,
        task_id=task.task_id,
        step_id=step.step_id,
        tool_id="mcp.gcal.create_event",
        arguments={},
        idempotency_key=f"idem_{receipt['ok']}_{len(str(receipt))}",
        trace_id=TRACE,
    )
    tasks.complete_action(database, action.action_id, receipt=receipt, ok=True, trace_id=TRACE)
    completion = [
        event
        for event in events.list_events(database)
        if event.type == "action_completed" and event.payload.get("action_id") == action.action_id
    ][-1]
    return action, completion


@pytest.mark.parametrize("generation", ["legacy", "current", "current_evidence_only"])
def test_a_calendar_event_still_projects_from_a_receipt_written_before_the_change(
    database, generation
):
    """Stored receipts keep the shape they were written with forever, so the
    projector reads every generation rather than the newest. The guarantee is
    the projection, not the traversal: the same event reaches memory from a
    receipt written before the change, one written after it, and one that has
    only the verifier's evidence because its action was parked and resolved on
    the graph path."""
    event = {
        "id": "evt_44",
        "summary": "Vet",
        "start": "2026-08-01T13:00:00Z",
        "end": "2026-08-01T14:00:00Z",
        "status": "confirmed",
    }
    payload = {"mcp_result": {"event": event}}
    evidence = {"mcp_result": {"event": event}}
    shapes = {
        "legacy": {"output": {"result": payload, "reconciliation": evidence}},
        "current": {"output": payload, "reconciliation": evidence},
        "current_evidence_only": {"output": None, "reconciliation": evidence},
    }
    receipt = {
        "error": None,
        "ok": True,
        "tool_id": "mcp.gcal.create_event",
        "truncated": False,
        **shapes[generation],
    }
    action, completion = _completed_calendar_action(database, receipt)

    result = distill_action(
        database,
        _calendar_registry(),
        settings=ArtifactMemorySettings(enabled=True),
        action_id=action.action_id,
        source_event_id=completion.event_id,
        trace_id=TRACE,
    )

    assert result.status == "written"
    stored = artifact_store.get_for_memory(database, result.memory_id)
    assert stored.metadata["provider_event_id"] == "evt_44"
    assert stored.metadata["summary"] == "Vet"
