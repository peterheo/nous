"""Short-term working memory: capture helpers and retrieval.

Working memory holds task-scoped intermediate findings and tool results, not
durable facts. Nothing captured here is ever written into the `memories`
table — see `memory/answers.py`'s free-text rule and the migration header in
`0027_working_memory.sql`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from harness.config import WorkingMemorySettings
from harness.context.assemble import ContextItem
from harness.llm.client import LLMProvider
from harness.memory import secrets
from harness.memory.retrieval import _fts_query
from harness.serialization import canonical_json
from harness.store import working_memory as working_memory_store
from harness.store.db import Database
from harness.store.working_memory import WorkingEntry

# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


async def capture_action_result(
    database: Database,
    *,
    task_id: str,
    session_id: str | None,
    action_id: str,
    step_id: str | None,
    tool_id: str,
    receipt: Any,
    ok: bool,
    settings: WorkingMemorySettings,
) -> WorkingEntry | None:
    """Auto-capture a tool result into working memory. Best-effort: never raises."""
    if not settings.enabled or not settings.capture_tool_results:
        return None
    try:
        content = canonical_json(receipt)
        if len(content) > settings.capture_max_chars:
            content = content[: settings.capture_max_chars] + (
                f"\n[TRUNCATED FOR WORKING MEMORY: first {settings.capture_max_chars} "
                f"of {len(content)} characters]"
            )
        return working_memory_store.write(
            database,
            task_id=task_id,
            session_id=session_id,
            scope="task",
            entry_type="tool_result",
            content=content,
            step_id=step_id,
            action_id=action_id,
            tool_id=tool_id,
            metadata={"ok": ok, "status": "completed" if ok else "failed"},
            max_entries_per_task=settings.max_entries_per_task,
        )
    except Exception:
        return None


async def capture_agent_note(
    database: Database,
    *,
    task_id: str,
    session_id: str | None,
    step_id: str | None,
    note: str,
    settings: WorkingMemorySettings,
    enqueue_embed: Callable[..., Any],
) -> WorkingEntry | None:
    """Capture an agent note into working memory. Best-effort: never raises."""
    if not settings.enabled:
        return None
    try:
        note = note.strip()
        if not note:
            return None
        if len(note) > settings.max_note_chars:
            note = note[: settings.max_note_chars]
        redaction = secrets.redact(note)
        if redaction.count > settings.max_note_redactions:
            # Too many apparent secrets — drop the note entirely rather than
            # store a mostly-redacted husk.
            return None
        note = redaction.value
        entry = working_memory_store.write(
            database,
            task_id=task_id,
            session_id=session_id,
            scope="task",
            entry_type="agent_note",
            content=note,
            step_id=step_id,
            metadata={},
            max_entries_per_task=settings.max_entries_per_task,
        )
        if entry is None:
            # Identical content already exists for this task — the surviving
            # original was already enqueued when first written.
            return None
        enqueue_embed(kind="embed_working_memory", payload={"entry_id": entry.entry_id})
        return entry
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

_ENTRY_WEIGHT = {"agent_note": 1.0, "tool_result": 0.7}


@dataclass(frozen=True, slots=True)
class ScoredEntry:
    entry: WorkingEntry
    score: float


def fuse_entries(
    rankings: list[list[WorkingEntry]],
    *,
    rrf_k: int,
) -> list[ScoredEntry]:
    """RRF fusion across multiple rankings, weighted by entry type.

    Ties break by created_at desc, then entry_id, for determinism.
    """
    scores: dict[str, float] = {}
    entries: dict[str, WorkingEntry] = {}
    for ranking in rankings:
        for rank, entry in enumerate(ranking):
            scores[entry.entry_id] = scores.get(entry.entry_id, 0.0) + 1.0 / (rrf_k + rank)
            entries[entry.entry_id] = entry
    for entry_id in scores:
        scores[entry_id] *= _ENTRY_WEIGHT.get(entries[entry_id].entry_type, 0.5)
    scored = [ScoredEntry(entry=entries[eid], score=score) for eid, score in scores.items()]
    scored.sort(key=lambda item: item.entry.entry_id)
    scored.sort(key=lambda item: item.entry.created_at, reverse=True)
    scored.sort(key=lambda item: item.score, reverse=True)
    return scored


async def _gather_rankings(
    database: Database,
    llm: LLMProvider,
    *,
    task_id: str,
    session_id: str | None,
    queries: list[str],
    settings: WorkingMemorySettings,
) -> list[list[WorkingEntry]]:
    rankings: list[list[WorkingEntry]] = []
    for query in queries:
        fts_query = _fts_query(query)
        if not fts_query:
            continue
        hits = working_memory_store.lexical_rank(
            database,
            fts_query,
            settings.retrieval_k_lexical,
            task_id=task_id,
            session_id=session_id,
        )
        if hits:
            rankings.append(hits)
    if queries:
        try:
            embedding = await llm.embed(queries[0])
            vector_hits = working_memory_store.vector_matches(
                database,
                embedding,
                settings.retrieval_k_vector,
                task_id=task_id,
                session_id=session_id,
            )
            if vector_hits:
                rankings.append([match.entry for match in vector_hits])
        except Exception:
            pass
    if settings.retrieval_k_recent > 0:
        recent_hits = working_memory_store.recent(
            database,
            task_id=task_id,
            session_id=session_id,
            limit=settings.retrieval_k_recent,
        )
        if recent_hits:
            rankings.append(recent_hits)
    return rankings


def _select_within_budget(
    fused: list[ScoredEntry],
    *,
    max_injected: int,
    token_budget: int,
) -> list[ContextItem]:
    result: list[ContextItem] = []
    used = 0
    for scored in fused:
        if len(result) >= max_injected:
            break
        cost = scored.entry.token_estimate
        if used + cost > token_budget:
            continue
        result.append(
            ContextItem(
                kind="working_memory",
                source_id=scored.entry.entry_id,
                content=_render_entry(scored.entry),
            )
        )
        used += cost
    return result


async def search_working_memory(
    database: Database,
    llm: LLMProvider,
    *,
    task_id: str,
    session_id: str | None,
    queries: list[str],
    settings: WorkingMemorySettings,
    token_budget: int,
) -> list[ContextItem]:
    """Hybrid FTS + vector + recency search over working memory."""
    rankings = await _gather_rankings(
        database,
        llm,
        task_id=task_id,
        session_id=session_id,
        queries=queries,
        settings=settings,
    )
    if not rankings:
        return []
    fused = fuse_entries(rankings, rrf_k=settings.rrf_k)
    return _select_within_budget(
        fused,
        max_injected=settings.max_injected,
        token_budget=token_budget,
    )


def _render_entry(entry: WorkingEntry) -> str:
    header = f"[WORKING MEMORY {entry.entry_type} id={entry.entry_id}]"
    if entry.tool_id:
        header += f" tool={entry.tool_id}"
    if entry.step_id:
        header += f" step={entry.step_id}"
    return f"{header}\n{entry.content}"
