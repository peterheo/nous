"""Executable wrapper for the offline golden-set evaluator."""

from __future__ import annotations

import argparse
import asyncio
import json

from harness.eval.golden import GoldenFact, load_facts, run
from harness.llm.fake import FakeLLM
from harness.store import db

__all__ = ["GoldenFact", "load_facts", "run"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the deterministic memory golden set.")
    parser.add_argument("--facts", default="tests/evals/retrieval/facts.jsonl")
    parser.add_argument("--report", default="golden-report.json")
    parser.add_argument("--database", default="golden.db")
    parser.add_argument("--dimension", type=int, default=8)
    args = parser.parse_args()

    database = db.Database(args.database)
    db.initialize(database, vector_dimension=args.dimension)
    report = asyncio.run(
        run(
            database,
            FakeLLM(dimension=args.dimension),
            facts_path=args.facts,
            report_path=args.report,
            embedding_dimension=args.dimension,
        )
    )
    print(json.dumps({key: report[key] for key in ("total", "recalled", "recall")}, indent=2))


if __name__ == "__main__":
    main()
