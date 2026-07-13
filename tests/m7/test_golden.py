from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.config import MemorySettings
from harness.eval.golden import load_facts, run
from harness.llm.fake import FakeLLM
from harness.store import db

FACTS = Path(__file__).resolve().parents[1] / "golden" / "facts.jsonl"


@pytest.mark.asyncio
async def test_golden_runner_reports_recall_and_writes_json(tmp_path):
    database = db.Database(tmp_path / "golden.db")
    db.initialize(database, vector_dimension=8)
    report_path = tmp_path / "golden-report.json"

    report = await run(
        database,
        FakeLLM(dimension=8),
        facts_path=FACTS,
        report_path=report_path,
        embedding_dimension=8,
    )

    assert len(load_facts(FACTS)) == 50
    assert report["total"] == 50
    assert report["recall"] >= 0.90
    assert json.loads(report_path.read_text(encoding="utf-8")) == report


@pytest.mark.asyncio
async def test_duplicate_equal_facts_score_as_equivalent_answers(tmp_path):
    database = db.Database(tmp_path / "golden.db")
    db.initialize(database, vector_dimension=8)
    facts = tmp_path / "facts.jsonl"
    facts.write_text(
        "\n".join(
            json.dumps({"fact": "Blend", "source_turn": "Interviewing at Blend", "probe": probe})
            for probe in ("Which company?", "Where am I interviewing?")
        )
        + "\n",
        encoding="utf-8",
    )

    report = await run(
        database,
        FakeLLM(dimension=8),
        facts_path=facts,
        report_path=tmp_path / "report.json",
        settings=MemorySettings(max_injected=1),
        embedding_dimension=8,
    )

    assert report["recalled"] == 2
