"""Acceptance tests for real-assembly capture.

Run from repo root: .venv/bin/python -m pytest training/harvest/tests -q
"""

from __future__ import annotations

import json

from harness.memory.extraction import (
    EXTRACTION_GUIDANCE,
    EXTRACTION_PROMPT,
    build_extraction_messages,
)
from harness.memory.retrieval import RELEVANCE_PROMPT
from training.harvest.capture import capture_extraction, capture_relevance


def _candidate(memory_id, subject_key, value):
    return {
        "memory_id": memory_id,
        "subject_key": subject_key,
        "value": value,
        "trust_tier": "user",
        "provenance": "user_stated",
    }


def test_capture_uses_authentic_harness_assembly():
    # The system prompt must be byte-identical to what the harness sends — the
    # capture module must never re-hardcode the format.
    result = capture_extraction("I moved to Brooklyn last month.")
    assert result.kept
    assert result.messages is not None
    assert result.messages[0]["content"] == f"{EXTRACTION_PROMPT}\n\n{EXTRACTION_GUIDANCE}"
    # And the user message matches the real builder shape for the abstracted text.
    expected = build_extraction_messages(
        result.messages[1]["content"]
        .split("]\n", 1)[1]
        .rsplit("\n[END", 1)[0],
        source_kind="session",
    )
    assert result.messages[1]["content"] == expected[1]["content"]


def test_capture_abstracts_before_assembly():
    result = capture_extraction("I moved to Brooklyn last month.")
    assert result.kept
    joined = result.messages[1]["content"]
    assert "Brooklyn" not in joined  # redacted before it reached the assembly
    assert "<PLACE>" in joined
    assert result.abstractions >= 1


def test_capture_drops_sensitive():
    result = capture_extraction("I'm allergic to penicillin.")
    assert not result.kept
    assert result.reason == "sensitive:health"
    assert result.messages is None


def test_capture_drops_secret():
    result = capture_extraction("My deploy key is AKIA1234567890ABCDEF for the push.")
    assert not result.kept
    assert result.reason.startswith("secret:")


def test_capture_skips_smalltalk():
    # Mirrors the real extractor: smalltalk turns never reach the model, so
    # there is no inference example to match.
    result = capture_extraction("thanks!")
    assert not result.kept
    assert result.reason == "smalltalk"


# --- relevance capture ---
def test_capture_relevance_authentic_and_redacted():
    result = capture_relevance(
        ["Where do I work?"],
        [_candidate("m1", "profile.employer", "Northwind Labs")],
    )
    assert result.kept
    assert result.call_site == "relevance"
    # System prompt byte-identical to the harness builder.
    assert result.messages[0]["content"] == RELEVANCE_PROMPT
    payload = json.loads(result.messages[1]["content"])
    # Ids/labels preserved; the user-derived value is abstracted.
    assert payload["candidates"][0]["memory_id"] == "m1"
    assert "Northwind" not in result.messages[1]["content"]
    assert "<NAME>" in payload["candidates"][0]["value"]
    assert result.abstractions >= 1


def test_capture_relevance_drops_sensitive_candidate():
    result = capture_relevance(
        ["What should I do this week?"],
        [_candidate("m1", "health.note", "I see a therapist on Tuesdays")],
    )
    assert not result.kept
    assert result.reason.startswith("sensitive")
    assert result.messages is None


def test_capture_relevance_drops_sensitive_query():
    result = capture_relevance(
        ["What did my doctor say?"],
        [_candidate("m1", "profile.city", "Reno")],
    )
    assert not result.kept
    assert result.reason.startswith("sensitive")
