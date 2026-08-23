"""External-action reconciliation: parked actions verified against the provider."""

from __future__ import annotations

from typing import Any

from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.store import tasks
from harness.tools.receipts import receipt_envelope


@node("load_pending_action")
async def load_pending_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    action = tasks.get_action(deps.database, task.pending_action_id or "")
    spec = deps.registry.get(action.tool_id)
    if (
        task.status == "waiting_for_external_condition"
        and spec is not None
        and spec.receipt_class == "verifiable"
        and spec.side_effect_level == "external"
    ):
        route = "verify_external"
    else:
        route = "end"
    return {"action": action, "route": route}


@node("verify_external_action")
async def verify_external_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    try:
        reconciliation = await deps.gateway.verify_action(
            state["action"],
            trace_id=state["trace_id"],
            session_id=state["task"].session_id,
        )
    except Exception:
        return {"route": "verify_unavailable"}
    return {
        "reconciliation": reconciliation,
        "route": "pending" if reconciliation["verdict"] == "pending" else "resolved",
    }


@node("record_external_verdict")
async def record_external_verdict(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    reconciliation = state["reconciliation"]
    assert reconciliation is not None
    action = state["action"]
    assert action is not None
    spec = deps.registry.get(action.tool_id)
    assert spec is not None
    ok = reconciliation["verdict"] == "completed"
    # `output` is empty here on either verdict, and that is not the loss it
    # looks like: this node resolves an action parked in an earlier iteration,
    # and BUILD_SPEC_PHASE4 §5.1 writes a receipt only together with
    # reconciliation evidence — so the call's own payload was never persisted
    # and no longer exists to record. A criterion on a parked-then-verified
    # mutation addresses `latest.ok` or `latest.reconciliation.<field>`.
    tasks.complete_action(
        deps.database,
        action.action_id,
        receipt=receipt_envelope(
            tool_id=action.tool_id,
            ok=ok,
            error=None if ok else "effect_not_observed",
            reconciliation=reconciliation["evidence"],
        ),
        ok=ok,
        trace_id=state["trace_id"],
        distill_action=(spec.memory_distillation is not None),
    )
    return {"route": "ok"}
