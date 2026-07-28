"""Corpus builder for the gate-1 golden set: harvest stored facts, author probes.

Usage: python -m harness.eval.corpus harvest [--database harness.db]
       python -m harness.eval.corpus add
       python -m harness.eval.corpus count
       (common: [--facts tests/evals/retrieval/facts.jsonl]
                [--harvested data/corpus_harvested.jsonl])

Harvest automates the bookkeeping — source turns, fact drafts from the
stored memories, deduplication, validated appends — while the probe (and
final fact wording) stays human-authored: a model-generated paraphrase
would turn gate 1 into a self-test.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from harness.eval.golden import load_facts
from harness.ids import utc_now
from harness.store import db, events, memories, sessions

CORPUS_TARGET = 50


@dataclass(frozen=True, slots=True)
class HarvestCandidate:
    memory: memories.Memory
    source_turn: str


def load_harvested(path: str | Path) -> set[str]:
    """Memory IDs already presented — accepted or skipped, either way done."""
    harvested: set[str] = set()
    file = Path(path)
    if not file.exists():
        return harvested
    for line in file.read_text(encoding="utf-8").splitlines():
        if line.strip():
            harvested.add(str(json.loads(line)["memory_id"]))
    return harvested


def record_harvest(path: str | Path, memory_id: str, status: str) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as sink:
        sink.write(
            json.dumps(
                {"harvested_at": utc_now(), "memory_id": memory_id, "status": status},
                separators=(",", ":"),
                sort_keys=True,
            )
            + "\n"
        )


def append_corpus_line(
    path: str | Path, *, fact: str, source_turn: str, probe: str, probe_author: str = "user"
) -> None:
    """Append one validated corpus line; loudly reject empty fields.

    ``probe_author`` records provenance: gate-1 recall over assistant-authored
    probes is a weaker instrument than over user-authored ones, and the
    corpus must never hide which is which. The golden loader ignores the
    extra field.
    """
    for name, value in (("fact", fact), ("source_turn", source_turn), ("probe", probe)):
        if not value.strip():
            raise ValueError(f"corpus line has an empty {name}")
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as sink:
        sink.write(
            json.dumps(
                {
                    "fact": fact.strip(),
                    "probe": probe.strip(),
                    "probe_author": probe_author,
                    "source_turn": source_turn.strip(),
                },
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            + "\n"
        )


def candidates(database: db.Database, harvested: set[str]) -> list[HarvestCandidate]:
    """Current memories not yet presented, each with its originating user turn."""
    events_by_id = {event.event_id: event for event in events.list_events(database)}
    found: list[HarvestCandidate] = []
    for memory in memories.list_current(database):
        if memory.memory_id in harvested or memory.subject_key.startswith("golden."):
            continue
        if not memory.value:
            continue
        source_turn = memory.source_span or memory.value
        event = events_by_id.get(memory.source_event_id or "")
        if event is not None and event.session_id is not None:
            user_turn, _assistant = sessions.get_turn_pair(
                database,
                session_id=event.session_id,
                user_turn_id=event.payload["user_turn_id"],
                assistant_turn_id=event.payload["assistant_turn_id"],
            )
            source_turn = user_turn.content
        found.append(HarvestCandidate(memory=memory, source_turn=source_turn))
    return found


def _count(facts_path: str | Path) -> None:
    path = Path(facts_path)
    total = len(load_facts(path)) if path.exists() else 0
    print(f"{total}/{CORPUS_TARGET} facts in {path}")


def _add(facts_path: str | Path) -> None:
    fact = input("fact: ").strip()
    source_turn = input("source_turn (what you said): ").strip()
    probe = input("probe (how you'd naturally ask later): ").strip()
    append_corpus_line(facts_path, fact=fact, source_turn=source_turn, probe=probe)
    _count(facts_path)


def _harvest(
    database_path: str, facts_path: str, harvested_path: str, probe_author: str = "user"
) -> None:
    database = db.Database(database_path)
    pending = candidates(database, load_harvested(harvested_path))
    if not pending:
        print("nothing new to harvest")
        _count(facts_path)
        return
    print(
        f"{len(pending)} stored fact(s) to consider — enter accepts the draft, "
        f"type to reword, [s]kip, [q]uit"
    )
    for candidate in pending:
        memory = candidate.memory
        print(f"\nyou said> {candidate.source_turn}")
        print(f"stored   > [{memory.subject_key}] {memory.value}")
        raw = input(f"fact [{memory.value}]: ").strip()
        if raw.lower() == "q":
            break
        if raw.lower() == "s":
            record_harvest(harvested_path, memory.memory_id, "skipped")
            continue
        fact = raw or memory.value
        probe = ""
        while not probe:
            probe = input("probe (how you'd naturally ask later, q to quit): ").strip()
            if probe.lower() == "q":
                _count(facts_path)
                return
        append_corpus_line(
            facts_path,
            fact=fact,
            source_turn=candidate.source_turn,
            probe=probe,
            probe_author=probe_author,
        )
        record_harvest(harvested_path, memory.memory_id, "accepted")
    _count(facts_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the gate-1 user corpus.")
    parser.add_argument("command", choices=["harvest", "add", "count"])
    parser.add_argument("--database", default="harness.db")
    parser.add_argument("--facts", default="tests/evals/retrieval/facts.jsonl")
    parser.add_argument("--harvested", default="data/corpus_harvested.jsonl")
    parser.add_argument(
        "--probe-author",
        choices=("user", "assistant"),
        default="user",
        help="record who authored harvest probes (default: user)",
    )
    args = parser.parse_args()

    if args.command == "count":
        _count(args.facts)
    elif args.command == "add":
        _add(args.facts)
    else:
        _harvest(args.database, args.facts, args.harvested, args.probe_author)


if __name__ == "__main__":
    main()
