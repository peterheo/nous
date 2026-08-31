"""Graph-independent primitives of one agent iteration.

These are the pieces the orchestration calls but does not depend on: budget
enforcement, criterion evaluation, write preconditions, action dispatch, and
decision repair. They know about tasks, tools, and the store — not about nodes,
edges, or checkpoints — so the graph can import them without importing the
runtime facade, and they can be tested without building a graph at all.

``loop.py`` stays the public entry point (``run_iteration`` /
``run_and_reschedule``); ``graph.py`` owns orchestration; this module owns the
work each node performs.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from harness.agent import plan, validators
from harness.config import ContextSettings, IngestSettings, WorkingMemorySettings
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider
from harness.store import tasks
from harness.store.db import Database
from harness.tools.code import (
    MUTATING_FILE_TOOLS,
    apply_edit,
    match_diagnostics,
    read_for_edit,
)
from harness.tools.gateway import ToolGateway, ToolResult
from harness.tools.receipts import receipt_envelope
from harness.tools.registry import (
    ArgumentsInvalidError,
    ToolInputError,
    ToolRegistry,
    ToolSpec,
)

__all__ = [
    "POLICY_DENIAL_REASONS",
    "active_step_hint",
    "argument_denial_details",
    "budget_failure",
    "build_decision_instruction",
    "deny_decision_or_revise",
    "evaluate_criteria",
    "execute_action",
    "expire_with_partial_result",
    "fingerprint_count",
    "ingest_completed_action",
    "prepare_write",
    "record_edit_match_shadow",
    "write_preconditions",
]


def build_decision_instruction(
    *,
    all_steps_complete: bool,
    active_step_ready: bool,
    parallel_tool_ids: list[str] | None = None,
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
            "return complete_step or call another tool. State the answer as one self-contained "
            "sentence or two: put the specific numbers, facts, or details inline in the sentence "
            "that introduces them. Never end result with a colon, a dash, or any other lead-in "
            "that promises data to follow."
        )
    if active_step_ready:
        return (
            "The active step's completion criteria are mechanically satisfied by durable "
            "evidence. Check whether the observation is semantically sufficient for the user's "
            "actual goal. If it is sufficient, return complete_step. If a later plan step is "
            "already designed to obtain facts missing here, return complete_step now so that "
            "planned fallback becomes active. Otherwise, if the result is stale, contradictory, "
            "or incomplete, call a tool allowed by this active step with better arguments or "
            "return revise_plan. Do not return finish or repeat an identical tool call."
        )
    instruction = "Choose exactly one next decision for the active plan step."
    if parallel_tool_ids:
        instruction += (
            " If two to four calls are independent and every tool is in this explicitly "
            f"parallel-safe list, return one call_tools decision: {parallel_tool_ids}. "
            "Keep calls separate when one call needs another call's output, and use call_tool "
            "for a single call."
        )
    return instruction


_WORKSPACE_PATH_RULE = (
    "Workspace paths are relative to the workspace root. An absolute path, a '..' segment, "
    "or a path through a symlink is refused. Use '.' for the workspace root itself."
)
_ARGUMENT_RULES = {
    "missing_argument": "The tool requires this parameter; send it.",
    "unknown_argument": "The tool does not accept this parameter; send only the ones it declares.",
    "generated_argument": "The harness generates this parameter; never send it yourself.",
    "wrong_type": "The value is the wrong type for this parameter.",
    "too_long": "The value is longer than this parameter allows.",
    "too_large": "The value is larger than this parameter allows.",
    "invalid_value": "The value is outside the set this parameter allows.",
    "invalid_url": "The value must be an https URL with a hostname.",
}


def argument_denial_details(spec: ToolSpec | None, reason: str) -> dict[str, Any]:
    """Name the rule a rejected argument broke, so the retry can differ.

    The sibling branch in `graph.py:tool_admission` has named the step's own
    tools on a `tool_not_allowed` denial since 2026-07-29, for the reason its
    comment gives: a refusal that says only what was refused leaves the model to
    send the same thing again. The argument branch beneath it said nothing at
    all. `list_directory` was denied `path_denied` on identical arguments three
    times and died on `max_consecutive_failures` with zero tool calls
    (task_a8ec36d0, 2026-08-15; the denial also stands at 2026-08-01 and
    2026-07-20).

    Only the rule travels, never a suggested value: what is legal is a property
    of the schema and the workspace, and inventing an argument here would put
    harness-authored tool input one step from dispatch.
    """
    kind, _, parameter = reason.partition(":")
    details: dict[str, Any] = {}
    if parameter:
        details["parameter"] = parameter
    if kind == "path_denied":
        properties = spec.input_schema.get("properties", {}) if spec is not None else {}
        paths = sorted(
            name
            for name, field in properties.items()
            if isinstance(field, dict)
            and field.get("format") in {"workspace_path", "workspace_glob"}
        )
        # One path parameter is the overwhelming case and naming it is what
        # makes the rule actionable; with several, the rule covers them all.
        if len(paths) == 1:
            details["parameter"] = paths[0]
        elif paths:
            details["parameters"] = paths
        details["rule"] = _WORKSPACE_PATH_RULE
        return details
    rule = _ARGUMENT_RULES.get(kind)
    if rule is not None:
        details["rule"] = rule
    if spec is not None and parameter:
        field = spec.input_schema.get("properties", {}).get(parameter)
        if isinstance(field, dict):
            details["accepts"] = {
                key: value
                for key, value in field.items()
                if key in {"type", "enum", "format", "maxLength", "maxUtf8Bytes"}
            }
    return details


def active_step_hint(step: tasks.PlanStep | None) -> dict[str, Any]:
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


def expire_with_partial_result(
    database: Database, task: tasks.Task, *, trace_id: str, summary: str
) -> None:
    """Expire a task with a partial result assembled from its durable rows.

    `partial_result` reads the plan, its steps, and the confirmed-and-completed
    actions directly, so the account is never assembled from whatever the caller
    happens to hold. Only the summary differs between callers: the iteration's
    budget check, startup reconciliation, and a worker whose `agent_step` job
    has died. `force_expire` is the instrument because it is the one transition
    §6.1 allows from any non-terminal state, and a task can be orphaned from
    several.
    """
    tasks.force_expire(
        database,
        task.task_id,
        trace_id=trace_id,
        result=tasks.partial_result(database, task.task_id, summary),
    )


def budget_failure(database: Database, task: tasks.Task, *, trace_id: str) -> bool:
    reason = None
    if tasks.is_past_deadline(task):
        expire_with_partial_result(database, task, trace_id=trace_id, summary="deadline exceeded")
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


def _missing_observation_detail(step: tasks.PlanStep, registry: ToolRegistry) -> str:
    """Say what to do about an unobserved step, not just that it is unobserved.

    "observation not found" reads, to a model whose context still shows a
    successful call from another step, like the harness losing a result it can
    plainly see. It repeats `complete_step` instead of calling the tool, and the
    step dies unobserved (task_bf69565a).

    When the step's tools change the world, "call the tool" cannot be the only
    move offered. A conditional step — create the event *if* the weather is
    nice — reaches here precisely when its condition turned out false and the
    mutation must not happen. task_9271cd17 was told to call
    `mcp.gcal.create_event` before completing the step, complied, put a real
    event on the operator's calendar, and then reported it had created nothing
    (2026-07-29). Abandonment has to be named alongside the call, or the only
    legal path out of a false precondition is to perform the side effect.
    """
    if not step.tools:
        return (
            "no tool has run for this step and the step permits none, so an observational "
            "criterion can never hold here — return revise_plan"
        )
    names = " or ".join(step.tools)
    opening = (
        "no tool has run for this step yet, so there is nothing to observe. A result shown in "
        "your context from another step does not count for this one"
    )
    if not _has_side_effect(step.tools, registry):
        return f"{opening}: call {names} for this step before completing it"
    return (
        f"{opening}. Call {names} for this step if the step should still happen. If this step "
        "was conditional and its condition turned out false, calling it would cause an effect "
        "the goal does not want: return revise_plan replacing this step with a no-tool "
        f"reporting step. Do not call {names} only to make this criterion resolve"
    )


def _has_side_effect(tool_ids: tuple[str, ...] | list[str], registry: ToolRegistry) -> bool:
    """Whether any of these tools reaches past the agent's own reasoning.

    Deliberately the broad test rather than a read/write split. Every MCP tool
    registers as ``external`` and no per-tool policy on this deployment marks
    one read-only, so the registry has no basis to call any of them safe — and
    the wording above stays correct for a read, which simply has no false
    condition to abandon.
    """
    for tool_id in tool_ids:
        spec = registry.get(tool_id)
        if spec is not None and spec.side_effect_level != "none":
            return True
    return False


def _unresolved_evidence_detail(
    database: Database, task_id: str, step: tasks.PlanStep, evidence: str
) -> str:
    """Answer a dead evidence path with the paths this step's receipts actually have.

    The step's tool succeeded and the answer is sitting in the receipt, but the
    criterion addresses a path that is not in it, so no number of further calls
    can ever complete the step. Reported as the bare "observational evidence"
    this reads as an ordinary miss: the model retries, refuses twice, and the
    plan is revised away along with the work (task_e3d5d58e).

    "No number of further calls" only holds once every tool the step declares
    has actually run. A step that declares several tools reaches this branch as
    soon as the first of them returns, and telling the model then that the
    criterion is unsatisfiable is simply false — the criterion is usually
    waiting on a tool it has not called yet. task_91235450 bundled
    `mcp.gcal.create_event` into a step with two time tools, completed the step
    after the time tools, and was told its create-event criterion could never
    hold; it spent all three revisions rewriting that criterion instead of
    calling the tool, and died (2026-07-28).
    """
    observed = validators.observed_tool_ids(database, task_id=task_id, step_id=step.step_id)
    unrun = [tool for tool in step.tools if tool not in observed]
    if unrun:
        # Deliberately offers no paths. The paths available here come from the
        # tools that *have* run, so they describe the wrong half of the step;
        # in task_91235450 they steered a create-event criterion onto a
        # timestamp field and then onto bare `latest.ok`, hollowing out the
        # check the step existed to make.
        names = " or ".join(unrun)
        return (
            f'the evidence path "{evidence}" does not resolve in any receipt this step has yet, '
            f"and this step has not called {names}. A criterion waiting on a tool that has not "
            "run is not yet decidable rather than unsatisfiable: calling it for this step is a "
            "legal next move, and the step keeps the observations already recorded"
        )
    paths = validators.step_resolvable_paths(database, task_id=task_id, step_id=step.step_id)
    opening = (
        f'the evidence path "{evidence}" does not resolve in any receipt this step has, and '
        "every tool the step declares has already run, so this criterion can never hold"
    )
    if not paths:
        return (
            f"{opening}, and those receipts carry no field that could satisfy it either. Only "
            "a different tool call or a different criterion can settle this step"
        )
    # Phrased as a finding, not as an order. This detail is an event, so it
    # stays in `recent_observations` and is re-read on every later iteration; an
    # imperative here became a standing instruction the model re-executed,
    # revising to the same plan until the budget died (task_fab3ee26).
    return (
        f"{opening}. Paths that do resolve in them: {', '.join(paths)}. A revision that rewrites "
        "this criterion's evidence to one of those keeps the observations already recorded for "
        "this step, because lineage follows the step's description and tools"
    )


def evaluate_criteria(
    database: Database,
    task_id: str,
    step: tasks.PlanStep,
    workspace: Path,
    registry: ToolRegistry,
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
            detail = result.detail
            if detail == validators.NO_STEP_OBSERVATION:
                detail = _missing_observation_detail(step, registry)
            elif detail == validators.UNRESOLVED_EVIDENCE:
                detail = _unresolved_evidence_detail(database, task_id, step, criterion["evidence"])
            failures.append({"criterion": criterion["text"], "detail": detail})
    return failures, claims


def write_preconditions(database: Database, task: tasks.Task, step: tasks.PlanStep) -> bool:
    """Only completed, verifiably gated upstream steps may feed a side effect.

    A step reaches "completed" through exactly one path — the complete_step
    branch, which refuses while any criterion fails — so the gate has already
    run on every earlier step, with its verdict recorded. Re-running those
    validators before every side-effecting action re-derived a decision already
    made, at O(steps²) validator executions per task.

    An earlier asserted criterion left unclaimed is the second gate. Claiming
    is how the model states that a judgment it was asked to make came out true;
    completing the step while declining to claim one is it stating the opposite.
    A conditional goal ("if X, do Y") is honored precisely here — when X turned
    out false, the mutation downstream must not dispatch. `complete_step`
    records the claim, `P3_SIDE_EFFECT_GATE_PLACEMENT` keeps the condition
    upstream where it can still bite, and this refuses the effect
    (task_8d60dc18, 2026-07-29).
    """
    for earlier in tasks.get_steps(database, task.plan_id):
        if earlier.seq >= step.seq:
            continue
        if earlier.status not in {"completed", "skipped"}:
            return False
        if earlier.status == "completed" and any(
            criterion.get("verification") == "asserted" and not criterion.get("claimed")
            for criterion in earlier.completion_criteria
        ):
            return False
    return True


async def _capture_working_memory_result(
    database: Database,
    *,
    task: tasks.Task,
    action: tasks.Action,
    receipt: Any,
    ok: bool,
    trace_id: str,
    working_memory_settings: WorkingMemorySettings | None,
) -> None:
    """Best-effort auto-capture of a completed action's receipt into STM."""
    if not working_memory_settings or not working_memory_settings.enabled:
        return
    from harness.memory.working import capture_action_result

    try:
        await capture_action_result(
            database,
            task_id=action.task_id,
            session_id=task.session_id,
            action_id=action.action_id,
            step_id=action.step_id,
            tool_id=action.tool_id,
            receipt=receipt,
            ok=ok,
            settings=working_memory_settings,
        )
    except Exception:
        tasks.record_event(
            database,
            action.task_id,
            trace_id=trace_id,
            event_type="working_memory_capture_failed",
            payload={},
        )


