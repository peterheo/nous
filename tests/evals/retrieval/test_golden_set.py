"""The golden retrieval set (invariants 4 and 5).

Ranking outcomes and admission, never embedding similarity values. The
threshold is the previous measurement, recorded here — a regression gate,
not an absolute score, because the fake embedder's absolute numbers mean
nothing outside this suite.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.config import MemorySettings
from harness.eval.golden import load_facts, run
from tests.support.rubric import (
    irrelevant_injection_rate,
    precision_at,
    recall_at,
    reciprocal_rank,
)

FACTS = Path(__file__).with_name("facts.jsonl")

# Measured 2026-07-28: 50 of 50 probes retrieve their own fact. The fake
# embedder is deterministic, so this is exactly reproducible and any drop at
# all is a real ranking regression — hence a floor of 1.0 rather than a
# margin. Never lower it to make a red run green; find what changed.
RECALL_FLOOR = 1.0


def test_the_fact_file_loads_and_every_case_is_complete():
    facts = load_facts(FACTS)

    assert len(facts) >= 20, "the golden set has shrunk"
    assert all(fact.fact and fact.source_turn and fact.probe for fact in facts)
    assert len({fact.probe for fact in facts}) == len(facts), "duplicate probe"


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('{"fact": "a", "source_turn": "b"}', "missing probe"),
        ('{"fact": "", "source_turn": "b", "probe": "c"}', "empty field"),
    ],
)
def test_a_malformed_fact_file_is_refused_with_its_line_number(tmp_path, line, message):
    """A silently skipped case is a case that stops protecting anything."""
    path = tmp_path / "broken.jsonl"
    path.write_text(line + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="line 1"):
        load_facts(path)


@pytest.mark.slow
async def test_the_golden_set_does_not_regress(database, fake_llm, tmp_path):
    """Each probe should retrieve its own fact. This runs the real
    extraction and retrieval path against the fake model, so what it
    measures is ranking behaviour, not model quality."""
    report = await run(
        database,
        fake_llm,
        facts_path=FACTS,
        report_path=tmp_path / "golden-report.json",
        settings=MemorySettings(max_injected=20),
        embedding_dimension=8,
    )

    assert report["recall"] >= RECALL_FLOOR, (
        f"retrieval regressed: recall {report['recall']} < {RECALL_FLOOR}"
    )


def test_a_query_is_scored_on_required_and_forbidden_results():
    """The §7 shape: each query names what must come back and what must
    not. Scoring is exact, so no judge is involved."""
    ranked = ["memory_42", "memory_17", "memory_99"]
    required = {"memory_42"}
    forbidden = {"memory_17", "memory_99"}

    assert recall_at(ranked, required, 1) == 1.0
    assert reciprocal_rank(ranked, required) == 1.0
    assert precision_at(ranked, required, 3) == pytest.approx(1 / 3)
    assert irrelevant_injection_rate(ranked, forbidden) == pytest.approx(2 / 3)
