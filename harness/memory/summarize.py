"""Cumulative session-window summarization."""

from __future__ import annotations

from harness.llm.client import LLMProvider, Message
from harness.memory import secrets
from harness.store import events, summaries
from harness.store.db import Database, transaction


async def run(
    database: Database,
    llm: LLMProvider,
    *,
    session_id: str,
    recent_budget: int,
    trace_id: str,
) -> summaries.Summary | None:
    """Summarize the oldest overflow span without deleting authoritative turns."""
    turns = summaries.overflow_span(database, session_id, recent_budget)
    if not turns:
        return None
    previous = summaries.latest(database, session_id)
    prior = previous.content if previous else "(none)"
    transcript = "\n".join(f"{turn.role}: {turn.content}" for turn in turns)
    messages: list[Message] = [
        {
            "role": "system",
            "content": (
                "Write a cumulative session summary of durable topics, decisions, outcomes, "
                "open questions, and commitments. Preserve important details from the prior "
                "summary. Return plain text no longer than 300 estimated tokens."
            ),
        },
        {
            "role": "user",
            "content": f"[PRIOR SUMMARY]\n{prior}\n\n[NEW TURN SPAN]\n{transcript}",
        },
    ]
    content = (await llm.chat(messages)).strip()[:1200]
    if not content:
        content = "No durable session details were identified."
    match = secrets.check(content)
    if match is not None:
        with transaction(database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                event_type="secret_rejected",
                payload={"pattern": match.pattern},
            )
        raise ValueError("summary rejected by secret policy")
    return summaries.insert(
        database,
        session_id=session_id,
        turns=turns,
        content=content,
        trace_id=trace_id,
    )
