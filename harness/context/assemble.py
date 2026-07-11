"""Build model messages in the normative cache-aware block order."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from harness.config import ContextSettings, estimate_tokens
from harness.llm.client import Message

ContextKind = Literal["core_memory", "session_summary", "retrieved_memory", "tool_observation"]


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
}


def _render(item: ContextItem) -> Message:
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

    core = _within_category_budget(core, settings.core_memory, newest=False)
    summary = _within_category_budget(summary, settings.session_summary, newest=False)

    # Layout is fixed, while admission follows §6.2 preservation priority:
    # observations, core, recent turns, retrieval, then summary. Turns are
    # admitted newest-first and stop at the first non-fitting turn so history
    # is always a contiguous suffix, never older turns bridging a gap.
    fixed_cost = estimate_tokens(system_message["content"]) + max(
        estimate_tokens(request_message["content"]), settings.current_request_reserved
    )
    available = max(0, settings.total_budget - fixed_cost)
    admitted: dict[str, list[Message]] = {
        "observations": [],
        "core": [],
        "turns": [],
        "retrieval": [],
        "summary": [],
    }
    for name, candidates in (
        ("observations", observations),
        ("core", core),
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

    return [
        system_message,
        *admitted["core"],
        *admitted["summary"],
        *admitted["turns"],
        *admitted["retrieval"],
        *admitted["observations"],
        request_message,
    ]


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
