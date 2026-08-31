"""The turn pipeline: routing, context assembly, generation, and the commit."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from harness.chat.control import Origination, generate_response
from harness.chat.deps import TurnDeps, TurnRequest
from harness.chat.prompts import (
    AUTO_TASK_CLAUSE,
    JUDGE_DEADLINE_S,
    NO_TOOLS_CLAUSE,
    OWN_TASKS_CLAUSE,
    RETRIEVAL_DEADLINE_S,
    SYSTEM_PROMPT,
    TOOLS_OFFERED_CLAUSE,
)
from harness.chat.stream import Emit, _task_progress
from harness.config import Settings
from harness.context.assemble import ContextItem, assemble
from harness.diagnostics import describe_error, get_logger
from harness.memory import retrieval
from harness.memory.sensitivity import contains_sensitive_topic
from harness.router.rules import RouteDecision, decide, is_transient_smalltalk
from harness.store import core, events, sessions, summaries, tasks
from harness.store.db import Database, transaction
from harness.temporal import current_instant_block, grounding_block

# The two statuses that mean the human is the next mover. Every other
# non-terminal status — `queued`, `planning`, `running`, `waiting_for_tool`,
# `waiting_for_external_condition` — the loop leaves on its own, so the turn
# keeps waiting through them.
_NEEDS_THE_HUMAN = frozenset({"waiting_for_user", "paused"})

# How often the waiting turn looks at the row. The worker polls its queue at
# 0.25 s (worker.py:347), so a tighter interval here only burns reads.
_TASK_POLL_S = 0.25

_log = get_logger("chat")


def _is_settled(task: Any) -> bool:
    """Whether nothing more will happen without the human.

    Stated against `TERMINAL_STATUSES` rather than as a list of the statuses
    to wait through, because the transient ones are what get added: an
    "advancing" allowlist that omitted `waiting_for_tool` broke the wait
    mid-search and answered "the task is still running" sixteen seconds before
    it finished (2026-08-10). A status this does not know now defaults to
    waiting, which degrades to the fallback rather than to a wrong answer.
    """
    return task.status in tasks.TERMINAL_STATUSES or task.status in _NEEDS_THE_HUMAN


def _render_own_task(task: Any) -> str:
    """Render one of this session's tasks for context.

    From the durable row, never model prose: the status is the state machine's
    and `result` is what the agent loop committed. A failed task's result is a
    diagnostic JSON envelope meant for the operator — surfacing it verbatim
    puts a blob in front of the model, so a failure is stated in words and the
    detail is left to `nous status`.
    """
    lines = [f"goal={task.goal}", f"status={task.status}"]
    if task.status in {"failed", "cancelled", "expired"}:
        reason = ""
        try:
            reason = str(json.loads(task.result or "{}").get("reason", ""))
        except (ValueError, AttributeError):
            reason = ""
        lines.append(f"did not finish{f': {reason}' if reason else ''}")
    elif task.result:
        lines.append(f"result: {task.result}")
    else:
        lines.append("still working; no result yet")
    return "\n".join(lines)


async def _await_task(
    deps: TurnDeps,
    *,
    task_id: str,
    deadline_s: float,
    on_change: Callable[[Any], None] | None = None,
) -> Any:
    """Wait for a just-started task, or return it as it stands at the deadline.

    The turn cannot simply block. `/chat` counts as an active chat for its
    whole life (`api/app.py:174`) and the worker claims an `agent_step` job
    only when no chat is active (`jobs/worker.py:54`), so a turn that waited on
    the worker would wait on itself. Yielding the gate is what makes the wait
    possible, and is honest about what the gate is for: this turn is not
    competing with the task, it is blocked on it.

    Polling the row rather than driving iterations here is deliberate. The
    worker's `agent_step` branch also surfaces schedule status and initiative
    messages and owns job failure and the dead-job cleanup; a second driver
    would have to copy all of that and would drift from it.
    """
    task = tasks.get(deps.database, task_id)
    if on_change is not None:
        on_change(task)
    if deadline_s <= 0:
        return task
    ends_at = time.monotonic() + deadline_s
    with deps.activity.yielded_to_background():
        while time.monotonic() < ends_at:
            await asyncio.sleep(_TASK_POLL_S)
            task = tasks.get(deps.database, task_id)
            # Watching the row more attentively is all this adds. It still does
            # not drive iterations: the worker's `agent_step` branch owns
            # schedule surfacing, initiative, job failure and dead-job cleanup,
            # and a second driver would have to copy every one of them.
            if on_change is not None:
                on_change(task)
            if _is_settled(task):
                break
    return task


def _record_degraded_retrieval(
    database: Database, *, trace_id: str, session_id: str, reason: str
) -> None:
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="degraded_retrieval",
            payload={"reason": reason},
        )


async def _retrieve(
    deps: TurnDeps,
    *,
    route: RouteDecision,
    partition: str,
    trace_id: str,
    session_id: str,
) -> list[ContextItem]:
    """Run the deterministic retrieval stage, then the optional judge.

    Both stages fail open: a timeout or error records ``degraded_retrieval``
    and contributes what it has. Silently answering without memory is the
    outcome this path exists to avoid.
    """
    settings = deps.settings
    database = deps.database
    try:
        # The 2 s deadline covers only the deterministic stage
        # (embed + FTS + KNN + fusion). The relevance judge is a
        # generation call and MUST NOT run inside it: with the judge
        # in-deadline, broad questions (more candidates, longer judge
        # prompt) timed out and injected nothing, which read as
        # "memory only works when I complain".
        found = await asyncio.wait_for(
            retrieval.search(
                database,
                deps.llm,
                queries=route.retrieval_queries,
                settings=settings.memory.model_copy(update={"relevance_judge_enabled": False}),
                token_budget=settings.context.retrieval,
                query_prefix=settings.embeddings.query_prefix,
                allowed_sensitivity=(
                    {"public", "personal", "sensitive"}
                    if contains_sensitive_topic(*route.retrieval_queries)
                    else None
                ),
                lifecycle=settings.lifecycle,
                partition=partition,
            ),
            timeout=RETRIEVAL_DEADLINE_S,
        )
    except Exception as error:
        _record_degraded_retrieval(
            database,
            trace_id=trace_id,
            session_id=session_id,
            reason="timeout" if isinstance(error, TimeoutError) else "error",
        )
        return []

    if settings.memory.relevance_judge_enabled and found:
        try:
            found = await asyncio.wait_for(
                retrieval.judge_relevance(
                    deps.llm,
                    database=database,
                    queries=route.retrieval_queries,
                    candidates=found,
                ),
                timeout=JUDGE_DEADLINE_S,
            )
        except Exception as error:
            # Fail open: the budgeted pre-judge candidates inject
            # unjudged. A rare precision lapse is recoverable in
            # review; silently answering without memory is not.
            _record_degraded_retrieval(
                database,
                trace_id=trace_id,
                session_id=session_id,
                reason="judge_timeout" if isinstance(error, TimeoutError) else "judge_error",
            )
    # The subject key travels with the value: a bare value like
    # "South Korea" or "July 16, 1996" is ambiguous next to the
    # question, and the model is instructed not to guess
    # (measured live: bare 4/6 vs keyed 6/6 correct recalls).
    rendered = retrieval.context_contents(database, [item.memory for item in found])
    return [
        ContextItem("retrieved_memory", item.memory.memory_id, rendered[item.memory.memory_id])
        for item in found
    ]


def _assemble_messages(
    deps: TurnDeps,
    *,
    settings: Settings,
    route: RouteDecision,
    session: sessions.Session,
    turns: list[Any],
    retrieved: list[ContextItem],
    message: str,
    auto_task: bool,
    own_tasks: list[ContextItem],
) -> list[Any]:
    # Every context block below is scoped to the session's partition.
    core_value = core.served(deps.database, partition=session.partition)
    summary_value = summaries.latest(deps.database, session.session_id)
    # Composed, not selected. Local tools and task origination are independent
    # capabilities and a turn can have both; an if/elif could name only one,
    # and once tools became universal (2026-08-09) that silently dropped the
    # task instruction — production answered "check a weather app", the one
    # sentence NO_TOOLS_CLAUSE exists to prevent.
    # OWN_TASKS_CLAUSE left message 0 (2026-08-31): it describes session state,
    # and rewriting a static clause the moment a session's first task completes
    # cold-prefills the whole system-message prefix. It rides as task_guidance
    # instead, next to the own-task blocks it describes.
    clauses = []
    if route.candidate_tools:
        clauses.append(TOOLS_OFFERED_CLAUSE)
    if auto_task:
        clauses.append(AUTO_TASK_CLAUSE)
    tool_clause = "\n\n".join(clauses) if clauses else NO_TOOLS_CLAUSE
    return assemble(
        settings=settings.context,
        system_prompt=f"{SYSTEM_PROMPT}\n{tool_clause}\n\n{grounding_block()}",
        tool_schemas=deps.registry.schemas(route.candidate_tools),
        core_memory=(
            ContextItem("core_memory", f"core_{core_value.version}", core_value.content)
            if core_value
            else None
        ),
        session_summary=(
            ContextItem("session_summary", summary_value.summary_id, summary_value.content)
            if summary_value
            else None
        ),
        task_results=own_tasks,
        task_guidance=OWN_TASKS_CLAUSE if own_tasks else None,
        recent_turns=[{"role": turn.role, "content": turn.content} for turn in turns],
        retrieved_memories=retrieved,
        current_instant=current_instant_block(),
        current_request=message,
    )


async def run_turn(
    deps: TurnDeps,
    request: TurnRequest,
    *,
    session: sessions.Session,
    turns: list[Any],
    trace_id: str,
    emit: Emit,
) -> tuple[str, dict[str, Any]]:
    """The whole turn, once. Both delivery paths call this and nothing else.

    Lifted out of the route handler when streaming arrived: a second copy of
    this pipeline is exactly the parallel path the house rules forbid, and it
    would drift from the commit contract inside one milestone.
    """
    database = deps.database
    settings = deps.settings
    route = decide(request.message)
    retrieved: list[ContextItem] = []
    if route.use_retrieval:
        retrieved = await _retrieve(
            deps,
            route=route,
            partition=session.partition,
            trace_id=trace_id,
            session_id=session.session_id,
        )
    # A task is worth a control call even with no tools offered; "hi" is
    # not. The extraction prefilter already draws that line, so the cost of
    # origination stays off the shortest turns.
    auto_task = settings.chat.auto_task and not is_transient_smalltalk(request.message)

    own_tasks = [
        ContextItem("task_result", task.task_id, _render_own_task(task))
        for task in tasks.session_tasks(database, session.session_id)
    ]

    messages = _assemble_messages(
        deps,
        settings=settings,
        route=route,
        session=session,
        turns=turns,
        retrieved=retrieved,
        message=request.message,
        auto_task=auto_task,
        own_tasks=own_tasks,
    )

    originated: dict[str, Any] | None = None

    async def originate() -> Origination:
        """Create the task this turn asked for, then wait for it.

        The cap is enforced here rather than in the prompt: a limit the
        model is merely told about is not a limit. The goal is
        ``request.message`` and nothing else — see DECISIONS.md 2026-08-09.
        """
        in_flight = tasks.count_in_flight_for_session(database, session.session_id)
        if in_flight >= settings.chat.auto_task_max_per_session:
            return Origination(
                reply=(
                    f"{in_flight} tasks from this conversation are still running, which is "
                    "the limit. Ask me again once one of them finishes, or start a new "
                    "conversation."
                )
            )
        task = tasks.create(
            database,
            goal=request.message,
            budgets=settings.agent.budget_snapshot(),
            session_id=session.session_id,
            trace_id=trace_id,
        )
        with transaction(database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session.session_id,
                event_type="chat_task_originated",
                payload={"task_id": task.task_id},
            )
        nonlocal originated
        originated = {"task_id": task.task_id, "goal": task.goal}
        # Emit only on change, and only the projection `_task_progress` allows.
        # A frame per poll would be 180 identical frames across one wait.
        last: dict[str, Any] = {}

        def on_change(current: Any) -> None:
            nonlocal last
            frame = _task_progress(database, current)
            if frame == last:
                return
            # The goal rides the first frame only, and is compared out: with it
            # in the comparison, dropping it made frame two differ from frame
            # one and emit a second `queued` that said nothing new.
            emit("task", frame if last else {**frame, "goal": current.goal})
            last = frame

        task = await _await_task(
            deps,
            task_id=task.task_id,
            deadline_s=settings.chat.inline_task_wait_s,
            on_change=on_change,
        )
        if not _is_settled(task):
            return Origination(
                reply=(
                    f"I started a task for that: {task.task_id}. It's still running — "
                    "ask me again in a moment and I'll tell you what it found."
                )
            )
        # Finished, parked, or dead: whichever it is, the model is told
        # from the durable row and says it in its own words this turn.
        return Origination(observation=_render_own_task(task))

    reply = await generate_response(
        deps.llm,
        database,
        messages=messages,
        trace_id=trace_id,
        session_id=session.session_id,
        request_control=bool(route.candidate_tools) or auto_task,
        candidate_tools=route.candidate_tools,
        gateway=deps.gateway,
        start_task=originate if auto_task else None,
        max_tool_rounds=settings.chat.max_tool_rounds,
        emit=emit,
    )

    try:
        commit = sessions.commit_turn(
            database,
            session_id=session.session_id,
            expected_version=session.version,
            user_content=request.message,
            assistant_content=reply,
            trace_id=trace_id,
            injected_memory_ids=[item.source_id for item in retrieved],
        )
    except sessions.VersionConflict:
        return (
            "error",
            {
                "detail": "session changed while the response was generated; retry",
                "status": 409,
                "trace_id": trace_id,
            },
        )
    except Exception as error:  # §6.1: any storage failure → 500 + trace_id, nothing partial
        # The store is the failing component here, so the event table is
        # exactly the channel that may be unavailable: log to stderr.
        fields = describe_error(error)
        _log.error(
            "turn commit failed for trace %s (%s): %s",
            trace_id,
            fields["error_type"],
            fields["error_detail"],
        )
        return ("error", {"detail": "storage failure", "status": 500, "trace_id": trace_id})

    # Only now, after `commit_turn` returned, may the reply be
    # named on the wire. This is the §5.1 biconditional: visible if and
    # only if durable.
    return (
        "turn",
        {
            "session_id": session.session_id,
            "turn_id": commit.assistant_turn.turn_id,
            "response": reply,
            "trace_id": trace_id,
            "task": originated,
        },
    )
