"""One bounded plan/act/observe iteration for a durable task."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from harness.agent import plan, validators
from harness.config import ContextSettings, IngestSettings, MemorySettings
from harness.context.assemble import ContextItem
from harness.ids import new_id
from harness.llm.client import LLMProvider
from harness.store import tasks
from harness.store.db import Database
from harness.tools.gateway import ToolGateway, ToolResult
from harness.tools.receipts import receipt_envelope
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
    return result.receipt()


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
                receipt=receipt_envelope(
                    tool_id=action.tool_id,
                    ok=False,
                    error="target_changed_since_dispatch",
                ),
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
    repeat = tasks.identical_observation_run(actions)
    if repeat >= 2:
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
    """Run or resume one durable iteration through the LangGraph runtime."""
    from langgraph.errors import NodeCancelledError
    from langgraph.types import Command

    from harness.agent.checkpoint import CheckpointResumeError, NousSQLiteSaver
    from harness.agent.graph import IterationDeps, iteration_graph

    trace_id = trace_id or new_id("trace")
    deps = IterationDeps(
        database=database,
        llm=llm,
        registry=registry,
        gateway=gateway,
        context_settings=context_settings,
        memory_settings=memory_settings,
        embedding_query_prefix=embedding_query_prefix,
        ingest_settings=ingest_settings,
    )
    graph = iteration_graph(database)
    config = {
        "configurable": {"deps": deps, "thread_id": task_id},
        "recursion_limit": 50,
    }
    graph_input: dict[str, str] | Command = {"task_id": task_id, "trace_id": trace_id}
    current = tasks.get(database, task_id)
    if current.status == "waiting_for_tool" and current.pending_action_id is not None:
        # A retry can arrive after the prior worker died between durable
        # dispatch and receipt persistence. Reconcile this task immediately
        # instead of leaving it stranded until the next process restart.
        from harness.agent.recover import reconcile

        reconcile(
            database,
            workspace=gateway.workspace,
            registry=registry,
            task_id=task_id,
            enqueue=False,
        )
        current = tasks.get(database, task_id)
    pending_action = (
        tasks.get_action(database, current.pending_action_id)
        if current.pending_action_id is not None
        else None
    )
    suspended_confirmation = bool(
        pending_action is not None
        and pending_action.status == "pending"
        and pending_action.requires_confirmation
    )
    await NousSQLiteSaver(database).aprepare_thread(
        task_id, suspended_confirmation=suspended_confirmation
    )
    if current.status == "running" and current.pending_action_id is not None:
        action = pending_action
        assert action is not None
        if action.requires_confirmation and action.confirmed_at is not None:
            snapshot = await graph.aget_state(config)
            matching_interrupt = any(
                isinstance(item.value, dict) and item.value.get("action_id") == action.action_id
                for item in snapshot.interrupts
            )
            if not matching_interrupt:
                raise CheckpointResumeError(
                    f"confirmed action {action.action_id} has no matching graph interrupt; "
                    "resume refused"
                )
            graph_input = Command(
                resume={"action_id": action.action_id},
                update={"trace_id": trace_id},
            )
    try:
        await graph.ainvoke(graph_input, config=config)
    except NodeCancelledError as error:
        # LangGraph wraps a CancelledError raised by a node body. Preserve the
        # worker contract by restoring the cancellation exception it expects.
        if isinstance(error.__cause__, asyncio.CancelledError):
            raise error.__cause__
        raise
    if deps.failure is not None:
        raise deps.failure
    current = tasks.get(database, task_id)
    if current.status in tasks.TERMINAL_STATUSES:
        # The graph exit stack is complete, so terminal cleanup cannot race a
        # child checkpoint write.
        await asyncio.sleep(0)
        await NousSQLiteSaver(database).adelete_thread(task_id)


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
        run_after = (datetime.now(UTC) + timedelta(seconds=30)).isoformat().replace("+00:00", "Z")
        tasks.enqueue_step(database, task_id, trace_id=trace_id, run_after=run_after)
