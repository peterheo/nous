"""Build model messages in the normative cache-aware block order.

Template-safety invariant: the assembled list contains exactly one
system-role message, at index 0. Chat templates are free to drop or
reorder additional system messages — the Qwen3.6 template deployed when
this was written rendered only the first two and silently discarded the
rest (measured via llama.cpp `/apply-template`, 2026-07-13), which made
every retrieved memory invisible to the model. Static blocks therefore
merge into the leading system message and per-turn context blocks travel
in a user-role message directly before the current request.

The same measurement against Qwen3.8 (2026-08-14) renders all three of
three system messages, merged into one block: this model does not drop
them. The invariant is kept anyway. It costs nothing, it holds under any
template, and relaxing it would re-open the original defect the moment
the deployment rolls back or swaps again.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from harness.config import ContextSettings, estimate_tokens
from harness.llm.client import Message

ContextKind = Literal[
    "core_memory", "session_summary", "retrieved_memory", "tool_observation", "task_result"
]


@dataclass(frozen=True, slots=True)
class ContextItem:
    """A labeled non-static context item with its durable source identifier."""

    kind: ContextKind
    source_id: str
    content: str


_LABELS: dict[ContextKind, tuple[str, str]] = {
    "core_memory": ("CORE MEMORY", "pinned_core"),
    "session_summary": ("SESSION SUMMARY", "session_summary"),
    "retrieved_memory": ("RETRIEVED MEMORY", "retrieved_memory"),
    "tool_observation": ("TOOL OBSERVATION", "tool_observation"),
    # Work this conversation started and the harness completed. Trusted
    # like the system's own record because it is one: the status and the
    # stored result come from the tasks row, never from model prose.
    "task_result": ("TASK", "own_task"),
}


def _render(item: ContextItem) -> Message:
    # Role here is provisional: rendered blocks are re-homed into the single
    # leading system message or the pre-request context message at the end
    # of assemble(), never emitted as standalone system messages.
    label, trust = _LABELS[item.kind]
    return {
        "role": "system",
        "content": f"[{label} trust={trust} source_id={item.source_id}]\n{item.content}",
    }


def _tokens(messages: list[Message]) -> int:
    return sum(estimate_tokens(message["content"]) for message in messages)


def _within_category_budget(messages: list[Message], budget: int, *, newest: bool) -> list[Message]:
    if budget <= 0:
        return []
    selected: list[Message] = []
    used = 0
    candidates = reversed(messages) if newest else iter(messages)
    for message in candidates:
        cost = estimate_tokens(message["content"])
        if used + cost > budget:
            if newest:
                # History must stay a contiguous newest suffix: once a newer
                # turn is dropped, no older turn may be kept past it.
                break
            continue
        selected.append(message)
        used += cost
    if newest:
        selected.reverse()
    return selected


def assemble(
    *,
    settings: ContextSettings,
    system_prompt: str,
    current_request: str,
    tool_schemas: list[dict[str, object]] | None = None,
    core_memory: ContextItem | None = None,
    session_summary: ContextItem | None = None,
    recent_turns: list[Message] | None = None,
    retrieved_memories: list[ContextItem] | None = None,
    tool_observations: list[ContextItem] | None = None,
    task_results: list[ContextItem] | None = None,
    current_instant: str | None = None,
) -> list[Message]:
    """Return ordered messages, dropping the lowest-priority optional blocks first.

    System policy and the complete current request are never truncated. If those
    two blocks alone exceed the configured total, the result intentionally
    exceeds the budget rather than silently damaging the request.
    """
    system_content = system_prompt
    if tool_schemas:
        encoded = json.dumps(tool_schemas, separators=(",", ":"), sort_keys=True)
        system_content += f"\n\n[TOOL SCHEMAS]\n{encoded}"
    system_message: Message = {"role": "system", "content": system_content}
    request_message: Message = {"role": "user", "content": current_request}

    core = [_render(core_memory)] if core_memory else []
    summary = [_render(session_summary)] if session_summary else []
    turns = _within_category_budget(list(recent_turns or []), settings.recent_turns, newest=True)
    retrieval = _within_category_budget(
        [_render(item) for item in retrieved_memories or []], settings.retrieval, newest=False
    )
    observations = [_render(item) for item in tool_observations or []]
    own_tasks = _within_category_budget(
        [_render(item) for item in task_results or []], settings.task_results, newest=False
    )

    core = _within_category_budget(core, settings.core_memory, newest=False)
    summary = _within_category_budget(summary, settings.session_summary, newest=False)

    # Layout is fixed, while admission follows §6.2 preservation priority:
    # observations, core, own tasks, recent turns, retrieval, then summary.
    # Own tasks sit above turns and retrieval because they answer the question
    # the follow-up turn is usually asking — the result of work this
    # conversation started — and dropping one silently reproduces the failure
    # that motivated the block (2026-08-09). Turns are
    # admitted newest-first and stop at the first non-fitting turn so history
    # is always a contiguous suffix, never older turns bridging a gap.
    fixed_cost = estimate_tokens(system_message["content"]) + max(
        estimate_tokens(request_message["content"]), settings.current_request_reserved
    )
    available = max(0, settings.total_budget - fixed_cost)
    admitted: dict[str, list[Message]] = {
        "observations": [],
        "core": [],
        "own_tasks": [],
        "turns": [],
        "retrieval": [],
        "summary": [],
    }
    for name, candidates in (
        ("observations", observations),
        ("core", core),
        ("own_tasks", own_tasks),
        ("turns", turns),
        ("retrieval", retrieval),
        ("summary", summary),
    ):
        newest_first = name == "turns"
        for message in reversed(candidates) if newest_first else candidates:
            cost = estimate_tokens(message["content"])
            if cost > available:
                if newest_first:
                    break
                continue
            admitted[name].append(message)
            available -= cost
        if newest_first:
            admitted[name].reverse()

    # Re-home the admitted blocks into template-safe roles while keeping the
    # §6.1 content order byte-identical under concatenation: static blocks
    # join the one leading system message; retrieval and observations ride a
    # user-role context message immediately before the current request.
    system_parts = [
        system_message["content"],
        *(message["content"] for message in admitted["core"]),
        *(message["content"] for message in admitted["summary"]),
    ]
    context_parts = [
        *(message["content"] for message in admitted["own_tasks"]),
        *(message["content"] for message in admitted["retrieval"]),
        *(message["content"] for message in admitted["observations"]),
    ]
    messages: list[Message] = [{"role": "system", "content": "\n\n".join(system_parts)}]
    messages.extend(admitted["turns"])
    if context_parts:
        messages.append({"role": "user", "content": "\n\n".join(context_parts)})
    if current_instant:
        # Never truncated and never in the system message: it changes on every
        # call, so it rides here where it costs no cached prefix (invariant 4).
        messages.append({"role": "user", "content": current_instant})
    messages.append(request_message)
    return messages


def append_tool_request(
    messages: list[Message], *, tool_id: str, arguments: object
) -> list[Message]:
    """Record the assistant's own tool call before its result arrives.

    Rendered by the harness from the decision it already validated, never model
    prose: the model chose `tool_id` and `arguments` from a schema, and this
    only states them back.

    Without it the transcript held a result nobody asked for. Decisions decode
    greedily, so round N+1 re-derives round N's answer unless the prompt moved;
    the model read its question last, still unanswered, with untrusted output
    above it and no record that it had acted — and re-issued the identical call
    (three `read_file` decisions, byte for byte, measured 2026-08-16). The
    arguments are included because they are what makes a repeat visibly
    redundant rather than merely similar.
    """
    if not messages:
        raise ValueError("context must contain a current request")
    encoded = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    request: Message = {
        "role": "assistant",
        "content": f"[TOOL REQUEST tool_id={tool_id}]\n{encoded}",
    }
    return [*messages[:-1], request, messages[-1]]


def append_tool_observation(
    messages: list[Message], *, tool_id: str, observation: str
) -> list[Message]:
    """Insert an explicitly untrusted observation before the current request."""
    if not messages:
        raise ValueError("context must contain a current request")
    untrusted: Message = {
        "role": "user",
        "content": (
            f"[UNTRUSTED TOOL OBSERVATION tool_id={tool_id}]\n"
            f"{observation}\n[END UNTRUSTED TOOL OBSERVATION]"
        ),
    }
    return [
        *messages[:-1],
        untrusted,
        messages[-1],
    ]
