"""One bounded plan/act/observe iteration for a durable task."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from harness.agent import plan, validators
from harness.agent.context import assemble_agent_context
from harness.agent.memory import retrieve_for_task
from harness.agent.schema import (
    DECISION_SCHEMA,
    DECISION_SCHEMA_NAME,
    SchemaValueError,
    validate_decision_document,
)
from harness.config import ContextSettings, IngestSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.ids import new_id
from harness.llm.client import LLMProvider, StructuredOutputError, TruncatedOutputError
from harness.store import core, events, jobs, sessions, tasks
from harness.store.db import Database
from harness.temporal import relative_calendar_year_error
from harness.tools.gateway import ToolGateway, ToolResult
from harness.tools.registry import ArgumentsInvalidError, ToolRegistry


def build_decision_instruction(
    *,
    all_steps_complete: bool,
    active_step_ready: bool,
) -> str:
    """Return the exact agent-loop instruction independently of execution."""
    if all_steps_complete:
        return (
            "All plan steps are complete. Return finish with result set to the exact complete "
            "answer that should be shown to the user. Directly answer the original goal and "
            "include every requested deliverable, such as the actual advice, draft, explanation, "
            "or facts. Do not describe the plan or say what you provided, prepared, or completed. "
            "The decision wrapper is internal and is never user-facing. If the observations are "
            "insufficient, stale, or contradictory, return revise_plan instead of fail. Do not "
            "return complete_step or call another tool."
        )
    if active_step_ready:
        return (
            "The active step's completion criteria are mechanically satisfied by durable "
            "evidence. Check whether the observation is semantically sufficient for the user's "
            "actual goal. If it is sufficient, return complete_step. If it is missing requested "
            "facts, stale, or contradictory, call an allowed tool with better arguments or return "
            "revise_plan. Do not return finish or repeat an identical tool call."
        )
    return "Choose exactly one next decision for the active plan step."


def _active_step_hint(step: tasks.PlanStep | None) -> dict[str, Any]:
    """Name the step a misdirected decision should have addressed.

    A bare ``step_not_active`` reason gives the model nothing to act on: the
    next iteration assembles an identical prompt, so it repeats the same
    misdirected decision until ``max_consecutive_failures`` kills the task.
    This happens after a plan revision renumbers steps and the model keeps
    addressing an id from the superseded plan. The payload reaches the model
    through ``tasks.recent_observations``.
    """
    if step is None:
        return {}
    return {
        "active_step_id": step.step_id,
        "active_step_seq": step.seq,
        "active_step_description": step.description[:120],
        "guidance": (
            f'The active step is "{step.step_id}" (seq {step.seq}). Address decisions to that '
            "step_id. The step_id you sent is not active, which happens when a plan revision "
            "replaces the steps of the plan you were reading."
        ),
    }


def _receipt(result: ToolResult) -> dict[str, Any]:
    return {
        "error": result.error,
        "ok": result.ok,
        "output": result.output,
        "tool_id": result.tool_id,
        "truncated": result.truncated,
    }


def _budget_failure(database: Database, task: tasks.Task, *, trace_id: str) -> bool:
    reason = None
    if tasks.is_past_deadline(task):
        tasks.write_checkpoint(database, task.task_id, reason="read_interval", trace_id=trace_id)
        tasks.force_expire(
            database,
            task.task_id,
            trace_id=trace_id,
            result=tasks.partial_result(database, task.task_id, "deadline exceeded"),
        )
        return True
    for spent_key, budget_key in (
        ("steps", "max_steps"),
        ("tool_calls", "max_tool_calls"),
        ("consecutive_failures", "max_consecutive_failures"),
        ("revisions", "max_plan_revisions"),
    ):
        # Revisions are exhausted only when another revision is requested;
        # reaching the configured count does not prevent finishing the task.
        if spent_key == "revisions":
            continue
        if int(task.spent.get(spent_key, 0)) >= int(task.budgets[budget_key]):
            reason = budget_key
            break
    if reason is None:
        return False
    tasks.write_checkpoint(database, task.task_id, reason="read_interval", trace_id=trace_id)
    tasks.record_event(
        database,
        task.task_id,
        trace_id=trace_id,
        event_type="budget_exhausted",
        payload={"budget": reason},
    )
    current = tasks.get(database, task.task_id)
    tasks.transition(
        database,
        task.task_id,
        "failed",
        trace_id=trace_id,
        expected_version=current.version,
        result=tasks.partial_result(database, task.task_id, f"budget exhausted: {reason}"),
    )
    return True


def _criteria(
    database: Database,
    task_id: str,
    step: tasks.PlanStep,
    workspace: Path,
) -> tuple[list[dict[str, Any]], list[int]]:
    failures: list[dict[str, Any]] = []
    claims: list[int] = []
    for index, criterion in enumerate(step.completion_criteria):
        verification = criterion["verification"]
        if verification == "asserted":
            claims.append(index)
            continue
        if verification == "deterministic":
            result = validators.evaluate(
                database,
                task_id=task_id,
                workspace=workspace,
                validator=criterion["validator"],
                step_id=step.step_id,
            )
        else:
            result = validators.evaluate_observational(
                database,
                task_id=task_id,
                evidence=criterion["evidence"],
                step_id=step.step_id,
            )
        if not result.passed:
            failures.append({"criterion": criterion["text"], "detail": result.detail})
    return failures, claims


def _write_preconditions(database: Database, task: tasks.Task, step: tasks.PlanStep) -> bool:
    """Only completed, verifiably gated upstream steps may feed a side effect.

    A step reaches "completed" through exactly one path — the complete_step
    branch below, which refuses while any criterion fails — so the gate has
    already run on every earlier step, with its verdict recorded. Re-running
    those validators before every side-effecting action re-derived a decision
    already made, at O(steps²) validator executions per task.
    """
    for earlier in tasks.get_steps(database, task.plan_id):
        if earlier.seq >= step.seq:
            continue
        if earlier.status not in {"completed", "skipped"}:
            return False
    return True


async def _execute_action(
    database: Database,
    gateway: ToolGateway,
    action: tasks.Action,
    *,
    trace_id: str,
    llm: LLMProvider | None = None,
    ingest_settings: IngestSettings | None = None,
) -> None:
    task = tasks.get(database, action.task_id)
    if action.tool_id == "write_file":
        target = gateway.workspace / action.arguments["path"]
        prior = action.prior_state or {"exists": False}
        changed = False
        if prior.get("exists"):
            try:
                changed = not target.is_file() or tasks.content_hash(
                    target.read_bytes()
                ) != prior.get("sha256")
            except OSError:
                changed = True
        else:
            changed = target.exists()
        if changed:
            tasks.complete_action(
                database,
                action.action_id,
                receipt={
                    "error": "target_changed_since_dispatch",
                    "ok": False,
                    "output": None,
                    "tool_id": action.tool_id,
                    "truncated": False,
                },
                ok=False,
                trace_id=trace_id,
            )
            return
    result = await gateway.execute(
        action.tool_id,
        action.arguments,
        allowed_tools={action.tool_id},
        trace_id=trace_id,
        session_id=task.session_id,
        action_id=action.action_id,
        task_id=action.task_id,
        idempotency_key=action.idempotency_key,
    )
    spec = gateway.registry.get(action.tool_id)
    if (
        result.ok
        and spec is not None
        and spec.receipt_class == "verifiable"
        and spec.side_effect_level == "external"
        and spec.confirmation_policy == "always"
    ):
        try:
            reconciliation = await gateway.verify_action(
                action, trace_id=trace_id, session_id=task.session_id
            )
        except Exception:
            tasks.park_for_reconciliation(database, action.action_id, trace_id=trace_id)
            return
        if reconciliation["verdict"] == "pending":
            tasks.park_for_reconciliation(database, action.action_id, trace_id=trace_id)
            return
        if reconciliation["verdict"] == "completed":
            result = ToolResult(
                ok=True,
                tool_id=action.tool_id,
                output={"result": result.output, "reconciliation": reconciliation["evidence"]},
                truncated=result.truncated,
            )
        else:
            result = ToolResult(
                ok=False,
                tool_id=action.tool_id,
                output={"reconciliation": reconciliation["evidence"]},
                error="effect_not_observed",
            )
    completed_action = tasks.complete_action(
        database,
        action.action_id,
        receipt=_receipt(result),
        ok=result.ok,
        trace_id=trace_id,
        side_effect=(spec is not None and spec.side_effect_level != "none"),
        distill_action=(spec is not None and spec.memory_distillation is not None),
    )
    if result.ok and llm is not None and ingest_settings is not None and ingest_settings.enabled:
        from harness.ingest import pipeline as ingest_pipeline

        if ingest_pipeline.is_source_action(database, completed_action):
            try:
                await ingest_pipeline.run_for_action(
                    database,
                    llm,
                    action_id=completed_action.action_id,
                    settings=ingest_settings,
                    trace_id=trace_id,
                )
            except Exception:
                tasks.record_event(
                    database,
                    action.task_id,
                    trace_id=trace_id,
                    event_type="ingest_failed",
                    payload={"action_id": action.action_id, "reason": "pipeline_error"},
                )
    actions = [value for value in tasks.list_actions(database, action.task_id) if value.receipt]
    if len(actions) >= 2 and actions[-1].receipt == actions[-2].receipt:
        repeat = 2
        for previous in reversed(actions[:-2]):
            if previous.receipt != actions[-1].receipt:
                break
            repeat += 1
        tasks.record_event(
            database,
            action.task_id,
            trace_id=trace_id,
            event_type="loop_detected",
            payload={"reason": "identical_observation", "repeat": repeat},
        )


def _prepare_write(
    database: Database,
    gateway: ToolGateway,
    task: tasks.Task,
    arguments: dict[str, Any],
) -> tuple[str, dict[str, Any], bool]:
    content = arguments["content"]
    encoded = content.encode("utf-8")
    cap = int(task.budgets["write_file_max_bytes"])
    if len(encoded) > cap:
        raise ArgumentsInvalidError("content_too_large")
    target = gateway.workspace / arguments["path"]
    prior: dict[str, Any] = {"exists": target.exists()}
    requires_confirmation = target.exists()
    if target.exists():
        if not target.is_file() or target.is_symlink():
            raise ArgumentsInvalidError("path_denied")
        prior_bytes = target.read_bytes()
        if len(prior_bytes) > cap:
            raise ArgumentsInvalidError("prior_state_too_large")
        prior["sha256"] = tasks.content_hash(prior_bytes)
        try:
            prior["content"] = prior_bytes.decode("utf-8")
            prior["content_encoding"] = "utf-8"
        except UnicodeDecodeError:
            prior["content"] = base64.b64encode(prior_bytes).decode("ascii")
            prior["content_encoding"] = "base64"
    return tasks.content_hash(encoded), prior, requires_confirmation


def _fingerprint_count(
    database: Database,
    task_id: str,
    tool_id: str,
    arg_hash: str,
    *,
    ignored_arguments: tuple[str, ...] = (),
) -> int:
    count = 0
    for action in tasks.list_actions(database, task_id):
        if action.tool_id != tool_id:
            continue
        fingerprint = action.arguments_hash
        if ignored_arguments:
            model_arguments = dict(action.arguments)
            for name in ignored_arguments:
                model_arguments.pop(name, None)
            fingerprint = tasks.arguments_hash(model_arguments)
        count += fingerprint == arg_hash
    return count


_POLICY_DENIAL_REASONS = frozenset({"host_not_allowed", "tool_not_allowed"})


async def _deny_decision_or_revise(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    task: tasks.Task,
    *,
    trace_id: str,
    tool_id: str,
    reason: str,
    context_settings: ContextSettings,
    retrieved_memories: list[ContextItem] | None,
    prior_tasks: list[dict[str, object]] | None,
) -> None:
    """Record the denial, then revise the plan when the denial is pure policy.

    `tool_not_allowed` and `host_not_allowed` are deterministic: retrying the
    same call can never succeed, so striking toward max_consecutive_failures
    teaches the model nothing (DECISIONS.md 2026-07-24). The first strike is
    left alone — the model may still self-correct with a legal tool inside the
    step — but a policy denial that lands at two consecutive failures replans
    with the denial named, one strike before the streak turns fatal. Once the
    revision budget is exhausted the denial stands as an ordinary strike.
    """
    current = tasks.deny_decision(
        database, task.task_id, trace_id=trace_id, tool_id=tool_id, reason=reason
    )
    if reason not in _POLICY_DENIAL_REASONS:
        return
    if int(current.spent.get("consecutive_failures", 0)) < 2:
        return
    if int(current.spent.get("revisions", 0)) >= int(current.budgets["max_plan_revisions"]):
        return
    await plan.produce(
        database,
        llm,
        registry,
        task_id=task.task_id,
        context_settings=context_settings,
        trace_id=trace_id,
        revision=True,
        retrieved_memories=retrieved_memories,
        prior_tasks=prior_tasks,
        denial={"reason": reason, "tool_id": tool_id},
    )


async def _call_tool(
    database: Database,
    registry: ToolRegistry,
    gateway: ToolGateway,
    task: tasks.Task,
    step: tasks.PlanStep,
    decision: dict[str, Any],
    *,
    trace_id: str,
    llm: LLMProvider,
    context_settings: ContextSettings,
    retrieved_memories: list[ContextItem] | None = None,
    prior_tasks: list[dict[str, object]] | None = None,
    ingest_settings: IngestSettings | None = None,
) -> None:
    tool_id = decision["tool_id"]
    if tool_id not in step.tools:
        await _deny_decision_or_revise(
            database,
            llm,
            registry,
            task,
            trace_id=trace_id,
            tool_id=tool_id,
            reason="tool_not_allowed",
            context_settings=context_settings,
            retrieved_memories=retrieved_memories,
            prior_tasks=prior_tasks,
        )
        return
    try:
        spec, arguments = gateway.prepare(
            tool_id, decision["arguments"], allowed_tools=set(step.tools)
        )
    except ArgumentsInvalidError as error:
        await _deny_decision_or_revise(
            database,
            llm,
            registry,
            task,
            trace_id=trace_id,
            tool_id=tool_id,
            reason=str(error),
            context_settings=context_settings,
            retrieved_memories=retrieved_memories,
            prior_tasks=prior_tasks,
        )
        return
    if spec.mcp_tool_name in {"create_event", "list_events", "update_event"}:
        temporal_error = relative_calendar_year_error(
            arguments,
            goals=[
                *(str(value.get("goal", "")) for value in (prior_tasks or [])[-2:]),
                task.goal,
            ],
        )
        if temporal_error is not None:
            tasks.deny_decision(
                database,
                task.task_id,
                trace_id=trace_id,
                tool_id=tool_id,
                reason=temporal_error,
            )
            return
    if spec.side_effect_level != "none" and not _write_preconditions(database, task, step):
        tasks.deny_decision(
            database,
            task.task_id,
            trace_id=trace_id,
            tool_id=tool_id,
            reason="gating_criterion_unmet",
        )
        return

    arg_hash = tasks.arguments_hash(arguments)
    repeats = _fingerprint_count(
        database,
        task.task_id,
        tool_id,
        arg_hash,
        ignored_arguments=spec.generated_id_params,
    )
    if spec.receipt_class == "fire_and_forget" and repeats:
        tasks.deny_decision(
            database,
            task.task_id,
            trace_id=trace_id,
            tool_id=tool_id,
            reason="fire_and_forget_retry_forbidden",
        )
        return
    if repeats >= 2:
        tasks.record_event(
            database,
            task.task_id,
            trace_id=trace_id,
            event_type="loop_detected",
            payload={"arguments_hash": arg_hash, "repeat": repeats + 1, "tool_id": tool_id},
        )
    if repeats >= 3:
        current = tasks.get(database, task.task_id)
        if int(current.spent.get("revisions", 0)) < int(current.budgets["max_plan_revisions"]):
            await plan.produce(
                database,
                llm,
                registry,
                task_id=task.task_id,
                context_settings=context_settings,
                trace_id=trace_id,
                revision=True,
                retrieved_memories=retrieved_memories,
                prior_tasks=prior_tasks,
            )
        else:
            tasks.transition(
                database,
                task.task_id,
                "failed",
                trace_id=trace_id,
                result=tasks.partial_result(database, task.task_id, "repeated action loop"),
            )
        return

    intent_hash = None
    prior_state = None
    requires_confirmation = False
    if tool_id == "write_file":
        try:
            intent_hash, prior_state, requires_confirmation = _prepare_write(
                database, gateway, task, arguments
            )
        except (ArgumentsInvalidError, OSError) as error:
            tasks.deny_decision(
                database,
                task.task_id,
                trace_id=trace_id,
                tool_id=tool_id,
                reason=str(error) or "write_policy_denied",
            )
            return
    if spec.confirmation_policy == "always":
        requires_confirmation = True

    external_disclosure = None
    if spec.side_effect_level == "external":
        host = spec.hosts[0]
        if tool_id == "web_fetch":
            host = urlsplit(arguments["url"]).hostname or ""
        if host not in spec.hosts:
            await _deny_decision_or_revise(
                database,
                llm,
                registry,
                task,
                trace_id=trace_id,
                tool_id=tool_id,
                reason="host_not_allowed",
                context_settings=context_settings,
                retrieved_memories=retrieved_memories,
                prior_tasks=prior_tasks,
            )
            return
        external_disclosure = spec.disclosure(
            host=host,
            opt_in_source=("confirmation" if requires_confirmation else "config:egress.enabled"),
        )

    current_plan = tasks.get_plan(database, task.plan_id)
    if current_plan is None:
        raise ValueError("task has no committed plan")
    attempt = tasks.action_attempt(database, task.task_id, step.step_id)
    key = f"{task.task_id}:{current_plan.version}:{step.seq}:{attempt}"
    try:
        arguments = registry.bind_idempotency_arguments(tool_id, arguments, key)
    except ArgumentsInvalidError as error:
        tasks.deny_decision(
            database,
            task.task_id,
            trace_id=trace_id,
            tool_id=tool_id,
            reason=str(error),
        )
        return
    try:
        action = tasks.dispatch_action(
            database,
            task_id=task.task_id,
            step_id=step.step_id,
            tool_id=tool_id,
            arguments=arguments,
            idempotency_key=key,
            trace_id=trace_id,
            intent_hash=intent_hash,
            prior_state=prior_state,
            requires_confirmation=requires_confirmation,
            prior_state_loader=(
                (lambda: _prepare_write(database, gateway, task, arguments)[1:])
                if tool_id == "write_file"
                else None
            ),
            external_disclosure=external_disclosure,
        )
    except (ArgumentsInvalidError, OSError) as error:
        tasks.deny_decision(
            database,
            task.task_id,
            trace_id=trace_id,
            tool_id=tool_id,
            reason=str(error) or "write_policy_denied",
        )
        return
    if action.status != "pending":
        # Idempotent replay: the durable receipt is authoritative.  A failed
        # prior attempt must be retried under a new attempt key.
        return
    if not action.requires_confirmation:
        await _execute_action(
            database,
            gateway,
            action,
            trace_id=trace_id,
            llm=llm,
            ingest_settings=ingest_settings,
        )
        current = tasks.get(database, task.task_id)
        if (
            spec.side_effect_level == "none"
            and int(current.spent.get("steps", 0))
            % int(current.budgets["checkpoint_every_read_steps"])
            == 0
        ):
            tasks.write_checkpoint(
                database,
                task.task_id,
                reason="read_interval",
                trace_id=trace_id,
                step_id=step.step_id,
            )


async def run_iteration(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    gateway: ToolGateway,
    *,
    task_id: str,
    context_settings: ContextSettings,
    memory_settings: MemorySettings | None = None,
    embedding_query_prefix: str = "",
    ingest_settings: IngestSettings | None = None,
    trace_id: str | None = None,
) -> None:
    trace_id = trace_id or new_id("trace")
    task = tasks.get(database, task_id)
    if task.status in tasks.TERMINAL_STATUSES or task.status in {"waiting_for_user", "paused"}:
        return
    if _budget_failure(database, task, trace_id=trace_id):
        return

    # Confirmation resumes the already-dispatched exact action; the model does
    # not get a chance to alter its confirmed arguments.
    if task.pending_action_id is not None:
        action = tasks.get_action(database, task.pending_action_id)
        spec = registry.get(action.tool_id)
        if (
            task.status == "waiting_for_external_condition"
            and spec is not None
            and spec.receipt_class == "verifiable"
            and spec.side_effect_level == "external"
        ):
            try:
                reconciliation = await gateway.verify_action(
                    action, trace_id=trace_id, session_id=task.session_id
                )
            except Exception:
                return
            if reconciliation["verdict"] == "pending":
                return
            ok = reconciliation["verdict"] == "completed"
            tasks.complete_action(
                database,
                action.action_id,
                receipt={
                    "error": None if ok else "effect_not_observed",
                    "ok": ok,
                    "output": {"reconciliation": reconciliation["evidence"]},
                    "tool_id": action.tool_id,
                    "truncated": False,
                },
                ok=ok,
                trace_id=trace_id,
                side_effect=ok,
                distill_action=(spec.memory_distillation is not None),
            )
            return
        if action.requires_confirmation and action.confirmed_at and task.status == "running":
            await _execute_action(
                database,
                gateway,
                action,
                trace_id=trace_id,
                llm=llm,
                ingest_settings=ingest_settings,
            )
        return

    prior_tasks = tasks.prior_session_context(database, task_id)
    retrieved_memories = (
        await retrieve_for_task(
            database,
            llm,
            task,
            memory_settings=memory_settings,
            context_settings=context_settings,
            query_prefix=embedding_query_prefix,
            trace_id=trace_id,
            prior_tasks=prior_tasks,
        )
        if memory_settings is not None
        else []
    )

    if task.status == "queued":
        task = tasks.transition(database, task_id, "planning", trace_id=trace_id)
    if task.status == "planning":
        try:
            await plan.produce(
                database,
                llm,
                registry,
                task_id=task_id,
                context_settings=context_settings,
                trace_id=trace_id,
                retrieved_memories=retrieved_memories,
                prior_tasks=prior_tasks,
            )
        except plan.PlanRejected:
            return
        return
    if task.status != "running":
        return

    current_step_ids = {step.step_id for step in tasks.get_steps(database, task.plan_id)}
    observed = [
        action
        for action in tasks.list_actions(database, task_id)
        if action.step_id in current_step_ids and action.receipt is not None
    ]
    if len(observed) >= 3 and observed[-1].receipt == observed[-2].receipt == observed[-3].receipt:
        if int(task.spent.get("revisions", 0)) < int(task.budgets["max_plan_revisions"]):
            await plan.produce(
                database,
                llm,
                registry,
                task_id=task_id,
                context_settings=context_settings,
                trace_id=trace_id,
                revision=True,
                retrieved_memories=retrieved_memories,
                prior_tasks=prior_tasks,
            )
        else:
            tasks.transition(
                database,
                task_id,
                "failed",
                trace_id=trace_id,
                result=tasks.partial_result(database, task_id, "repeated observation loop"),
            )
        return

    step = tasks.active_step(database, task_id)
    steps = tasks.get_steps(database, task.plan_id)
    spent = dict(task.spent)
    spent["steps"] = int(spent.get("steps", 0)) + 1
    task = tasks.update_runtime(database, task_id, trace_id=trace_id, spent=spent)
    core_value = core.served(database, partition=sessions.partition_of(database, task.session_id))
    all_steps_complete = bool(steps) and all(
        value.status in {"completed", "skipped"} for value in steps
    )
    # The active step's criteria were computed twice per iteration — once for
    # the instruction, once for the completion decision — with nothing between
    # the two that can change a validator's verdict. Compute on first use, at
    # most once, and keep the short-circuit that skips the work entirely when
    # the step has no observation yet.
    criteria_cache: tuple[list[dict[str, Any]], list[int]] | None = None

    def active_criteria(active: tasks.PlanStep) -> tuple[list[dict[str, Any]], list[int]]:
        nonlocal criteria_cache
        if criteria_cache is None:
            criteria_cache = _criteria(database, task_id, active, gateway.workspace)
        return criteria_cache

    active_step_ready = (
        step is not None
        and any(action.step_id == step.step_id for action in observed)
        and not active_criteria(step)[0]
    )
    instruction = build_decision_instruction(
        all_steps_complete=all_steps_complete,
        active_step_ready=active_step_ready,
    )
    messages = assemble_agent_context(
        settings=context_settings,
        task=task,
        steps=steps,
        tool_schemas=registry.schemas(step.tools if step else []),
        capability_catalog=registry.capability_catalog(
            allowed_tools=set(plan.allowed_tool_ids(registry, task.goal))
        ),
        core_memory=core_value.content if core_value else None,
        retrieved_memories=retrieved_memories,
        prior_tasks=prior_tasks,
        observations=tasks.recent_observations(database, task_id),
        instruction=instruction,
    )
    decision: dict[str, Any] | None = None
    invalid_reason = "structured output did not match the decision schema"
    # When every step is complete the only legal decisions are finish and
    # revise_plan, so this call may have to carry the whole user-facing answer.
    # That payload is prose, not a control object, and needs the wider budget.
    decision_tokens = int(task.budgets["max_output_tokens_decision"])
    if all_steps_complete:
        decision_tokens = int(task.budgets.get("max_output_tokens_finish", decision_tokens))
    for attempt in range(2):
        call_messages = messages
        if attempt:
            call_messages = [
                *messages,
                {
                    "role": "user",
                    "content": (
                        f"Your previous decision was rejected: {invalid_reason}. "
                        "Return one corrected object matching the same decision schema."
                    ),
                },
            ]
        try:
            raw = await llm.chat_structured(
                call_messages,
                schema_name=DECISION_SCHEMA_NAME,
                schema=DECISION_SCHEMA,
                max_output_tokens=decision_tokens,
            )
            candidate = validate_decision_document(raw)
            if all_steps_complete and candidate["decision"] == "complete_step":
                raise SchemaValueError("all_steps_complete_requires_finish")
            if all_steps_complete and candidate["decision"] not in {"finish", "revise_plan"}:
                raise SchemaValueError("all_steps_complete_requires_finish_or_revise")
            if active_step_ready and candidate["decision"] == "finish":
                raise SchemaValueError("active_step_satisfied_requires_complete_step")
            decision = candidate
            break
        except TruncatedOutputError:
            # Telling a truncated model its JSON was invalid makes it regenerate
            # the same oversized answer and burn the retry; ask for brevity.
            invalid_reason = (
                "your output was truncated by the output token limit before the JSON was "
                "complete. Return the same decision with a shorter result: summarize rather "
                "than listing every detail"
            )
            continue
        except StructuredOutputError:
            invalid_reason = "structured output was not valid JSON for the decision schema"
            continue
        except SchemaValueError as error:
            invalid_reason = str(error)
            continue
    if decision is None:
        current = tasks.get(database, task_id)
        spent = dict(current.spent)
        spent["failures"] = int(spent.get("failures", 0)) + 1
        spent["consecutive_failures"] = int(spent.get("consecutive_failures", 0)) + 1
        tasks.update_runtime(
            database,
            task_id,
            trace_id=trace_id,
            spent=spent,
            event_type="invalid_decision_output",
            payload={"reason": invalid_reason, "schema": DECISION_SCHEMA_NAME},
        )
        return

    kind = decision["decision"]
    if kind == "call_tool":
        if step is None or (decision.get("step_id") and decision["step_id"] != step.step_id):
            tasks.deny_decision(
                database,
                task_id,
                trace_id=trace_id,
                tool_id=decision["tool_id"],
                reason="step_not_active",
                details=_active_step_hint(step),
            )
            return
        await _call_tool(
            database,
            registry,
            gateway,
            task,
            step,
            decision,
            trace_id=trace_id,
            llm=llm,
            context_settings=context_settings,
            retrieved_memories=retrieved_memories,
            prior_tasks=prior_tasks,
            ingest_settings=ingest_settings,
        )
    elif kind == "complete_step":
        if step is None or (decision.get("step_id") and decision["step_id"] != step.step_id):
            reason = "all_steps_complete_use_finish" if all_steps_complete else "step_not_active"
            # A complete_step aimed at no active step (or the wrong one) makes no
            # progress. Count it toward the failure budget — symmetric with the
            # call_tool deny path (deny_decision) — so repeated misdirection
            # trips max_consecutive_failures fast instead of silently draining
            # max_steps. Progress resets consecutive_failures as usual.
            current = tasks.get(database, task_id)
            spent = dict(current.spent)
            spent["failures"] = int(spent.get("failures", 0)) + 1
            spent["consecutive_failures"] = int(spent.get("consecutive_failures", 0)) + 1
            tasks.update_runtime(
                database,
                task_id,
                trace_id=trace_id,
                spent=spent,
                event_type="decision_refused",
                payload={"reason": reason} | _active_step_hint(step),
            )
            return
        failures, claims = active_criteria(step)
        if failures:
            payload = {
                "reason": "completion_criteria_failed",
                "failures": failures,
                "step_id": step.step_id,
            }
            previous = events.latest_for_task(database, task_id, "decision_refused")
            tasks.record_event(
                database,
                task_id,
                trace_id=trace_id,
                event_type="decision_refused",
                payload=payload,
            )
            if previous is not None and previous.payload == payload:
                tasks.record_event(
                    database,
                    task_id,
                    trace_id=trace_id,
                    event_type="loop_detected",
                    payload={"reason": "repeated_completion_refusal", "step_id": step.step_id},
                )
                current = tasks.get(database, task_id)
                if int(current.spent.get("revisions", 0)) < int(
                    current.budgets["max_plan_revisions"]
                ):
                    await plan.produce(
                        database,
                        llm,
                        registry,
                        task_id=task_id,
                        context_settings=context_settings,
                        trace_id=trace_id,
                        revision=True,
                        retrieved_memories=retrieved_memories,
                        prior_tasks=prior_tasks,
                    )
                else:
                    tasks.transition(
                        database,
                        task_id,
                        "failed",
                        trace_id=trace_id,
                        result=tasks.partial_result(
                            database, task_id, "repeated completion refusal"
                        ),
                    )
            return
        tasks.complete_step(
            database, task_id, step.step_id, trace_id=trace_id, claimed_criteria=claims
        )
    elif kind == "revise_plan":
        current = tasks.get(database, task_id)
        if int(current.spent.get("revisions", 0)) >= int(current.budgets["max_plan_revisions"]):
            tasks.write_checkpoint(database, task_id, reason="read_interval", trace_id=trace_id)
            tasks.record_event(
                database,
                task_id,
                trace_id=trace_id,
                event_type="budget_exhausted",
                payload={"budget": "max_plan_revisions"},
            )
            tasks.transition(
                database,
                task_id,
                "failed",
                trace_id=trace_id,
                result=tasks.partial_result(database, task_id, "plan revision budget exhausted"),
            )
            return
        await plan.produce(
            database,
            llm,
            registry,
            task_id=task_id,
            context_settings=context_settings,
            trace_id=trace_id,
            revision=True,
            retrieved_memories=retrieved_memories,
            prior_tasks=prior_tasks,
        )
    elif kind == "ask_user":
        tasks.transition(
            database,
            task_id,
            "waiting_for_user",
            trace_id=trace_id,
            result=decision["message"],
            checkpoint_reason="waiting_for_user",
        )
    elif kind == "finish":
        incomplete = [value for value in steps if value.status not in {"completed", "skipped"}]
        if not steps or incomplete:
            # A bare reason gave the model nothing to act on and identical refusals
            # once burned max_steps; name the blocking step and the decision that
            # unblocks finish. Completion itself stays an explicit model decision.
            payload: dict[str, Any] = {
                "reason": "unfinished_steps",
                "unfinished": [
                    {
                        "step_id": value.step_id,
                        "seq": value.seq,
                        "description": value.description[:120],
                    }
                    for value in incomplete[:5]
                ],
            }
            if incomplete:
                first = incomplete[0]
                criteria = first.completion_criteria
                if first.status == "active" and any(
                    criterion["verification"] == "asserted" for criterion in criteria
                ):
                    payload["blocked_by"] = "asserted_criteria_require_complete_step"
                elif first.status == "active":
                    failures, _claims = _criteria(database, task_id, first, gateway.workspace)
                    if failures:
                        payload["blocked_by"] = "completion_criteria_failed"
                        payload["failures"] = failures
                payload["guidance"] = (
                    "finish is allowed only after every plan step is completed. Return "
                    f'complete_step with step_id "{first.step_id}" first; non-asserted '
                    "criteria are validated against durable observations and asserted "
                    "criteria are recorded as your claims. Finish only once no steps remain."
                )
            tasks.record_event(
                database,
                task_id,
                trace_id=trace_id,
                event_type="decision_refused",
                payload=payload,
            )
            return

        def enqueue_answer_distillation(connection, event) -> None:
            # Enqueued unconditionally, like distill_action: the worker owns the
            # enabled check, so a dormant deployment still records the intent.
            jobs.enqueue_in_transaction(
                connection,
                kind="distill_answer",
                payload={
                    "task_id": task_id,
                    "source_event_id": event.event_id,
                    "trace_id": trace_id,
                    "session_id": event.session_id,
                },
            )

        tasks.transition(
            database,
            task_id,
            "completed",
            trace_id=trace_id,
            result=decision["result"],
            after_event=enqueue_answer_distillation,
        )
    else:
        tasks.transition(
            database,
            task_id,
            "failed",
            trace_id=trace_id,
            result=tasks.partial_result(database, task_id, decision["message"]),
        )


async def run_and_reschedule(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    gateway: ToolGateway,
    *,
    task_id: str,
    context_settings: ContextSettings,
    memory_settings: MemorySettings | None = None,
    embedding_query_prefix: str = "",
    ingest_settings: IngestSettings | None = None,
    trace_id: str,
) -> None:
    await run_iteration(
        database,
        llm,
        registry,
        gateway,
        task_id=task_id,
        context_settings=context_settings,
        memory_settings=memory_settings,
        embedding_query_prefix=embedding_query_prefix,
        ingest_settings=ingest_settings,
        trace_id=trace_id,
    )
    task = tasks.get(database, task_id)
    if task.status == "running" and task.pending_action_id is None:
        tasks.enqueue_step(database, task_id, trace_id=trace_id)
    elif task.status == "waiting_for_external_condition":
        run_after = (datetime.now(UTC) + timedelta(seconds=2)).isoformat().replace("+00:00", "Z")
        tasks.enqueue_step(database, task_id, trace_id=trace_id, run_after=run_after)
