"""Schema-constrained extraction and deterministic candidate post-processing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from harness.llm.client import LLMProvider, Message
from harness.memory import secrets
from harness.store import events, memories, sessions
from harness.store.db import Database, transaction

EXTRACTION_SCHEMA_NAME = "memory_extraction"
EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "subject_key": {"type": "string"},
                    "value": {"type": "string"},
                    "type": {"type": "string", "enum": ["semantic"]},
                    "confidence": {"type": "string", "enum": ["explicit", "inferred"]},
                    "source_span": {"type": "string"},
                },
                "required": ["subject_key", "value", "type", "confidence", "source_span"],
            },
        }
    },
    "required": ["memories"],
}

EXTRACTION_PROMPT = """Extract durable memories from the committed turn. For each candidate,
provide: subject_key, value, source span (verbatim), and type.
Store only explicit preferences, stable facts, decisions, commitments,
and corrections. Do not store guesses, transient statements, secrets,
or claims that originate from the assistant rather than the user.
Return only data matching the extraction schema."""


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    written: int = 0
    superseded: int = 0
    conflicts: int = 0
    rejected_non_verbatim: int = 0
    rejected_secret: int = 0
    rejected_tombstone: int = 0
    rejected_invalid: int = 0


def _candidate(data: object) -> dict[str, str] | None:
    if not isinstance(data, dict):
        return None
    required = ("subject_key", "value", "type", "confidence", "source_span")
    if not all(isinstance(data.get(name), str) and data[name] for name in required):
        return None
    if data["type"] != "semantic" or data["confidence"] not in {"explicit", "inferred"}:
        return None
    return {name: data[name] for name in required}


def _secret_event(
    database: Database,
    *,
    trace_id: str,
    session_id: str,
    pattern: str,
) -> None:
    with transaction(database) as connection:
        events.append(
            connection,
            trace_id=trace_id,
            session_id=session_id,
            event_type="secret_rejected",
            payload={"pattern": pattern},
        )


async def extract_turn(
    database: Database,
    llm: LLMProvider,
    *,
    user_turn_id: str,
    assistant_turn_id: str,
    trace_id: str,
    session_id: str,
    source_event_id: str | None,
) -> ExtractionResult:
    """Extract durable user-sourced facts from one committed turn pair."""
    user_turn, assistant_turn = sessions.get_turn_pair(
        database,
        session_id=session_id,
        user_turn_id=user_turn_id,
        assistant_turn_id=assistant_turn_id,
    )
    messages: list[Message] = [
        {"role": "system", "content": EXTRACTION_PROMPT},
        {
            "role": "user",
            "content": (
                f"[USER TURN]\n{user_turn.content}\n\n[ASSISTANT TURN]\n{assistant_turn.content}"
            ),
        },
    ]
    response = await llm.chat_structured(
        messages,
        schema_name=EXTRACTION_SCHEMA_NAME,
        schema=EXTRACTION_SCHEMA,
    )
    raw_candidates = response.get("memories", [])
    if not isinstance(raw_candidates, list):
        raw_candidates = []

    counts = {
        "written": 0,
        "superseded": 0,
        "conflicts": 0,
        "rejected_non_verbatim": 0,
        "rejected_secret": 0,
        "rejected_tombstone": 0,
        "rejected_invalid": 0,
    }
    for raw in raw_candidates:
        candidate = _candidate(raw)
        if candidate is None:
            counts["rejected_invalid"] += 1
            continue
        # Extracted semantic records are user_statement sourced, so only the
        # user half of the pair is authoritative provenance.
        if candidate["source_span"] not in user_turn.content:
            counts["rejected_non_verbatim"] += 1
            continue
        match = None
        for field in ("value", "source_span", "subject_key"):
            match = secrets.check(candidate[field])
            if match is not None:
                break
        if match is not None:
            _secret_event(
                database,
                trace_id=trace_id,
                session_id=session_id,
                pattern=match.pattern,
            )
            counts["rejected_secret"] += 1
            continue
        result = memories.write_candidate(
            database,
            subject_key=candidate["subject_key"],
            value=candidate["value"],
            memory_type=candidate["type"],
            source_type=(
                "user_statement" if candidate["confidence"] == "explicit" else "system_inference"
            ),
            confidence=candidate["confidence"],
            source_span=candidate["source_span"],
            source_event_id=source_event_id,
            trace_id=trace_id,
            session_id=session_id,
        )
        if result.status == "written":
            counts["written"] += 1
        elif result.status == "superseded":
            counts["superseded"] += 1
        elif result.status == "conflict":
            counts["conflicts"] += 1
        elif result.status == "tombstoned":
            counts["rejected_tombstone"] += 1
    return ExtractionResult(**counts)
