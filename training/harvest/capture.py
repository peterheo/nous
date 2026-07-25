"""Real-assembly capture: turn a harvested user turn into an authentic training
input, redacted per §3.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md §3 step 2. The
whole point is fidelity WITHOUT drift: the training input is built by the same
harness assembly the model sees at inference (`build_extraction_messages`), so
this module must never re-hardcode that format.

Order (matches §3): redact the user-derived content FIRST (sensitive-exclude ->
secret-drop -> abstract), then wrap the abstracted content in the pristine,
harness-authored assembly. For extraction the user turn is the only
user-derived part, so redact-then-assemble fully covers the example. Call sites
that embed user data INTO the system/context (control/plan/decision/relevance)
must redact those embedded parts too and are staged separately.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal

from harness.agent.context import assemble_agent_context
from harness.api.app import (
    NO_TOOLS_CLAUSE,
    SYSTEM_PROMPT,
    TOOLS_OFFERED_CLAUSE,
)
from harness.config import ContextSettings
from harness.context.assemble import ContextItem, assemble
from harness.llm.client import Message
from harness.memory.extraction import build_extraction_messages
from harness.memory.retrieval import build_relevance_messages
from harness.router.rules import is_transient_smalltalk
from harness.store.tasks import PlanStep, Task, canonical_json
from harness.temporal import grounding_block
from training.harvest.redact import HarvestOutcome, process

Processor = Callable[[str], HarvestOutcome]


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """Outcome of capturing one turn for one call site.

    ``messages`` is the redacted, authentic-assembly INPUT side only. The target
    (the corrected ideal output) is produced by the later labeling stage, never
    by the failing production model.
    """

    kept: bool
    reason: str  # "" when kept; else "smalltalk" | "sensitive:<cat>" | "secret:<pattern>"
    call_site: str
    messages: list[Message] | None
    abstractions: int


def capture_extraction(
    user_content: str,
    *,
    source_kind: str = "session",
    processor: Processor = process,
) -> CaptureResult:
    """Capture an extraction training input from one harvested user turn.

    Mirrors the real extractor's smalltalk skip (those turns never reach the
    model, so there is no inference example to match), then applies §3 and wraps
    the abstracted content in the genuine ``build_extraction_messages`` shape.
    """
    if is_transient_smalltalk(user_content):
        return CaptureResult(False, "smalltalk", "extraction", None, 0)
    outcome = processor(user_content)
    if not outcome.kept:
        return CaptureResult(False, outcome.reason, "extraction", None, 0)
    messages = build_extraction_messages(outcome.content, source_kind=source_kind)
    return CaptureResult(True, "", "extraction", messages, outcome.abstractions)


# Candidate fields that are user-derived free text and must be redacted. The
# rest (memory_id, trust_tier, provenance) are ids/labels, not user content.
_REDACTED_CANDIDATE_FIELDS = ("subject_key", "value")


def capture_relevance(
    queries: list[str],
    candidates: list[dict],
    *,
    processor: Processor = process,
) -> CaptureResult:
    """Capture a relevance training input from real queries + candidate memories.

    Redacts the user-derived parts (each query, and each candidate's subject_key
    and value) BEFORE assembling through the harness's own
    ``build_relevance_messages``. Fail-closed: if ANY query or candidate field is
    sensitive-tier or holds a secret, the whole example is dropped — a filtered
    candidate set would change the decision the example teaches.
    """
    abstractions = 0

    def _clean(text: str) -> HarvestOutcome | None:
        nonlocal abstractions
        outcome = processor(text)
        if not outcome.kept:
            return None
        abstractions += outcome.abstractions
        return outcome

    clean_queries: list[str] = []
    for query in queries:
        cleaned = _clean(query)
        if cleaned is None:
            return CaptureResult(False, _drop_reason(query, processor), "relevance", None, 0)
        clean_queries.append(cleaned.content)

    clean_candidates: list[dict] = []
    for candidate in candidates:
        new_candidate = dict(candidate)
        for field in _REDACTED_CANDIDATE_FIELDS:
            if field in new_candidate:
                cleaned = _clean(str(new_candidate[field]))
                if cleaned is None:
                    return CaptureResult(
                        False,
                        _drop_reason(str(new_candidate[field]), processor),
                        "relevance",
                        None,
                        0,
                    )
                new_candidate[field] = cleaned.content
        clean_candidates.append(new_candidate)

    payload = {"queries": clean_queries, "candidates": clean_candidates}
    return CaptureResult(True, "", "relevance", build_relevance_messages(payload), abstractions)


def _drop_reason(text: str, processor: Processor = process) -> str:
    """Recompute the drop reason for a rejected field (sensitive vs secret)."""
    return processor(text).reason


class _DropExampleError(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason


def _clean_text(text: str, processor: Processor, counter: list[int]) -> str:
    outcome = processor(text)
    if not outcome.kept:
        raise _DropExampleError(outcome.reason)
    counter[0] += outcome.abstractions
    return outcome.content


def _clean_item(
    item: ContextItem | None,
    *,
    processor: Processor,
    counter: list[int],
) -> ContextItem | None:
    if item is None:
        return None
    return replace(item, content=_clean_text(item.content, processor, counter))


def _clean_items(
    items: list[ContextItem] | None,
    *,
    processor: Processor,
    counter: list[int],
) -> list[ContextItem] | None:
    if items is None:
        return None
    return [replace(item, content=_clean_text(item.content, processor, counter)) for item in items]


def _clean_json_strings(
    value: Any,
    *,
    processor: Processor,
    counter: list[int],
) -> Any:
    """Redact string values in untrusted JSON while preserving its structure."""
    if isinstance(value, str):
        return _clean_text(value, processor, counter)
    if isinstance(value, list):
        return [_clean_json_strings(item, processor=processor, counter=counter) for item in value]
    if isinstance(value, dict):
        return {
            _clean_text(str(key), processor, counter): _clean_json_strings(
                item, processor=processor, counter=counter
            )
            for key, item in value.items()
        }
    return value


def capture_control(
    *,
    settings: ContextSettings,
    current_request: str,
    tool_schemas: list[dict[str, object]] | None = None,
    core_memory: ContextItem | None = None,
    session_summary: ContextItem | None = None,
    recent_turns: list[Message] | None = None,
    retrieved_memories: list[ContextItem] | None = None,
    tool_observations: list[ContextItem] | None = None,
    tools_offered: bool | None = None,
    processor: Processor = process,
) -> CaptureResult:
    """Capture the chat control call through the production context assembler.

    The runtime clock is deliberately regenerated. Every user-derived or
    untrusted field is processed before assembly; one rejected field drops the
    entire example so context holes cannot alter the taught decision.
    """
    counter = [0]
    try:
        clean_request = _clean_text(current_request, processor, counter)
        clean_core = _clean_item(core_memory, processor=processor, counter=counter)
        clean_summary = _clean_item(session_summary, processor=processor, counter=counter)
        clean_turns = [
            {
                **turn,
                "content": _clean_text(str(turn["content"]), processor, counter),
            }
            for turn in recent_turns or []
        ]
        clean_retrieved = _clean_items(retrieved_memories, processor=processor, counter=counter)
        clean_observations = _clean_items(tool_observations, processor=processor, counter=counter)
    except _DropExampleError as error:
        return CaptureResult(False, error.reason, "control", None, 0)

    offered = bool(tool_schemas) if tools_offered is None else tools_offered
    clause = TOOLS_OFFERED_CLAUSE if offered else NO_TOOLS_CLAUSE
    system_prompt = f"{SYSTEM_PROMPT}\n{clause}\n\n{grounding_block()}"
    messages = assemble(
        settings=settings,
        system_prompt=system_prompt,
        current_request=clean_request,
        tool_schemas=tool_schemas,
        core_memory=clean_core,
        session_summary=clean_summary,
        recent_turns=clean_turns,
        retrieved_memories=clean_retrieved,
        tool_observations=clean_observations,
    )
    return CaptureResult(True, "", "control", messages, counter[0])


def capture_agent_context(
    *,
    call_site: Literal["plan", "decision"],
    settings: ContextSettings,
    task: Task,
    steps: list[PlanStep],
    tool_schemas: list[dict[str, object]],
    capability_catalog: list[dict[str, object]],
    core_memory: str | None,
    retrieved_memories: list[ContextItem] | None,
    observations: list[dict[str, object]],
    instruction: str,
    prior_tasks: list[dict[str, object]] | None = None,
    rejection_detail: dict[str, object] | None = None,
    last_detail: dict[str, object] | None = None,
    processor: Processor = process,
) -> CaptureResult:
    """Capture either agent call site through ``assemble_agent_context``.

    ``instruction`` is a harness-authored template and remains byte-identical.
    When it includes a plan-rejection detail, callers pass the original detail
    separately so only that interpolation is replaced with its redacted form.
    """
    if rejection_detail is not None and last_detail is not None:
        raise ValueError("pass rejection_detail or last_detail, not both")
    rejection_detail = rejection_detail if rejection_detail is not None else last_detail
    if rejection_detail is None and "previous plan was rejected" in instruction.casefold():
        raise ValueError("the rejection variant requires last_detail for redaction")
    counter = [0]
    try:
        clean_task = replace(task, goal=_clean_text(task.goal, processor, counter))
        clean_steps: list[PlanStep] = []
        for step in steps:
            criteria = []
            for criterion in step.completion_criteria:
                cleaned = dict(criterion)
                if "text" in cleaned:
                    cleaned["text"] = _clean_text(str(cleaned["text"]), processor, counter)
                criteria.append(cleaned)
            clean_steps.append(
                replace(
                    step,
                    description=_clean_text(step.description, processor, counter),
                    completion_criteria=criteria,
                )
            )
        clean_core = (
            _clean_text(core_memory, processor, counter) if core_memory is not None else None
        )
        clean_retrieved = _clean_items(retrieved_memories, processor=processor, counter=counter)
        clean_prior: list[dict[str, object]] | None = None
        if prior_tasks is not None:
            clean_prior = []
            for prior in prior_tasks:
                value = dict(prior)
                for field in ("goal", "result"):
                    if value.get(field) is not None:
                        value[field] = _clean_text(str(value[field]), processor, counter)
                if value.get("actions") is not None:
                    value["actions"] = _clean_json_strings(
                        value["actions"], processor=processor, counter=counter
                    )
                clean_prior.append(value)
        clean_observations = _clean_json_strings(observations, processor=processor, counter=counter)
        clean_instruction = instruction
        if rejection_detail is not None:
            clean_detail = _clean_json_strings(
                rejection_detail, processor=processor, counter=counter
            )
            original = canonical_json(rejection_detail)
            if original not in instruction:
                raise ValueError("instruction does not contain canonical rejection_detail")
            clean_instruction = instruction.replace(original, canonical_json(clean_detail), 1)
    except _DropExampleError as error:
        return CaptureResult(False, error.reason, call_site, None, 0)

    messages = assemble_agent_context(
        settings=settings,
        task=clean_task,
        steps=clean_steps,
        tool_schemas=tool_schemas,
        capability_catalog=capability_catalog,
        core_memory=clean_core,
        retrieved_memories=clean_retrieved,
        prior_tasks=clean_prior,
        observations=clean_observations,
        instruction=clean_instruction,
    )
    return CaptureResult(True, "", call_site, messages, counter[0])


def capture_plan(**kwargs: Any) -> CaptureResult:
    """Typed convenience wrapper for the planner call site."""
    return capture_agent_context(call_site="plan", **kwargs)


def capture_decision(**kwargs: Any) -> CaptureResult:
    """Typed convenience wrapper for the decision call site."""
    return capture_agent_context(call_site="decision", **kwargs)
