"""Calibrate an absolute vector-distance admission floor from Gate-2 labels.

Usage: python -m harness.eval.relevance
       python -m harness.eval.relevance --judgments data/injection_judgments.jsonl

The calibration re-embeds the original user query and labeled memory value
with the currently configured embedding model. It recommends the loosest L2
distance cutoff that admits at least 95% relevant pairs while admitting no
more than 5% irrelevant pairs. Golden recall must still be re-measured after
applying the recommendation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from dataclasses import dataclass
from pathlib import Path

from harness.config import MemorySettings, load
from harness.eval.golden import load_facts
from harness.llm.client import LLMClient, LLMProvider
from harness.memory import retrieval
from harness.memory.retrieval import ScoredMemory, judge_relevance
from harness.store import db, events, memories, sessions


@dataclass(frozen=True, slots=True)
class LabeledDistance:
    distance: float
    verdict: str
    event_id: str = ""


def recommend_threshold(
    pairs: list[LabeledDistance], *, irrelevant_limit: float = 0.05
) -> dict[str, object] | None:
    """Choose maximum relevant coverage subject to the precision limit."""
    relevant_total = sum(pair.verdict == "relevant" for pair in pairs)
    if not relevant_total:
        return None
    candidates: list[dict[str, object]] = []
    for threshold in sorted({pair.distance for pair in pairs}):
        admitted = [pair for pair in pairs if pair.distance <= threshold]
        relevant = sum(pair.verdict == "relevant" for pair in admitted)
        irrelevant = sum(pair.verdict == "irrelevant" for pair in admitted)
        judged = relevant + irrelevant
        rate = irrelevant / judged if judged else 0.0
        if relevant and rate <= irrelevant_limit:
            candidates.append(
                {
                    "threshold": threshold,
                    "relevant_admitted": relevant,
                    "relevant_total": relevant_total,
                    "relevant_coverage": relevant / relevant_total,
                    "irrelevant_admitted": irrelevant,
                    "irrelevant_rate": rate,
                }
            )
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (
            float(item["relevant_coverage"]),
            -float(item["irrelevant_rate"]),
            float(item["threshold"]),
        ),
    )


def _l2(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("embedding dimensions do not match")
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right, strict=True)))


async def calibrate(
    database: db.Database,
    llm: LLMProvider,
    *,
    judgments_path: str | Path,
    query_prefix: str,
    document_prefix: str,
) -> dict[str, object]:
    event_by_id = {event.event_id: event for event in events.list_events(database)}
    query_cache: dict[str, list[float]] = {}
    document_cache: dict[str, list[float]] = {}
    pairs: list[LabeledDistance] = []
    skipped = 0

    for line in Path(judgments_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        judgment = json.loads(line)
        verdict = str(judgment["verdict"])
        if verdict not in {"relevant", "irrelevant"}:
            continue
        event = event_by_id.get(str(judgment["event_id"]))
        try:
            memory = memories.get(database, str(judgment["memory_id"]))
        except LookupError:
            memory = None
        if event is None or event.session_id is None or memory is None or not memory.value:
            skipped += 1
            continue
        user_turn, _assistant = sessions.get_turn_pair(
            database,
            session_id=event.session_id,
            user_turn_id=event.payload["user_turn_id"],
            assistant_turn_id=event.payload["assistant_turn_id"],
        )
        query = user_turn.content
        if query not in query_cache:
            query_cache[query] = await llm.embed(f"{query_prefix}{query}")
        if memory.value not in document_cache:
            document_cache[memory.value] = await llm.embed(f"{document_prefix}{memory.value}")
        pairs.append(
            LabeledDistance(
                _l2(query_cache[query], document_cache[memory.value]),
                verdict,
                event.event_id,
            )
        )

    recommendation = recommend_threshold(pairs)
    closest_by_event: dict[str, LabeledDistance] = {}
    for pair in pairs:
        current = closest_by_event.get(pair.event_id)
        if current is None or pair.distance < current.distance:
            closest_by_event[pair.event_id] = pair
    closest = list(closest_by_event.values())
    return {
        "pairs": len(pairs),
        "skipped": skipped,
        "relevant": sum(pair.verdict == "relevant" for pair in pairs),
        "irrelevant": sum(pair.verdict == "irrelevant" for pair in pairs),
        "relevant_distance": _range(pair.distance for pair in pairs if pair.verdict == "relevant"),
        "irrelevant_distance": _range(
            pair.distance for pair in pairs if pair.verdict == "irrelevant"
        ),
        "recommendation": recommendation,
        "closest_per_turn": {
            "turns": len(closest),
            "relevant": sum(pair.verdict == "relevant" for pair in closest),
            "irrelevant": sum(pair.verdict == "irrelevant" for pair in closest),
            "irrelevant_rate": (
                sum(pair.verdict == "irrelevant" for pair in closest) / len(closest)
                if closest
                else 0.0
            ),
        },
        "labeled_distances": [
            {
                "distance": pair.distance,
                "event_id": pair.event_id,
                "verdict": pair.verdict,
            }
            for pair in pairs
        ],
    }


async def evaluate_judge(
    database: db.Database, llm: LLMProvider, *, judgments_path: str | Path
) -> dict[str, object]:
    event_by_id = {event.event_id: event for event in events.list_events(database)}
    grouped: dict[str, list[dict[str, object]]] = {}
    for line in Path(judgments_path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            judgment = json.loads(line)
            if judgment["verdict"] in {"relevant", "irrelevant"}:
                grouped.setdefault(str(judgment["event_id"]), []).append(judgment)

    admitted_relevant = 0
    admitted_irrelevant = 0
    relevant_total = 0
    turns = 0
    admitted_labels: list[dict[str, str]] = []
    for event_id, judgments in grouped.items():
        event = event_by_id[event_id]
        if event.session_id is None:
            continue
        user_turn, _assistant = sessions.get_turn_pair(
            database,
            session_id=event.session_id,
            user_turn_id=event.payload["user_turn_id"],
            assistant_turn_id=event.payload["assistant_turn_id"],
        )
        labels = {str(item["memory_id"]): str(item["verdict"]) for item in judgments}
        candidates = [ScoredMemory(memories.get(database, memory_id), 0.0) for memory_id in labels]
        admitted = await judge_relevance(llm, queries=[user_turn.content], candidates=candidates)
        admitted_ids = {item.memory.memory_id for item in admitted}
        relevant_total += sum(verdict == "relevant" for verdict in labels.values())
        admitted_relevant += sum(labels[memory_id] == "relevant" for memory_id in admitted_ids)
        admitted_irrelevant += sum(labels[memory_id] == "irrelevant" for memory_id in admitted_ids)
        admitted_labels.extend(
            {
                "event_id": event_id,
                "memory_id": memory_id,
                "verdict": labels[memory_id],
            }
            for memory_id in admitted_ids
        )
        turns += 1

    admitted_total = admitted_relevant + admitted_irrelevant
    return {
        "turns": turns,
        "admitted_relevant": admitted_relevant,
        "admitted_irrelevant": admitted_irrelevant,
        "irrelevant_rate": admitted_irrelevant / admitted_total if admitted_total else 0.0,
        "relevant_coverage": admitted_relevant / relevant_total if relevant_total else 0.0,
        "admitted_labels": admitted_labels,
    }


async def evaluate_golden_ranks(
    database: db.Database,
    llm: LLMProvider,
    *,
    facts_path: str | Path,
    query_prefix: str,
) -> dict[str, object]:
    facts = load_facts(facts_path)
    by_subject = {memory.subject_key: memory for memory in memories.list_current(database)}
    ranks: list[int | None] = []
    for index, fact in enumerate(facts):
        expected = by_subject[f"golden.fact_{index:03d}"].memory_id
        found = await retrieval.search(
            database,
            llm,
            queries=[fact.probe],
            settings=MemorySettings(max_injected=20),
            token_budget=800,
            query_prefix=query_prefix,
        )
        ids = [item.memory.memory_id for item in found]
        ranks.append(ids.index(expected) + 1 if expected in ids else None)
    return {
        f"recall_at_{cutoff}": sum(rank is not None and rank <= cutoff for rank in ranks)
        / len(ranks)
        for cutoff in (1, 2, 4, 8, 20)
    }


def _range(values) -> dict[str, float] | None:
    collected = list(values)
    return {"min": min(collected), "max": max(collected)} if collected else None


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate Gate-2 vector admission.")
    parser.add_argument("--database", default="harness.db")
    parser.add_argument("--judgments", default="data/injection_judgments.jsonl")
    parser.add_argument("--report", default="data/relevance-calibration.json")
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--judge-only", action="store_true")
    parser.add_argument("--golden-ranks", action="store_true")
    parser.add_argument("--golden-ranks-only", action="store_true")
    parser.add_argument("--golden-database", default="data/golden-user.db")
    parser.add_argument("--golden-facts", default="tests/evals/retrieval/facts.jsonl")
    args = parser.parse_args()

    settings = load()
    database = db.Database(args.database)
    client = LLMClient(settings.llm, settings.embeddings)

    async def run() -> dict[str, object]:
        result = (
            {}
            if args.judge_only or args.golden_ranks_only
            else await calibrate(
                database,
                client,
                judgments_path=args.judgments,
                query_prefix=settings.embeddings.query_prefix,
                document_prefix=settings.embeddings.document_prefix,
            )
        )
        if args.judge or args.judge_only:
            result["relevance_judge"] = await evaluate_judge(
                database, client, judgments_path=args.judgments
            )
        if args.golden_ranks or args.golden_ranks_only:
            result["golden_ranks"] = await evaluate_golden_ranks(
                db.Database(args.golden_database),
                client,
                facts_path=args.golden_facts,
                query_prefix=settings.embeddings.query_prefix,
            )
        return result

    result = asyncio.run(run())
    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
