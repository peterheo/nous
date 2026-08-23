"""Extraction prompt probes against a real model.

Auto-marked ``live`` by ``tests/conftest.py`` and deselected from every
default run. The fake LLM proves extraction is wired; it cannot prove the
prompt wording lands, so `tests/CLAUDE.md`'s "a prompt change is not done
until it is probed live" applies here. These are the exact misses recorded
in DECISIONS.md 2026-08-21: run before editing ``EXTRACTION_GUIDANCE`` to
capture the red baseline, then again after, per the spec's red-before-green
instruction.

    .venv/bin/pytest -q -m live tests/live/test_extraction_probes.py
"""

from __future__ import annotations

import httpx
import pytest

from harness.config import load
from harness.llm.client import LLMClient
from harness.memory.extraction import (
    EXTRACTION_SCHEMA_NAME,
    _span_sentence_is_question,
    build_extraction_messages,
    extraction_schema,
)

CONFIG = "config.toml"

TURNS = [
    pytest.param(
        "I'm vegetarian — will that be hard in Japan?",
        True,
        id="vegetarian_question",
    ),
    pytest.param(
        "My budget is about $3000 for 10 days, not including flights.",
        True,
        id="budget_statement",
    ),
    pytest.param(
        "What's good to eat in Kyoto? I love trying local street food.",
        True,
        id="kyoto_food",
    ),
    pytest.param(
        "I've been trying to learn to make fresh pasta.",
        True,
        id="fresh_pasta",
    ),
    pytest.param(
        "I'm vegetarian and my budget is $3000 — also I've been learning to "
        "make pasta, which should help since I can't eat much of the food "
        "on a cruise if it's not vegetarian friendly.",
        True,
        id="multi_clause",
    ),
    pytest.param(
        "thanks, that's really helpful",
        False,
        id="negative_control",
    ),
]


@pytest.fixture(scope="module")
def settings():
    try:
        return load(CONFIG)
    except FileNotFoundError:  # pragma: no cover - only on a bare checkout
        pytest.skip(f"{CONFIG} is absent")


def reachable(url: str) -> bool:
    try:
        httpx.get(f"{url}/health", timeout=2.0)
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        try:
            httpx.get(url, timeout=2.0)
        except Exception:  # noqa: BLE001
            return False
    return True


@pytest.mark.parametrize(("turn", "expect_candidate"), TURNS)
async def test_extraction_prompt_catches_stated_personal_facts(settings, turn, expect_candidate):
    """Every observed miss from the 22-turn stress test, plus a negative
    control, run against the real model with the real prompt."""
    if not reachable(settings.llm.base_url):
        pytest.skip(f"generation endpoint {settings.llm.base_url} is not reachable")

    client = LLMClient(llm=settings.llm, embeddings=settings.embeddings)
    try:
        messages = build_extraction_messages(turn, source_kind="chat_turn")
        response = await client.chat_structured(
            messages,
            schema_name=EXTRACTION_SCHEMA_NAME,
            schema=extraction_schema(),
        )
    finally:
        await client.aclose()

    candidates = response.get("memories", [])
    assert isinstance(candidates, list), f"turn={turn!r} candidates={candidates!r}"

    if not expect_candidate:
        assert candidates == [], f"turn={turn!r} candidates={candidates!r}"
        return

    assert candidates, f"turn={turn!r} candidates={candidates!r}"
    for candidate in candidates:
        span = candidate.get("source_span", "")
        assert span in turn, f"turn={turn!r} candidates={candidates!r}"
        if _span_sentence_is_question(turn, span):
            assert candidate.get("evidence_kind") == "presupposition", (
                f"turn={turn!r} candidates={candidates!r}"
            )
