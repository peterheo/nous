"""Decision instruction assembly, the structured decide call, and its dispatch routing."""

from __future__ import annotations

from typing import Any

from harness.agent import plan, validators
from harness.agent.context import assemble_agent_context, select_observations
from harness.agent.execution import active_step_hint, build_decision_instruction, evaluate_criteria
from harness.agent.nodes.state import IterationDeps, IterationState, node
from harness.agent.schema import (
    DECISION_SCHEMA,
    DECISION_SCHEMA_NAME,
    SchemaValueError,
    decision_repair_guidance,
    validate_decision_document,
)
from harness.llm.client import StructuredOutputError, TruncatedOutputError
from harness.store import events, tasks
from harness.store.db import Database
from harness.tools.code import MUTATING_FILE_TOOLS
from harness.tools.observation import redact_observation


def _step_tool_dispatch_limit(task: tasks.Task) -> int:
    """Budgets are snapshotted per task, so tasks created before this existed
    have no entry. Fall back to the shipped default rather than to no limit."""
    return int(task.budgets.get("max_step_tool_dispatches", 6))


def _callable_step_tools(
    database: Database, task: tasks.Task, step: tasks.PlanStep | None
) -> list[str]:
    """The step's tools, minus any it has already re-decided to its limit.

    Narrowing only — `tools/gateway.py` still enforces the full step allowlist,
    so this can withdraw authority and never grant it. Withdrawing one tool
    rather than blocking the step is the point: a search step that has searched
    six times still has its fetch fallback, which is the move it should have
    made. When nothing is left, the decision gate below requires complete_step
    or revise_plan.
    """
    if step is None:
        return []
    limit = _step_tool_dispatch_limit(task)
    counted = tasks.step_tool_dispatches(database, task.task_id, step.step_id)
    return [tool_id for tool_id in step.tools if counted.get(tool_id, 0) < limit]


def _repetition_already_recorded(
    database: Database, task_id: str, step_id: str, tool_id: str
) -> bool:
    return any(
        event.task_id == task_id
        and event.payload.get("reason") == "step_tool_repetition"
        and event.payload.get("step_id") == step_id
        and event.payload.get("tool_id") == tool_id
        for event in events.list_by_types(database, ("loop_detected",))
    )


def _withdrawn_tools(state: IterationState, candidate: dict[str, Any]) -> list[str]:
    """Tools of this step that it may no longer re-decide.

    Strictly the step's own tools minus what is still callable. A tool the step
    never had is not withdrawn — it is disallowed, which is a different verdict
    reached through `action_denied` with its strike and its audit event, and
    intercepting it here would silently replace one refusal with another.
    """
    step = state.get("active_step")
    if step is None:
        return []
    withdrawn = set(step.tools) - set(state.get("callable_tools") or [])
    named = (
        [candidate["tool_id"]]
        if candidate.get("tool_id")
        else [call["tool_id"] for call in (candidate.get("calls") or []) if call.get("tool_id")]
    )
    return [tool_id for tool_id in named if tool_id in withdrawn]


