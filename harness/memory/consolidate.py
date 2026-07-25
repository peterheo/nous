"""Rebuild the versioned core digest from currently valid memories."""

from __future__ import annotations

import difflib

from harness.config import LifecycleSettings, estimate_tokens
from harness.llm.client import LLMProvider, Message
from harness.memory import secrets
from harness.store import core, events, memories
from harness.store.db import Database, transaction


def changed_fraction(old: str, new: str) -> float:
    old_lines = old.splitlines()
    new_lines = new.splitlines()
    if not old_lines:
        return 0.0
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return (max(len(old_lines), len(new_lines)) - matched) / max(len(old_lines), len(new_lines), 1)


def _diff(old: str, new: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile="core_previous",
            tofile="core_candidate",
            lineterm="",
        )
    )


def _within_budget(generated: str, pinned_values: list[str], token_budget: int) -> str:
    pinned_lines = list(
        dict.fromkeys(line for value in pinned_values for line in value.splitlines() if line)
    )
    generated_lines = [line for line in generated.splitlines() if line not in pinned_lines]
    selected = list(pinned_lines)
    if estimate_tokens("\n".join(selected)) > token_budget:
        raise ValueError("pinned memories exceed the core-memory token budget")
    for line in generated_lines:
        candidate = "\n".join([*selected, line])
        if estimate_tokens(candidate) > token_budget:
            break
        selected.append(line)
    return "\n".join(selected)


async def run(
    database: Database,
    llm: LLMProvider,
    *,
    token_budget: int,
    large_diff_fraction: float,
    trace_id: str,
    lifecycle: LifecycleSettings | None = None,
    partition: str = "personal",
) -> core.CoreMemory:
    # External memories have no automatic path to core. Promotion is a human
    # review resolution owned by Phase 7, never consolidation input.
    current_memories = memories.list_core_eligible(database, partition=partition)
    pinned = [memory.value for memory in current_memories if memory.pinned_by_user]
    facts = (
        "\n".join(f"- [{memory.subject_key}] {memory.value}" for memory in current_memories)
        or "(no current memories)"
    )
    messages: list[Message] = [
        {
            "role": "system",
            "content": (
                "Rebuild a concise personal-assistant core digest from the supplied current "
                "memories. Return plain text only. Do not add unsupported facts. Preserve every "
                "section marked PINNED verbatim."
            ),
        },
        {
            "role": "user",
            "content": (
                f"[TOKEN BUDGET]\n{token_budget}\n\n"
                f"[PINNED VERBATIM]\n{chr(10).join(pinned) or '(none)'}\n\n"
                f"[CURRENT MEMORIES]\n{facts}"
            ),
        },
    ]
    generated = (await llm.chat(messages)).strip()
    content = _within_budget(generated, pinned, token_budget)
    match = secrets.check(content)
    if match is not None:
        with transaction(database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                event_type="secret_rejected",
                payload={"pattern": match.pattern},
            )
        raise ValueError("core memory rejected by secret policy")
    # Phase 8 §6.3: contradiction detection rides the existing consolidation
    # pass. It never touches the core rebuild and is inert while disabled.
    if lifecycle is not None and lifecycle.enabled:
        from harness.memory.contradiction import detect_and_digest

        await detect_and_digest(database, llm, settings=lifecycle, trace_id=trace_id)
    previous = core.served(database, partition=partition)
    old_content = previous.content if previous else ""
    fraction = changed_fraction(old_content, content)
    pending_review = previous is not None and fraction > large_diff_fraction
    return core.write(
        database,
        content=content,
        diff=_diff(old_content, content),
        created_by="consolidation",
        pending_review=pending_review,
        trace_id=trace_id,
        partition=partition,
    )
