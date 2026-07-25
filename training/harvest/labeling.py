"""Corrected-target labeling and offline failure mining."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from harness.agent.schema import validate_decision_document, validate_plan_document
from harness.llm.client import LLMProvider
from training.harvest.capture import CaptureResult, Processor
from training.harvest.redact import process
from training.harvest.schema import validate_schema

LabelTier = Literal["deterministic", "hand_gold", "stronger_labeler"]
_HAND_GOLD_BEHAVIORS = {
    "injection",
    "injection-untrusted",
    "sensitivity",
    "result-discipline",
    "finish.result",
    "fail",
    "revise_plan",
}
_GROUNDING_JSON = re.compile(
    r"\[CURRENT TIME trust=runtime_clock authoritative=true\]\n(\{[^\n]+\})"
)
_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


@dataclass(frozen=True, slots=True)
class LabeledExample:
    record: dict[str, Any]
    tier: LabelTier
    labeler_model: str | None = None


@dataclass(frozen=True, slots=True)
class MiningResult:
    examples: tuple[LabeledExample, ...]
    failures: int
    sampled_successes: int


def _assistant_content(target: object) -> str:
    if isinstance(target, str):
        return target
    return json.dumps(target, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _sanitize_json_values(value: object, processor: Processor) -> object:
    if isinstance(value, str):
        outcome = processor(value)
        if not outcome.kept:
            raise ValueError(f"corrected target was rejected: {outcome.reason}")
        return outcome.content
    if isinstance(value, list):
        return [_sanitize_json_values(item, processor) for item in value]
    if isinstance(value, dict):
        return {key: _sanitize_json_values(item, processor) for key, item in value.items()}
    return value


def sanitize_corrected_target(
    call_site: str,
    target: object,
    *,
    processor: Processor,
) -> object:
    """Abstract target content fields without changing schema vocabulary."""
    if not isinstance(target, dict):
        raise ValueError("structured corrected target must be an object")
    cleaned = json.loads(json.dumps(target, ensure_ascii=False))
    if call_site == "extraction":
        for memory in cleaned.get("memories", []):
            for field in ("subject_key", "value", "source_span"):
                memory[field] = _sanitize_json_values(memory[field], processor)
    elif call_site == "control":
        if "response" in cleaned:
            cleaned["response"] = _sanitize_json_values(cleaned["response"], processor)
        if "arguments" in cleaned:
            cleaned["arguments"] = _sanitize_json_values(cleaned["arguments"], processor)
    elif call_site == "plan":
        for step in cleaned.get("steps", []):
            step["description"] = _sanitize_json_values(step["description"], processor)
            for criterion in step.get("completion_criteria", []):
                criterion["text"] = _sanitize_json_values(criterion["text"], processor)
    elif call_site == "decision":
        for field in ("message", "result"):
            if field in cleaned:
                cleaned[field] = _sanitize_json_values(cleaned[field], processor)
        if "arguments" in cleaned:
            cleaned["arguments"] = _sanitize_json_values(cleaned["arguments"], processor)
    return cleaned


def label_example(
    capture: CaptureResult,
    *,
    example_id: str,
    category: str,
    behavior: str,
    target: object,
    tier: LabelTier,
    labeler_model: str | None = None,
    production_model: str | None = None,
    source_ids: dict[str, object] | None = None,
) -> LabeledExample:
    if not capture.kept or capture.messages is None:
        raise ValueError(f"cannot label dropped capture: {capture.reason}")
    normalized_behavior = behavior.casefold()
    if tier != "hand_gold" and any(
        required in normalized_behavior for required in _HAND_GOLD_BEHAVIORS
    ):
        raise ValueError(f"{behavior} requires a hand-gold target")
    if tier == "stronger_labeler":
        if not labeler_model or not production_model:
            raise ValueError("stronger labeling requires both model identities")
        if labeler_model == production_model:
            raise ValueError("the production model cannot be its own stronger labeler")
    record: dict[str, Any] = {
        "id": example_id,
        "category": category,
        "behavior": behavior,
        "label_tier": tier,
        "messages": [
            *capture.messages,
            {"role": "assistant", "content": _assistant_content(target)},
        ],
    }
    if labeler_model is not None:
        record["labeler_model"] = labeler_model
    if source_ids:
        record["source_ids"] = dict(source_ids)
    return LabeledExample(record=record, tier=tier, labeler_model=labeler_model)


async def draft_with_stronger_labeler(
    capture: CaptureResult,
    *,
    llm: LLMProvider,
    labeler_model: str,
    production_model: str,
    schema_name: str,
    schema: dict[str, Any],
    example_id: str,
    category: str,
    behavior: str,
    source_ids: dict[str, object] | None = None,
    processor: Processor = process,
) -> LabeledExample:
    """Draft with a distinct model and immediately apply the real schema gate."""
    if labeler_model == production_model:
        raise ValueError("the production model cannot label its own failures")
    if not capture.kept or capture.messages is None:
        raise ValueError(f"cannot label dropped capture: {capture.reason}")
    target = await llm.chat_structured(
        capture.messages,
        schema_name=schema_name,
        schema=schema,
    )
    target = sanitize_corrected_target(capture.call_site, target, processor=processor)
    validate_schema(target, schema)
    if category == "extraction":
        validate_extraction_spans(capture, target)
    elif category == "plan":
        validate_plan_document(target)
    elif category == "decision":
        validate_decision_document(target)
    return label_example(
        capture,
        example_id=example_id,
        category=category,
        behavior=behavior,
        target=target,
        tier="stronger_labeler",
        labeler_model=labeler_model,
        production_model=production_model,
        source_ids=source_ids,
    )


def stronger_labeler_review_sample(
    examples: list[LabeledExample],
    *,
    percent: int = 10,
) -> tuple[LabeledExample, ...]:
    """Return a stable human-review sample of stronger-labeler drafts."""
    if not 1 <= percent <= 100:
        raise ValueError("review percent must be between 1 and 100")
    candidates = sorted(
        (example for example in examples if example.tier == "stronger_labeler"),
        key=lambda example: str(example.record["id"]),
    )
    selected = tuple(
        example
        for example in candidates
        if int.from_bytes(hashlib.sha256(str(example.record["id"]).encode()).digest()[:8], "big")
        % 100
        < percent
    )
    return selected or tuple(candidates[:1])


def _extraction_input(capture: CaptureResult) -> str:
    if capture.call_site != "extraction" or not capture.messages:
        raise ValueError("an extraction capture is required")
    wrapped = capture.messages[-1]["content"]
    try:
        return wrapped.split("]\n", 1)[1].rsplit("\n[END", 1)[0]
    except IndexError as error:
        raise ValueError("unexpected extraction assembly") from error


def deterministic_extraction_target(
    capture: CaptureResult,
    memories: list[dict[str, object]],
) -> dict[str, object]:
    """Abstract gold fields, then require every source span to remain verbatim."""
    abstracted_input = _extraction_input(capture)
    output: list[dict[str, object]] = []
    for memory in memories:
        cleaned = dict(memory)
        for field in ("subject_key", "value", "source_span"):
            outcome = process(str(cleaned[field]))
            if not outcome.kept:
                raise ValueError(f"target field was rejected: {outcome.reason}")
            cleaned[field] = outcome.content
        span = str(cleaned["source_span"])
        if span not in abstracted_input:
            raise ValueError("abstracted source_span is not verbatim in the abstracted input")
        output.append(cleaned)
    return {"memories": output}


def validate_extraction_spans(capture: CaptureResult, target: object) -> None:
    """Require corrected spans to remain verbatim after every abstraction pass."""
    if not isinstance(target, dict) or not isinstance(target.get("memories"), list):
        raise ValueError("extraction target requires memories")
    abstracted_input = _extraction_input(capture)
    for memory in target["memories"]:
        if not isinstance(memory, dict) or not isinstance(memory.get("source_span"), str):
            raise ValueError("extraction memory requires source_span")
        if memory["source_span"] not in abstracted_input:
            raise ValueError("corrected source_span is not verbatim in the final abstracted input")


def deterministic_relevance_target(
    capture: CaptureResult,
    supplier_id: str | None,
) -> dict[str, list[str]]:
    """Label the unambiguous single supplier (or a deterministic empty result)."""
    if capture.call_site != "relevance" or not capture.messages:
        raise ValueError("a relevance capture is required")
    payload = json.loads(capture.messages[-1]["content"])
    ids = [candidate["memory_id"] for candidate in payload["candidates"]]
    if supplier_id is not None and supplier_id not in ids:
        raise ValueError("supplier is not a candidate")
    return {"relevant_memory_ids": [] if supplier_id is None else [supplier_id]}


def _grounding_date(messages: list[dict[str, str]]) -> date:
    system = next(message["content"] for message in messages if message["role"] == "system")
    match = _GROUNDING_JSON.search(system)
    if match is None:
        raise ValueError("input has no authentic grounding block")
    return datetime.fromisoformat(json.loads(match.group(1))["date"]).date()


def deterministic_temporal_answer(messages: list[dict[str, str]]) -> str:
    """Resolve the common relative-date questions directly from the clock block."""
    current = _grounding_date(messages)
    request = next(
        message["content"] for message in reversed(messages) if message["role"] == "user"
    )
    lowered = request.casefold()
    if "what year" in lowered or "which year" in lowered:
        return f"It's {current.year}."
    if "two weeks" in lowered:
        resolved = current + timedelta(days=14)
        lead = "Two weeks from now is"
    elif "week from today" in lowered or "one week" in lowered:
        resolved = current + timedelta(days=7)
        lead = "A week from today is"
    elif "tomorrow" in lowered:
        resolved = current + timedelta(days=1)
        lead = "Tomorrow is"
    elif "yesterday" in lowered:
        resolved = current - timedelta(days=1)
        lead = "Yesterday was"
    elif "today" in lowered:
        resolved = current
        lead = "Today is"
    else:
        match = re.search(
            r"\b(this\s+coming|next|coming|this|last)\s+"
            r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
            lowered,
        )
        if match is None:
            raise ValueError("temporal request is not deterministically supported")
        direction, weekday = match.groups()
        target = _WEEKDAYS[weekday]
        if direction == "last":
            delta = -((current.weekday() - target) % 7 or 7)
            lead = f"Last {weekday.title()} was"
        else:
            delta = (target - current.weekday()) % 7 or 7
            lead = f"{match.group(0).title()} is"
        resolved = current + timedelta(days=delta)
        return f"{lead} {resolved.strftime('%B')} {resolved.day}, {resolved.year}."
    return f"{lead} {resolved.strftime('%A, %B')} {resolved.day}, {resolved.year}."


def deterministic_temporal_target(capture: CaptureResult) -> dict[str, str] | str:
    if not capture.messages:
        raise ValueError("capture has no messages")
    answer = deterministic_temporal_answer(capture.messages)
    if capture.call_site == "control":
        return {"action": "respond", "response": answer}
    return answer


def _equivalent(left: str, right: str) -> bool:
    try:
        return json.loads(left) == json.loads(right)
    except json.JSONDecodeError:
        return left.strip() == right.strip()


def mine_failures(
    labeled: list[LabeledExample],
    production_outputs: dict[str, str | None],
    *,
    successful_sample_percent: int = 10,
) -> MiningResult:
    """Keep every divergence/schema failure and a stable sample of successes."""
    if not 0 <= successful_sample_percent <= 100:
        raise ValueError("successful_sample_percent must be between 0 and 100")
    selected: list[LabeledExample] = []
    failures = 0
    successes = 0
    for example in labeled:
        record = example.record
        example_id = str(record["id"])
        expected = record["messages"][-1]["content"]
        actual = production_outputs.get(example_id)
        failed = actual is None or not _equivalent(actual, expected)
        if failed:
            # Selection never mutates the corrected target. In particular, the
            # production failure is not copied into the training record.
            selected.append(example)
            failures += 1
            continue
        bucket = int.from_bytes(hashlib.sha256(example_id.encode()).digest()[:8], "big") % 100
        if bucket < successful_sample_percent:
            selected.append(example)
            successes += 1
    return MiningResult(tuple(selected), failures, successes)