@node("prepare_decision")
async def prepare_decision(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    task = state["task"]
    step = state["active_step"]
    steps = state["steps"]
    all_steps_complete = bool(steps) and all(
        value.status in {"completed", "skipped"} for value in steps
    )
    criteria = None
    # The lineage-aware test, matching `refuse_completion` below and the
    # scoping `evaluate_criteria` uses. The literal `action.step_id ==
    # step.step_id` it replaces disagreed with both after a revision, so a step
    # whose criteria were already satisfied was presented as not ready.
    has_observation = step is not None and validators.has_step_observation(
        deps.database, task_id=state["task_id"], step_id=step.step_id
    )
    if step is not None and has_observation:
        criteria = evaluate_criteria(
            deps.database, state["task_id"], step, deps.gateway.workspace, deps.gateway.registry
        )
    active_step_ready = step is not None and has_observation and not criteria[0]
    callable_tools = _callable_step_tools(deps.database, task, step)
    # Recorded here rather than at dispatch: `call_tool` and `call_tools` settle
    # through different nodes, and an emission on only one of them would report
    # single calls and miss batched ones. Guarded so a withdrawal that persists
    # across iterations is stated once, not every iteration — these events feed
    # the observation window, and filling it with repeats is the fault two
    # commits ago.
    if step is not None:
        for tool_id in step.tools:
            if tool_id in callable_tools or _repetition_already_recorded(
                deps.database, state["task_id"], step.step_id, tool_id
            ):
                continue
            tasks.record_event(
                deps.database,
                state["task_id"],
                trace_id=state["trace_id"],
                event_type="loop_detected",
                payload={
                    "reason": "step_tool_repetition",
                    "tool_id": tool_id,
                    "step_id": step.step_id,
                    "dispatches": _step_tool_dispatch_limit(task),
                },
            )
    instruction = build_decision_instruction(
        all_steps_complete=all_steps_complete,
        active_step_ready=active_step_ready,
        parallel_tool_ids=[
            tool_id
            for tool_id in callable_tools
            if (
                deps.registry.get(tool_id) is not None and deps.registry.get(tool_id).parallel_safe  # type: ignore[union-attr]
            )
        ],
    )
    if step is None or not steps:
        observations = state["recent_context"]
    else:
        active_step_ids = frozenset(tasks.equivalent_step_ids(deps.database, step.step_id))
        observations = select_observations(state["recent_context"], active_step_ids=active_step_ids)
    allowed_tools = set(plan.allowed_tool_ids(deps.registry, task.goal, project_id=task.project_id))
    # The plan-wide union, not the active step's, so a later step's tool is
    # still described before it becomes active and the system block stays
    # stable across step transitions — that stability is where the
    # prefix-cache saving comes from.
    plan_tools = {tool_id for plan_step in steps for tool_id in plan_step.tools}
    if plan_tools:
        capability_catalog = deps.registry.capability_catalog(
            allowed_tools=allowed_tools, scope=plan_tools
        )
        unlisted_capability_ids = [
            tool_id for tool_id in deps.registry.tool_ids() if tool_id not in plan_tools
        ]
    else:
        # A plan that calls nothing is a reporting or capability-question
        # plan (BUILD_SPEC_PHASE3.md §6.2, 2026-07-15 amendment) — protect it
        # with the full catalog, which costs nothing because such tasks are
        # short.
        capability_catalog = deps.registry.capability_catalog(allowed_tools=allowed_tools)
        unlisted_capability_ids = None
    messages = assemble_agent_context(
        settings=deps.context_settings,
        task=task,
        steps=steps,
        tool_schemas=deps.registry.schemas(callable_tools),
        capability_catalog=capability_catalog,
        unlisted_capability_ids=unlisted_capability_ids,
        core_memory=state["core_memory"],
        retrieved_memories=state["retrieved_memories"],
        prior_tasks=state["prior_tasks"],
        observations=observations,
        instruction=instruction,
        working_memory=state.get("working_memory"),
    )
    return {
        "all_steps_complete": all_steps_complete,
        "active_step_ready": active_step_ready,
        "callable_tools": callable_tools,
        "criteria": criteria,
        "messages": messages,
        "route": "ok",
    }


def _illegal_for_state(state: IterationState, candidate: dict[str, Any]) -> str | None:
    """Decisions the schema permits but this iteration's state does not.

    Each returns the identifier `decision_repair_guidance` renders, so every
    rejection reaches the model as the move it should make instead.
    """
    decision = candidate["decision"]
    if state["all_steps_complete"]:
        if decision == "complete_step":
            return "all_steps_complete_requires_finish"
        if decision not in {"finish", "revise_plan"}:
            return "all_steps_complete_requires_finish_or_revise"
    if state["active_step_ready"] and decision == "finish":
        return "active_step_satisfied_requires_complete_step"
    # A tool this step has already re-decided to its limit is withdrawn for the
    # rest of the step; rewording its arguments does not bring it back.
    if _withdrawn_tools(state, candidate):
        return (
            "step_tool_repeated"
            if state.get("callable_tools")
            else "step_tools_spent_requires_complete_or_revise"
        )
    return None


@node("decide")
async def decide(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    # A stable identifier throughout: the event records it, and the retry prompt
    # renders it through `decision_repair_guidance` so the model is told what to
    # do differently rather than handed the identifier itself.
    invalid_reason = "decision_schema_mismatch"
    decision_tokens = int(state["task"].budgets["max_output_tokens_decision"])
    if state["all_steps_complete"]:
        decision_tokens = int(
            state["task"].budgets.get("max_output_tokens_finish", decision_tokens)
        )
    elif set(state["callable_tools"]) & MUTATING_FILE_TOOLS:
        decision_tokens = max(
            decision_tokens,
            int(state["task"].budgets.get("max_output_tokens_mutation", decision_tokens)),
        )
    for attempt in range(2):
        call_messages = state["messages"]
        if attempt:
            call_messages = [
                *state["messages"],
                {
                    "role": "user",
                    "content": (
                        "Your previous decision was rejected: "
                        f"{decision_repair_guidance(invalid_reason)}. "
                        "Return one corrected object matching the same decision schema."
                    ),
                },
            ]
        try:
            raw = await deps.llm.chat_structured(
                call_messages,
                schema_name=DECISION_SCHEMA_NAME,
                schema=DECISION_SCHEMA,
                max_output_tokens=decision_tokens,
                project_context=state["task"].project_id is not None,
            )
            candidate = validate_decision_document(raw)
            illegal = _illegal_for_state(state, candidate)
            if illegal is not None:
                raise SchemaValueError(illegal)
            return {
                "decision": candidate,
                "invalid_reason": invalid_reason,
                "route": "decided",
            }
        except TruncatedOutputError:
            invalid_reason = "output_truncated"
        except StructuredOutputError:
            invalid_reason = "invalid_json"
        except SchemaValueError as error:
            invalid_reason = str(error)
    return {"decision": None, "invalid_reason": invalid_reason, "route": "invalid"}


@node("record_decision_failure")
async def record_decision_failure(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    tasks.record_strike(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        event_type="invalid_decision_output",
        payload={
            "reason": state["invalid_reason"],
            # The repair text the model was actually given. Diagnosing a strike
            # means reading what it was told, not just what it did wrong.
            "guidance": decision_repair_guidance(state["invalid_reason"]),
            "schema": DECISION_SCHEMA_NAME,
        },
    )
    return {"route": "ok"}


@node("dispatch_decision")
async def dispatch_decision(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    decision = state["decision"]
    assert decision is not None
    kind = decision["decision"]
    step = state["active_step"]
    note = decision.get("note")
    if (
        note
        and isinstance(note, str)
        and deps.working_memory_settings
        and deps.working_memory_settings.enabled
    ):
        from harness.memory.working import capture_agent_note
        from harness.store import jobs

        try:
            await capture_agent_note(
                deps.database,
                task_id=state["task_id"],
                session_id=state["task"].session_id,
                step_id=step.step_id if step else None,
                note=note,
                settings=deps.working_memory_settings,
                enqueue_embed=lambda kind, payload: jobs.enqueue(
                    deps.database, kind=kind, payload=payload
                ),
            )
        except Exception:
            tasks.record_event(
                deps.database,
                state["task_id"],
                trace_id=state["trace_id"],
                event_type="working_memory_note_failed",
                payload={},
            )
    directed_elsewhere = step is None or (
        decision.get("step_id") and decision["step_id"] != step.step_id
    )
    if kind in {"call_tool", "call_tools"}:
        route = "deny_step_not_active" if directed_elsewhere else kind
    elif kind == "complete_step":
        route = "refuse_complete_step" if directed_elsewhere else "complete_step"
    elif kind == "revise_plan":
        route = "revise_plan"
        # Audit-only: F2 exists to learn *why* the model asks to revise a step
        # that is already mechanically complete, ahead of any behavioral fix
        # (DECISIONS.md 2026-09-23). `active_step_ready` rides along because
        # `prepare_decision` already computed it into `state` this iteration —
        # recording it here costs no new evaluation.
        #
        # `decision` is the model's raw structured decision, the same class of
        # untrusted prose `plan_proposed` carries — redacted for the same
        # reason and scoped the same way (see the comment there).
        redacted_decision, redaction_count, _ = redact_observation(decision)
        tasks.record_event(
            deps.database,
            state["task_id"],
            trace_id=state["trace_id"],
            event_type="revise_plan_requested",
            payload={
                "step_id": step.step_id if step is not None else None,
                "decision": redacted_decision,
                "active_step_ready": state["active_step_ready"],
                **({"redactions": redaction_count} if redaction_count else {}),
            },
        )
    elif kind == "ask_user":
        route = "ask_user"
    elif kind == "finish":
        incomplete = [
            value for value in state["steps"] if value.status not in {"completed", "skipped"}
        ]
        route = "refuse_finish" if not state["steps"] or incomplete else "finish"
    else:
        route = "fail"
    update: dict[str, Any] = {"route": route}
    if route == "fail":
        update["fail_reason"] = decision["message"]
    return update


@node("deny_step_not_active")
async def deny_step_not_active(state: IterationState, deps: IterationDeps) -> dict[str, Any]:
    assert state["decision"] is not None
    decision = state["decision"]
    tool_id = (
        decision["tool_id"]
        if decision["decision"] == "call_tool"
        else decision["calls"][0]["tool_id"]
    )
    tasks.deny_decision(
        deps.database,
        state["task_id"],
        trace_id=state["trace_id"],
        tool_id=tool_id,
        reason="step_not_active",
        details=active_step_hint(state["active_step"]),
    )
    return {"route": "ok"}