async def execute_action(
    database: Database,
    gateway: ToolGateway,
    action: tasks.Action,
    *,
    trace_id: str,
    llm: LLMProvider | None = None,
    ingest_settings: IngestSettings | None = None,
    working_memory_settings: WorkingMemorySettings | None = None,
) -> None:
    task = tasks.get(database, action.task_id)
    if action.tool_id in MUTATING_FILE_TOOLS:
        target = gateway.path_policy(action.task_id).root / action.arguments["path"]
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
    evidence: Any = None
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
        evidence = reconciliation["evidence"]
        # `output` keeps the tool's own payload at the depth the planner is
        # taught, so an evidence path does not change when a tool's
        # confirmation policy does. A did-not-happen verdict is the exception:
        # its payload is withheld deliberately, because a receipt whose verifier
        # could not observe the effect must not also carry the call's own claim
        # that it happened — an observational criterion would read that as proof.
        if reconciliation["verdict"] != "completed":
            result = ToolResult(
                ok=False,
                tool_id=action.tool_id,
                output=None,
                error="effect_not_observed",
            )
    completed_action = tasks.complete_action(
        database,
        action.action_id,
        receipt=result.receipt(reconciliation=evidence),
        ok=result.ok,
        trace_id=trace_id,
        distill_action=(spec is not None and spec.memory_distillation is not None),
    )
    await ingest_completed_action(
        database,
        llm,
        completed_action,
        settings=ingest_settings,
        trace_id=trace_id,
    )
    await _capture_working_memory_result(
        database,
        task=task,
        action=action,
        receipt=completed_action.receipt,
        ok=result.ok,
        trace_id=trace_id,
        working_memory_settings=working_memory_settings,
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


async def ingest_completed_action(
    database: Database,
    llm: LLMProvider | None,
    action: tasks.Action,
    *,
    settings: IngestSettings | None,
    trace_id: str,
) -> None:
    """Run optional source ingestion after a receipt is durably complete."""
    if action.status != "completed" or llm is None or settings is None or not settings.enabled:
        return
    from harness.ingest import pipeline as ingest_pipeline

    if not ingest_pipeline.is_source_action(database, action):
        return
    try:
        await ingest_pipeline.run_for_action(
            database,
            llm,
            action_id=action.action_id,
            settings=settings,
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


_EDIT_MATCH_REASONS = frozenset({"edit_no_match", "edit_match_not_unique"})


def record_edit_match_shadow(
    database: Database,
    *,
    task: tasks.Task,
    arguments: dict[str, Any],
    gateway: ToolGateway,
    reason: str,
    trace_id: str,
) -> None:
    """Record what a relaxed matcher would have done with a failed edit.

    `edit_file` matches exactly, and the case for forgiving layout rests on
    another harness's model rather than ours (DECISIONS.md 2026-08-16). This is
    how that gets settled from evidence: every miss writes what tier *would*
    have rescued it, so the adoption decision reads a rate off `events` instead
    of an inference. Best-effort — a diagnostic that could fail an edit would
    be worse than the uncertainty it measures.
    """
    if reason not in _EDIT_MATCH_REASONS:
        return
    try:
        target = gateway.path_policy(task.task_id).root / arguments["path"]
        report = match_diagnostics(
            read_for_edit(target),
            arguments["old_text"],
            int(arguments.get("expect_count", 1)),
        )
    except (ToolInputError, OSError, KeyError):
        return
    tasks.record_event(
        database,
        task.task_id,
        trace_id=trace_id,
        event_type="edit_match_shadow",
        payload={"reason": reason, **report},
    )


def prepare_write(
    database: Database,
    gateway: ToolGateway,
    task: tasks.Task,
    arguments: dict[str, Any],
    tool_id: str = "write_file",
) -> tuple[str, dict[str, Any], bool]:
    """Capture prior state and the intended result before a file mutation.

    `intent_hash` is the sha256 of the bytes the file is *meant to end up*
    with, which is what `agent/recover.py` compares against the file after a
    crash to decide whether the write landed. For `edit_file` that means
    computing the edit here through the same `apply_edit` the handler uses —
    two computations of one result is how a reconciled write comes to differ
    from the intended one.

    Confirmation: an overwrite parks, *unless* the task is bound to an enabled
    project. Registration is the operator's ratification of mutation inside
    that root (§6.3), the same shape as a Phase 9 standing grant clearing
    confirmation on an action that already required it. It grants nothing else
    — not a wider root, not a narrower protected set, not any external tool.
    """
    cap = int(task.budgets["write_file_max_bytes"])
    # The root this task's paths were validated against, not the workspace: a
    # project task's prior state and its intent must be read from the tree the
    # write will actually land in.
    target = gateway.path_policy(task.task_id).root / arguments["path"]
    if tool_id == "edit_file":
        content = apply_edit(
            read_for_edit(target),
            arguments["old_text"],
            arguments["new_text"],
            int(arguments.get("expect_count", 1)),
        )
    else:
        content = arguments["content"]
    encoded = content.encode("utf-8")
    if len(encoded) > cap:
        raise ArgumentsInvalidError("content_too_large")
    prior: dict[str, Any] = {"exists": target.exists()}
    requires_confirmation = target.exists() and task.project_id is None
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


def fingerprint_count(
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


POLICY_DENIAL_REASONS = frozenset({"host_not_allowed", "tool_not_allowed"})


async def deny_decision_or_revise(
    database: Database,
    llm: LLMProvider,
    registry: ToolRegistry,
    task: tasks.Task,
    *,
    trace_id: str,
    tool_id: str,
    reason: str,
    details: dict[str, Any] | None = None,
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

    `details` carries what the model may legally do instead, so that first
    left-alone strike is actionable rather than a bare refusal.
    """
    current = tasks.deny_decision(
        database, task.task_id, trace_id=trace_id, tool_id=tool_id, reason=reason, details=details
    )
    if reason not in POLICY_DENIAL_REASONS:
        return
    if int(current.spent.get("consecutive_failures", 0)) < 2:
        return
    if int(current.spent.get("revisions", 0)) >= int(current.budgets["max_plan_revisions"]):
        return
    try:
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
    except plan.PlanRejected:
        # Both attempts rejected: `produce` has already failed the task with the
        # rule, the same terminal state `plan_task` relies on for a first plan.
        # The denial this replan was reaching for is recorded either way.
        pass
