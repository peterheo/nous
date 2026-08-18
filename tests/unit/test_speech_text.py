"""The TTS text normalizer (invariant 15): markers out, words intact."""

from __future__ import annotations

import pytest

from harness.speech_text import to_speech


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        # Inline emphasis — the reported failure, where `**` was read aloud.
        ("**Yes.** That is the *third* run.", "Yes. That is the third run."),
        ("___all three___ and __two__ and _one_", "all three and two and one"),
        ("~~struck~~ through", "struck through"),
        # Block scaffolding: heading, quote, bullet, rule.
        ("### Heading here", "Heading here"),
        ("> quoted **text**", "quoted text"),
        ("- one\n* two\n+ three", "one\ntwo\nthree"),
        ("before\n\n---\n\nafter", "before\n\nafter"),
        # An ordered list's numbers are words, so they stay.
        ("1. first\n2. second", "1. first\n2. second"),
        # Code keeps its contents; only the fence and the span markers go.
        ("Use `max_tool_rounds` in the config.", "Use max tool rounds in the config."),
        ("```python\nprint(1)\n```", "print(1)"),
        # A link speaks its label, not its target.
        ("See [the spec](https://example.com/x) for it.", "See the spec for it."),
        ("![a diagram](file.png) follows", "a diagram follows"),
        # A table reads as its cells.
        ("| a | b |\n| --- | --- |\n| 1 | 2 |", "a, b\n1, 2"),
        # An identifier is words to a listener, not punctuation.
        ("set max_tool_rounds now", "set max tool rounds now"),
        # Prose with nothing to strip comes back byte-identical.
        ("Nothing to strip here at all.", "Nothing to strip here at all."),
    ],
)
def test_every_marker_family_is_removed_and_its_words_kept(written: str, spoken: str) -> None:
    assert to_speech(written) == spoken


@pytest.mark.parametrize(
    "written",
    [
        "A stray * marker and ** another.",
        "**opened but never closed",
        "a ~~half struck sentence",
    ],
)
def test_unbalanced_markers_are_still_not_spoken(written: str) -> None:
    # Balanced markup is the easy half. What actually reaches the engine is
    # often a marker the model opened and never closed, and a pair-matching
    # stripper would hand that one straight to the speaker.
    assert "*" not in to_speech(written)
    assert "~" not in to_speech(written)


def test_text_that_is_only_markers_has_nothing_to_speak() -> None:
    # The route turns this into a 422 rather than asking the engine to
    # synthesize an empty string.
    assert to_speech("***") == ""
    assert to_speech("   \n\n  ") == ""


def test_no_word_is_dropped_from_a_formatted_reply() -> None:
    # The property that lets this sit on the boundary: a listener hears what a
    # reader sees with the formatting applied. Never less.
    written = (
        "### What changed\n\n"
        "- The **judge** is back, on `vLLM`.\n"
        "- Schemas were swept — see [the entry](https://example.com/d).\n"
    )
    spoken = to_speech(written)
    for word in ("What", "changed", "judge", "vLLM", "Schemas", "swept", "the", "entry"):
        assert word in spoken
    assert not set("*`") & set(spoken)
    assert "](" not in spoken


def test_normalization_never_lengthens_the_text() -> None:
    # §5.4's cap is enforced on the raw body, before this runs. That ordering is
    # only safe because normalizing cannot grow the string.
    written = "**bold** `code` [label](https://example.com) # heading _under_ | a | b |"
    assert len(to_speech(written)) <= len(written)
