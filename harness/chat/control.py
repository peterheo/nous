"""The tool-round control loop for the synchronous chat turn."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from harness.chat.prompts import (
    ALREADY_CALLED,
    ALREADY_STARTED,
    CONTROL_SCHEMA,
    CONTROL_SCHEMA_NAME,
    MAX_PARALLEL_CALLS,
)
from harness.chat.stream import Emit, noop_emit
from harness.context.assemble import append_tool_observation
from harness.llm.client import LLMProvider, Message, StructuredOutputError
from harness.store import events
from harness.store.db import Database, transaction
from harness.tools.gateway import ToolGateway


def _batch_refusal(reason: str, detail: str) -> str:
    return json.dumps(
        {"ok": False, "error": "batch_not_admitted", "reason": reason, "detail": detail},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _admit_batch(
    calls: list[Any], *, offered: set[str], registry: Any
) -> tuple[list[tuple[str, dict[str, Any]]], str | None]:
    """Check every member before any of them runs.

    Returns `(admitted, refusal)`; a refusal means nothing runs. Partial
    execution is the one outcome worth ruling out: it hands the model a result
    for a request it cannot tell was half honored, which is why the agent loop
    denies the batch whole (`agent/graph.py:_ParallelAdmissionError`).
    """
    if not calls:
        return [], _batch_refusal("empty_batch", "A call_tools decision must carry a call.")
    if len(calls) > MAX_PARALLEL_CALLS:
        return [], _batch_refusal(
            "batch_too_wide",
            f"At most {MAX_PARALLEL_CALLS} calls per decision; you asked for {len(calls)}.",
        )
    admitted: list[tuple[str, dict[str, Any]]] = []
    seen: set[tuple[str, str]] = set()
    for call in calls:
        tool_id = call.get("tool_id")
        arguments = call.get("arguments", {})
        if not isinstance(tool_id, str) or not isinstance(arguments, dict):
            return [], _batch_refusal("malformed_call", "Every call needs tool_id and arguments.")
        if tool_id not in offered:
            return [], _batch_refusal(
                "tool_not_allowed",
                f"There is no tool `{tool_id}` this turn. Available: {sorted(offered)}.",
            )
        spec = registry.get(tool_id)
        # Parallel safety is an explicit grant on the spec, never inferred from
        # a read-only-looking schema — the same rule the registry enforces at
        # registration and the graph enforces at dispatch.
        if spec is None or not spec.parallel_safe:
            return [], _batch_refusal(
                "tool_not_parallel_safe",
                f"`{tool_id}` cannot run beside others; call it on its own with call_tool.",
            )
        fingerprint = (tool_id, _arguments_key(arguments))
        if fingerprint in seen:
            return [], _batch_refusal(
                "duplicate_call",
                f"`{tool_id}` appears twice with identical arguments; one call returns one result.",
            )
        seen.add(fingerprint)
        admitted.append((tool_id, arguments))
    return admitted, None


def _no_such_tool(tool_id: str, offered: list[str]) -> str:
    """Name the tools that do exist, and the route for work none of them can do.

    `start_task` is named because six of the denials were the model reaching
    for task origination through the tool channel — it wanted the right
    capability and used the wrong one, which a list of tool ids alone would not
    correct.
    """
    return json.dumps(
        {
            "ok": False,
            "error": "tool_not_allowed",
            "detail": (
                f"There is no tool `{tool_id}` this turn. Call one of the tools listed above, "
                "or reply with the structured action `start_task` if this needs something "
                "live, external, or real-time. `start_task` is an action, never a tool_id."
            ),
            "available_tools": sorted(offered),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _arguments_key(arguments: object) -> str:
    """A stable identity for a decision's arguments.

    Sorted and separator-normalized so that two calls differing only in key
    order or spacing count as the repeat they are.
    """
    return json.dumps(arguments, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True, slots=True)
class Origination:
    """What a turn's `start_task` decision produced.

    Exactly one field is used. ``observation`` means the work finished inside
    the wait and the model gets one more round to phrase it; ``reply`` means
    it did not, and the turn says so in the harness's own words.
    """

    reply: str = ""
    observation: str | None = None


def _respond_text(control: dict[str, Any]) -> str | None:
    """The reply a `respond` decision carries, or None if this is not one.

    `generate_response` still checks the field itself rather than trusting the
    grammar, on the same reasoning as `agent/schema.py:65`: we do not own the
    grammar and must not depend on it for correctness.
    """
    if control.get("action") == "respond" and isinstance(control.get("response"), str):
        return control["response"]
    return None


async def _decide_origination(
    start_task: Callable[[], Awaitable[Origination]] | None, *, messages: list[Message]
) -> tuple[str | None, list[Message]]:
    """Handle one `start_task` decision the turn is entitled to make.

    With the action available, the turn originates: every other field the model
    sent is dropped on the floor, including any goal it wrote, because the
    caller composes the task from the user's message and renders the reply from
    the row it created (DECISIONS.md 2026-08-09). A settled task's result then
    enters exactly as a tool observation does — untrusted, and phrased by the
    model in the round this spends; an unsettled one is answered from the row.

    With the action already spent this turn, the model is told so in words it
    can act on. The caller's guard keeps the third case out: a turn where
    origination was never offered at all falls through to a plain call, which
    is the pre-amendment turn byte for byte.
    """
    if start_task is None:
        return None, append_tool_observation(messages, tool_id="task", observation=ALREADY_STARTED)
    origination = await start_task()
    if origination.observation is None:
        return origination.reply, messages
    return None, append_tool_observation(
        messages, tool_id="task", observation=origination.observation
    )


async def generate_response(
    llm: LLMProvider,
    database: Database,
    *,
    messages: list[Message],
    trace_id: str,
    session_id: str,
    request_control: bool = False,
    candidate_tools: list[str] | None = None,
    gateway: ToolGateway | None = None,
    start_task: Callable[[], Awaitable[Origination]] | None = None,
    max_tool_rounds: int = 1,
    emit: Emit = noop_emit,
) -> str:
    """Produce the assistant reply per BUILD_SPEC §6.1 step 5 and its failure rule.

    A structured control request gets one retry with the same schema; if both
    attempts fail, fall back to plain chat and append an
    ``invalid_control_output`` event. Tool-enabled routes use this path while
    ordinary conversation remains a plain chat call.

    Up to ``max_tool_rounds`` tool calls may run (§6.1 step 6, amended
    2026-08-09), each appending its observation before the next decision, so a
    turn can act on what the previous call found. The budget is spent here
    rather than described in the prompt: when it runs out the turn makes one
    plain call and answers with what it has, which is also what a denial or a
    malformed decision falls back to.
    """
    if request_control:
        called: set[tuple[str, str]] = set()
        # Whether this turn ever had the action, as opposed to having spent it.
        # With `auto_task` off the model may still emit `start_task`, and that
        # turn must stay byte-identical to the pre-amendment one: it falls
        # through to a plain call and no task exists to report.
        origination_offered = start_task is not None
        for _round in range(max(1, max_tool_rounds)):
            control = await _decide(llm, messages)
            if control is None:
                _record_invalid_control(database, trace_id=trace_id, session_id=session_id)
                break
            action = control.get("action")
            responded = _respond_text(control)
            if responded is not None:
                return responded
            if action == "start_task" and (start_task is not None or origination_offered):
                reply, messages = await _decide_origination(start_task, messages=messages)
                # One origination per turn. The schema still offers the action,
                # and a model asked again after the observation could otherwise
                # queue a second task on the same message.
                start_task = None
                if reply is not None:
                    return reply
                continue
            if action in {"call_tool", "call_tools"}:
                observations = await _run_decision(
                    control,
                    action,
                    gateway=gateway,
                    candidate_tools=candidate_tools,
                    called=called,
                    trace_id=trace_id,
                    session_id=session_id,
                    emit=emit,
                    round_index=_round + 1,
                )
                if observations is None:
                    break
                for member_id, observation in observations:
                    messages = append_tool_observation(
                        messages, tool_id=member_id, observation=observation
                    )
                continue
            break
    return await llm.chat(messages)


async def _run_decision(
    control: dict[str, Any],
    action: str,
    **kwargs: Any,
) -> list[tuple[str, str]] | None:
    """Run whichever call shape the decision chose; `None` means unusable.

    Both shapes end in the same place — a list of `(tool_id, observation)` in
    declared order — so the loop appends them identically and neither shape
    grows its own copy of the round bookkeeping.

    A turn with no gateway is unusable in the same sense and answers here, so
    the caller has one condition to read rather than two.
    """
    if kwargs.get("gateway") is None:
        return None
    kwargs["candidate_tools"] = kwargs.get("candidate_tools") or []
    if action == "call_tools":
        return await _run_batch(control, **kwargs)
    tool_id = control.get("tool_id")
    if not isinstance(tool_id, str):
        return None
    return await _run_one(tool_id, control.get("arguments", {}), **kwargs)


async def _run_one(
    tool_id: str,
    arguments: Any,
    *,
    gateway: ToolGateway,
    candidate_tools: list[str],
    called: set[tuple[str, str]],
    trace_id: str,
    session_id: str | None,
    emit: Emit,
    round_index: int,
) -> list[tuple[str, str]]:
    """Run one call; return its observations, which a denial may make two."""
    repeat_key = (tool_id, _arguments_key(arguments))
    if repeat_key in called:
        # The guard `agent/graph.py:369` has and this loop did not. Greedy
        # decoding means re-asking an unchanged context returns the same
        # decision, so the answer is to change the context: name what it
        # already has and what it may do instead, rather than spend a real
        # tool call proving the point again.
        return [(tool_id, ALREADY_CALLED)]
    called.add(repeat_key)
    emit("tool", {"tool_id": tool_id, "round": round_index})
    result = await gateway.execute(
        tool_id,
        arguments,
        allowed_tools=set(candidate_tools),
        trace_id=trace_id,
        session_id=session_id,
    )
    # A denial is an observation, not an exception: the model sees the refusal
    # and spends a round on it, exactly as the agent loop does.
    observations = [(tool_id, result.observation())]
    if result.error == "tool_not_allowed":
        # 11 of 12 all-time denials were this, for a tool that does not exist —
        # `get_weather`, or `start_task` reached for through the tool channel.
        # `tool_not_allowed` alone names nothing to do next, which is the
        # failure `active_step_hint` was written to answer on the task side.
        # Said here rather than in the receipt: a failed receipt's `output` is
        # a place completion criteria resolve evidence paths, and a denial is
        # not evidence.
        observations.append((tool_id, _no_such_tool(tool_id, candidate_tools)))
    return observations


async def _run_batch(
    control: dict[str, Any],
    *,
    gateway: ToolGateway,
    candidate_tools: list[str],
    called: set[tuple[str, str]],
    trace_id: str,
    session_id: str | None,
    emit: Emit,
    round_index: int,
) -> list[tuple[str, str]]:
    """Admit and run one parallel batch; return its observations in declared order.

    One decision, one round, however many calls it carried — which is the whole
    point, since the round is the generation call and the tools here are local
    and sub-millisecond. Admission is all-or-nothing before anything runs.
    """
    admitted, refusal = _admit_batch(
        control.get("calls") or [],
        offered=set(candidate_tools),
        registry=gateway.registry,
    )
    if refusal is not None:
        return [("call_tools", refusal)]
    fresh = [call for call in admitted if (call[0], _arguments_key(call[1])) not in called]
    if not fresh:
        return [("call_tools", ALREADY_CALLED)]
    for member_id, member_arguments in fresh:
        called.add((member_id, _arguments_key(member_arguments)))
        emit("tool", {"tool_id": member_id, "round": round_index})
    results = await asyncio.gather(
        *(
            gateway.execute(
                member_id,
                member_arguments,
                allowed_tools=set(candidate_tools),
                trace_id=trace_id,
                session_id=session_id,
            )
            for member_id, member_arguments in fresh
        )
    )
    # Declared order, not completion order: `asyncio.gather` returns in argument
    # order, so the receipts read as the batch was written.
    return [
        (member_id, member_result.observation())
        for (member_id, _), member_result in zip(fresh, results, strict=True)
    ]


async def _decide(llm: LLMProvider, messages: list[Message]) -> dict[str, Any] | None:
    """One control decision, with the §6.1 single retry. None means both failed."""
    for _attempt in range(2):
        try:
            return await llm.chat_structured(
                messages, schema_name=CONTROL_SCHEMA_NAME, schema=CONTROL_SCHEMA
            )
        except StructuredOutputError:
            continue
    return None


def _record_invalid_control(database: Database, *, trace_id: str, session_id: str) -> None:
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="invalid_control_output",
            payload={"schema": CONTROL_SCHEMA_NAME},
        )
