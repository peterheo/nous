"""Load explicit-fact fixtures, measure retrieval recall, and write a JSON report."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from harness.config import MemorySettings
from harness.ids import new_id, utc_now
from harness.llm.client import LLMProvider
from harness.memory.retrieval import search
from harness.store import memories
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class GoldenFact:
    fact: str
    source_turn: str
    probe: str


def load_facts(path: str | Path) -> list[GoldenFact]:
    facts: list[GoldenFact] = []
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        data = json.loads(line)
        try:
            fact = GoldenFact(
                fact=str(data["fact"]),
                source_turn=str(data["source_turn"]),
                probe=str(data["probe"]),
            )
        except KeyError as error:
            raise ValueError(f"golden line {line_number} is missing {error.args[0]}") from error
        if not fact.fact or not fact.source_turn or not fact.probe:
            raise ValueError(f"golden line {line_number} contains an empty field")
        facts.append(fact)
    return facts


async def run(
    database: Database,
    llm: LLMProvider,
    *,
    facts_path: str | Path,
    report_path: str | Path,
    settings: MemorySettings | None = None,
    embedding_dimension: int,
    query_prefix: str = "",
    document_prefix: str = "",
) -> dict[str, object]:
    facts = load_facts(facts_path)
    # Recall is measured at 20 candidates; the runtime still injects its
    # stricter configured maximum (8 by default) after task-specific ranking.
    memory_settings = settings or MemorySettings(max_injected=20)
    memory_ids: list[str] = []
    ids_by_fact: dict[str, set[str]] = {}
    for index, item in enumerate(facts):
        written = memories.write_candidate(
            database,
            subject_key=f"golden.fact_{index:03d}",
            value=item.fact,
            memory_type="semantic",
            source_type="user_statement",
            confidence="explicit",
            source_span=item.source_turn,
            source_event_id=None,
            trace_id=new_id("trace"),
            session_id=None,
        )
        if written.memory is None:
            raise RuntimeError(f"golden fact {index} was not written: {written.status}")
        embedding = await llm.embed(f"{document_prefix}{item.fact}")
        memories.write_embedding(
            database,
            written.memory.memory_id,
            embedding,
            dimension=embedding_dimension,
        )
        memory_ids.append(written.memory.memory_id)
        ids_by_fact.setdefault(item.fact.casefold().strip(), set()).add(written.memory.memory_id)

    results: list[dict[str, object]] = []
    recalled = 0
    for index, item in enumerate(facts):
        found = await search(
            database,
            llm,
            queries=[item.probe],
            settings=memory_settings,
            token_budget=800,
            query_prefix=query_prefix,
        )
        retrieved_ids = [result.memory.memory_id for result in found]
        # Repeated real facts are equivalent answers even though seeding gives
        # each corpus line its own memory ID. Score the fact, not an arbitrary
        # duplicate row identity.
        acceptable_ids = ids_by_fact[item.fact.casefold().strip()]
        hit = bool(acceptable_ids.intersection(retrieved_ids))
        recalled += int(hit)
        results.append(
            {
                "fact": item.fact,
                "probe": item.probe,
                "recalled": hit,
                "retrieved_memory_ids": retrieved_ids,
            }
        )

    total = len(facts)
    report: dict[str, object] = {
        "generated_at": utc_now(),
        "total": total,
        "recalled": recalled,
        "recall": recalled / total if total else 0.0,
        "cutoff": memory_settings.max_injected,
        "results": results,
    }
    output = Path(report_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
