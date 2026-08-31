"""Single-call tool admission, dispatch, execution, and denial."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from langgraph.types import interrupt

from harness.agent.execution import (
    argument_denial_details,
    deny_decision_or_revise,
    execute_action,
    fingerprint_count,
    prepare_write,
    record_edit_match_shadow,
    write_preconditions,
)
from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.agent.snapshot import MUTATING_PROJECT_TOOLS, SnapshotUnavailable, ensure_snapshot
from harness.store import tasks
from harness.temporal import relative_calendar_year_error
from harness.tools.code import MUTATING_FILE_TOOLS
from harness.tools.registry import ArgumentsInvalidError, ToolInputError


@node("tool_admission")
async def tool_admission(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert step is not None and decision is not None
    tool_id = decision["tool_id"]
    if tool_id not in step.tools:
        # Name the step's own tools. A denial that says only what was refused
        # leaves the model to guess again or give up, which is what
        # task_0a92419c did one decision later (2026-07-29).
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": "tool_not_allowed",
                "revisable": True,
                "details": {"allowed_tools": sorted(step.tools)},
            },
            "route": "deny",
        }
    try:
        spec, arguments = deps.gateway.prepare(
            tool_id, decision["arguments"], allowed_tools=set(step.tools)
        )
    except ArgumentsInvalidError as error:
        # Same reason the branch above names the step's tools: a denial that
        # states only what was refused leaves the identical call as the model's
        # only move, and three of those end the task.
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": str(error),
                "revisable": True,
                "details": argument_denial_details(deps.registry.get(tool_id), str(error)),
            },
            "route": "deny",
        }
    if spec.mcp_tool_name in {"create_event", "list_events", "update_event"}:
        temporal_error = relative_calendar_year_error(
            arguments,
            goals=[
                *(str(value.get("goal", "")) for value in state["prior_tasks"][-2:]),
                task.goal,
            ],
        )
        if temporal_error is not None:
            return {
                "denial": {"tool_id": tool_id, "reason": temporal_error, "revisable": False},
                "route": "deny",
            }
    if spec.side_effect_level != "none" and not write_preconditions(deps.database, task, step):
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": "gating_criterion_unmet",
                "revisable": False,
            },
            "route": "deny",
        }
    arg_hash = tasks.arguments_hash(arguments)
    repeats = fingerprint_count(
        deps.database,
        task.task_id,
        tool_id,
        arg_hash,
        ignored_arguments=spec.generated_id_params,
    )
    if spec.receipt_class == "fire_and_forget" and repeats:
        return {
            "denial": {
                "tool_id": tool_id,
                "reason": "fire_and_forget_retry_forbidden",
                "revisable": False,
            },
            "route": "deny",
        }
    return {
        "arguments": arguments,
        "arg_hash": arg_hash,
        "repeats": repeats,
        "route": "ok",
    }


@node("repeat_guard")
async def repeat_guard(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    decision = state["decision"]
    assert decision is not None
    spec = deps.registry.get(decision["tool_id"])
    assert spec is not None
    repeats = state["repeats"]
    if repeats >= 2:
        tasks.record_event(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            event_type="loop_detected",
            payload={
                "arguments_hash": state["arg_hash"],
                "repeat": repeats + 1,
                "tool_id": spec.tool_id,
            },
        )
    if repeats >= 3:
        current = tasks.get(deps.database, state["task_id"])
        if int(current.spent.get("revisions", 0)) < int(current.budgets["max_plan_revisions"]):
            return {"route": "revise"}
        return {"route": "fail", "fail_reason": "repeated action loop"}
    return {"route": "ok"}


def _project_preconditions(
    deps: IterationDeps, task: tasks.Task, tool_id: str, trace_id: str
) -> dict[str, Any] | None:
    """Everything a project task owes before it may change its tree.

    Two checks, and they end differently on purpose.

    The command budget is a *denial*: revisable, because there is a legal move
    left — complete the step on the evidence gathered, or revise toward a route
    needing fewer commands. It counts this task's own action rows rather than
    session history, which is the distinction the chat origination cap got
    wrong.

    A missing snapshot **fails the task** (§5.1 contract 1). There is no legal
    alternative to offer: without a branch and a base commit the work would be
    unreviewable and unrevertible, and an unrevertible edit is worse than a
    task that did not run.
    """
    if tool_id == "run_command" and deps.code_settings is not None:
        spent = tasks.tool_action_count(deps.database, task.task_id, tool_id)
        if spent >= deps.code_settings.max_commands_per_task:
            return {
                "denial": {
                    "tool_id": tool_id,
                    "reason": "command_budget_exhausted",
                    "revisable": True,
                },
                "route": "deny",
            }
    if task.project_id is None or tool_id not in MUTATING_PROJECT_TOOLS:
        return None
    try:
        ensure_snapshot(deps.database, task, trace_id=trace_id)
    except SnapshotUnavailable as error:
        return {"route": "fail", "fail_reason": f"snapshot unavailable: {error}"}
    return None


def _prepare_file_mutation(
    deps: IterationDeps,
    state: IterationState,
    task: tasks.Task,
    tool_id: str,
    arguments: dict[str, Any],
) -> tuple[tuple[str | None, dict[str, Any] | None, bool], dict[str, Any] | None]:
    """Capture prior state and intent for a write or an edit, or deny.

    The two failure kinds are deliberately different. A named input fault is
    *revisable* -- `edit_no_match` means "quote more lines", not "this tool is
    broken" -- and it also records what a relaxed matcher would have done, so
    the exact-match decision is settled from evidence. A policy denial is not
    revisable: rewording will not make the path legal.
    """
    try:
        return prepare_write(deps.database, deps.gateway, task, arguments, tool_id), None
    except ToolInputError as error:
        record_edit_match_shadow(
            deps.database,
            task=task,
            arguments=arguments,
            gateway=deps.gateway,
            reason=error.reason,
            trace_id=state["trace_id"],
        )
        return (None, None, False), {
            "denial": {
                "tool_id": tool_id,
                "reason": f"invalid_input:{error.reason}",
                "revisable": True,
            },
            "route": "deny",
        }
    except (ArgumentsInvalidError, OSError) as error:
        return (None, None, False), {
            "denial": {
                "tool_id": tool_id,
                "reason": str(error) or "write_policy_denied",
                "revisable": False,
            },
            "route": "deny",
        }


@node("prepare_dispatch")
async def prepare_dispatch(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert decision is not None
    spec = deps.registry.get(decision["tool_id"])
    assert step is not None and spec is not None
    tool_id = spec.tool_id
    arguments = state["arguments"]
    intent_hash = None
    prior_state = None
    requires_confirmation = False
    blocked = _project_preconditions(deps, task, tool_id, state["trace_id"])
    if blocked is not None:
        return blocked
    if tool_id in MUTATING_FILE_TOOLS:
        prepared, denial = _prepare_file_mutation(deps, state, task, tool_id, arguments)
        if denial is not None:
            return denial
        intent_hash, prior_state, requires_confirmation = prepared
    # fire_and_forget sends cannot be verified or retried — the human
    # is the only check.  Every other external call is disclosed before
    # the network, egress-gated, and reconciled after, so it auto-accepts.
    # (operator direction 2026-08-27, DECISIONS.md)
    if spec.receipt_class == "fire_and_forget":
        requires_confirmation = True
    external_disclosure = None
    if spec.side_effect_level == "external":
        host = spec.hosts[0]
        if tool_id == "web_fetch":
            host = urlsplit(arguments["url"]).hostname or ""
            if host not in spec.hosts:
                return {
                    "denial": {
                        "tool_id": tool_id,
                        "reason": "host_not_allowed",
                        "revisable": True,
                    },
                    "route": "deny",
                }
        external_disclosure = spec.disclosure(
            host=host,
            opt_in_source=("confirmation" if requires_confirmation else "config:egress.enabled"),
        )
    current_plan = tasks.get_plan(deps.database, task.plan_id or "")
    if current_plan is None:
        raise ValueError("task has no committed plan")
    attempt = tasks.action_attempt(deps.database, task.task_id, step.step_id)
    key = f"{task.task_id}:{current_plan.version}:{step.seq}:{attempt}"
    try:
        arguments = deps.registry.bind_idempotency_arguments(tool_id, arguments, key)
    except ArgumentsInvalidError as error:
        return {
            "denial": {"tool_id": tool_id, "reason": str(error), "revisable": False},
            "route": "deny",
        }
    return {
        "arguments": arguments,
        "intent_hash": intent_hash,
        "prior_state": prior_state,
        "requires_confirmation": requires_confirmation,
        "external_disclosure": external_disclosure,
        "idempotency_key": key,
        "route": "ok",
    }


@node("dispatch_action")
async def dispatch_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    decision = state["decision"]
    assert decision is not None
    spec = deps.registry.get(decision["tool_id"])
    assert step is not None and spec is not None
    try:
        action = tasks.dispatch_action(
            deps.database,
            task_id=task.task_id,
            step_id=step.step_id,
            tool_id=spec.tool_id,
            arguments=state["arguments"],
            idempotency_key=state["idempotency_key"],
            trace_id=state["trace_id"],
            intent_hash=state["intent_hash"],
            prior_state=state["prior_state"],
            requires_confirmation=state["requires_confirmation"],
            prior_state_loader=(
                (
                    lambda: prepare_write(
                        deps.database, deps.gateway, task, state["arguments"], spec.tool_id
                    )[1:]
                )
                if spec.tool_id in MUTATING_FILE_TOOLS
                else None
            ),
            external_disclosure=state["external_disclosure"],
            standing_grant=deps.gateway.standing_grant,
        )
    except (ArgumentsInvalidError, OSError) as error:
        return {
            "denial": {
                "tool_id": spec.tool_id,
                "reason": str(error) or "write_policy_denied",
                "revisable": False,
            },
            "route": "deny",
        }
    if action.status != "pending":
        route = "replay"
    elif action.requires_confirmation:
        resumed = interrupt(
            {
                "action_id": action.action_id,
                "tool_id": action.tool_id,
                "disclosure": state["external_disclosure"],
            }
        )
        if not isinstance(resumed, dict) or resumed.get("action_id") != action.action_id:
            raise ValueError("graph resume does not match the interrupted action")
        action = tasks.get_action(deps.database, action.action_id)
        current = tasks.get(deps.database, task.task_id)
        if (
            action.status != "pending"
            or action.confirmed_at is None
            or current.status != "running"
            or current.pending_action_id != action.action_id
        ):
            raise ValueError("interrupted action was not durably confirmed")
        route = "ok"
    else:
        route = "ok"
    return {"action": action, "route": route}


@node("execute_dispatched_action")
async def execute_dispatched_action(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    action = state["action"]
    step = state["active_step"]
    assert action is not None and step is not None
    spec = deps.registry.get(action.tool_id)
    assert spec is not None
    await execute_action(
        deps.database,
        deps.gateway,
        action,
        trace_id=state["trace_id"],
        llm=deps.llm,
        ingest_settings=deps.ingest_settings,
        working_memory_settings=deps.working_memory_settings,
    )
    return {"route": "ok"}


@node("deny_tool_decision")
async def deny_tool_decision(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    denial = state["denial"]
    assert denial is not None
    if denial["revisable"]:
        await deny_decision_or_revise(
            deps.database,
            deps.llm,
            deps.registry,
            state["task"],
            trace_id=state["trace_id"],
            tool_id=denial["tool_id"],
            reason=denial["reason"],
            details=denial.get("details"),
            context_settings=deps.context_settings,
            retrieved_memories=state["retrieved_memories"],
            prior_tasks=state["prior_tasks"],
        )
    else:
        tasks.deny_decision(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            tool_id=denial["tool_id"],
            reason=denial["reason"],
            details=denial.get("details"),
        )
    return {"route": "ok"}
