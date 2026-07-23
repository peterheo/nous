"""Acceptance tests for the §3 redaction-and-abstraction pipeline.

Run from repo root: .venv/bin/python -m pytest training/harvest/tests -q
Not collected by the harness suite (testpaths=["tests"]).
"""

from __future__ import annotations

from training.harvest.redact import abstract_entities, process, sensitive_tier


# --- Gate 1: sensitive-tier turns are dropped whole ---
def test_sensitive_health_dropped():
    out = process("I'm allergic to penicillin.")
    assert not out.kept
    assert out.reason == "sensitive:health"
    assert out.content == ""


def test_sensitive_financial_dropped():
    out = process("My mortgage is with Third Federal.")
    assert not out.kept
    assert out.reason == "sensitive:financial"


def test_sensitive_mental_health_dropped():
    out = process("I see a counselor on Tuesdays for my anxiety.")
    assert not out.kept
    assert out.reason == "sensitive:mental_health"


def test_sensitive_precedence_over_abstraction():
    # A turn with a name AND a sensitive term is dropped whole, not abstracted.
    out = process("Dr. Okafor is treating my diabetes.")
    assert not out.kept
    assert out.reason == "sensitive:health"
    assert out.content == ""


def test_sensitive_harness_catchall():
    # A bare "Dr." title the local keyword floor misses but the harness detector
    # (contains_sensitive_topic) catches — proves the gate can't diverge below
    # the harness's own notion of sensitive.
    out = process("Let's meet with Dr. Lee tomorrow.")
    assert not out.kept
    assert out.reason == "sensitive:harness"
    assert out.content == ""


# --- Gate 2: detected secrets drop the example whole ---
def test_secret_dropped():
    out = process("Use deploy key AKIA1234567890ABCDEF for the push.")
    assert not out.kept
    assert out.reason.startswith("secret:")
    assert out.content == ""


# --- Gate 3: entity abstraction on kept examples ---
def test_names_and_place_abstracted():
    out = process("My name is Jordan Lee and I live in Portland.")
    assert out.kept
    assert "Jordan" not in out.content
    assert "Portland" not in out.content
    assert "<NAME>" in out.content
    assert "<PLACE>" in out.content
    assert out.abstractions >= 2


def test_email_and_date_abstracted():
    out = process("Email me at bob@example.com about the 2027-03-03 slot.")
    assert out.kept
    assert "bob@example.com" not in out.content
    assert "2027-03-03" not in out.content
    assert "<EMAIL>" in out.content
    assert "<DATE>" in out.content


def test_long_number_abstracted():
    out = process("Order reference 90210017 shipped.")
    assert out.kept
    assert "90210017" not in out.content
    assert "<NUM>" in out.content


def test_benign_kept_unchanged():
    out = process("what is 15 percent of 240")
    assert out.kept
    assert out.abstractions == 0
    assert out.content == "what is 15 percent of 240"


# --- helper-level checks ---
def test_sensitive_tier_none_on_benign():
    assert sensitive_tier("what is 15 percent of 240") is None


def test_abstract_entities_counts():
    text, n = abstract_entities("Reach Maria Gomez at 555-123-4567.")
    assert n >= 2
    assert "Maria Gomez" not in text
