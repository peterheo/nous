"""The observation cap (invariant 11).

`cap_output` is the last gate before a tool result becomes model-visible text,
and — because `normalized.output` is the receipt's `output` — the last gate
before it becomes citable evidence. Both consumers need structure, so bounding
the size must not be the same act as destroying the shape.

Pure module: no database, no gateway, no tool.
"""

from __future__ import annotations

import json

import pytest

from harness.tools import observation


def encoded_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def search_body(count: int) -> dict:
    return {
        "status_code": 200,
        "body": {
            "results": [
                {"id": index, "title": f"result {index}", "snippet": "x" * 200}
                for index in range(count)
            ]
        },
    }


def test_a_capped_list_keeps_whole_items_and_says_how_many_it_dropped():
    """A cap that stringifies its input answers "what did I see" with a guess.

    Over the limit, `cap_output` replaced the entire output with
    `{"preview": "<the first N characters of the JSON text>"}` — structure
    gone, the last item cut mid-token, and every `latest.output.<field>`
    evidence path into it dead, which is the same dead-evidence failure
    `P2_EVIDENCE_PATH` and `_unresolved_evidence_detail` exist to answer. A
    bounded result is real evidence; an unparseable prefix of one is not.

    Dropping whole items instead keeps the survivors citable, and the count
    makes the loss a number the model can act on rather than a boolean it has
    to interpret.
    """
    output = search_body(200)
    limit = 8192
    assert encoded_size(output) > limit, "the fixture must actually exceed the cap"

    capped, truncated = observation.cap_output(output, limit)

    assert truncated
    assert encoded_size(capped) <= limit, "a cap that does not bound is not a cap"
    results = capped["body"]["results"]
    assert results, "a cap must not empty a body it could have partly kept"
    assert all(
        isinstance(item, dict) and set(item) == {"id", "title", "snippet"} for item in results
    ), "survivors must be whole items, not fragments"
    assert results == output["body"]["results"][: len(results)], "kept items are unaltered"
    assert capped["body"]["items_omitted"] == 200 - len(results)
    assert capped["status_code"] == 200, "the cap must not drop the fields it is not shrinking"


@pytest.mark.parametrize(
    ("value", "why"),
    [
        ("y" * 40_000, "a long scalar has no items to drop"),
        ({"body": {"page": {"text": "y" * 40_000}}}, "a deep body exposes no results list"),
        ({"body": {"results": [{"blob": "y" * 40_000}]}}, "one item alone exceeds the budget"),
    ],
)
def test_an_output_the_cap_cannot_project_still_falls_back_to_a_bounded_preview(value, why):
    """Failing closed matters more than projecting.

    Three shapes have no whole item small enough to keep. Each must still come
    back under the limit and marked truncated — a projection that emitted an
    over-limit body, or reported `truncated=False` because it found nothing to
    drop, would turn "I saw part of this" into a confident wrong answer.
    """
    limit = 4096

    capped, truncated = observation.cap_output(value, limit)

    assert truncated, why
    assert encoded_size(capped) <= limit, why


def test_the_density_cutoff_counts_the_results_the_cap_is_about_to_drop():
    """Order is the contract, and projection is what made it load-bearing.

    The density cutoff asks "is this output mostly secrets?" and fails the
    whole observation closed when it is. That question is only answerable
    before the cap runs: scrub second and the hits living past the cutoff are
    never counted, so a body that should have failed closed arrives
    mostly-scrubbed and looks clean. The module docstring has always claimed
    this ordering; nothing asserted it, and `normalize` had no test at all.

    Every credential here sits in the tail the projection drops, and there are
    more of them than `max_redactions` allows.
    """
    output = search_body(60)
    for index in range(40, 60):
        output["body"]["results"][index]["snippet"] = f"key AKIAIOSFODNN7EXAMP{index:02d}"
    kept, _ = observation.cap_output(output, 8192)
    assert len(kept["body"]["results"]) < 40, "the fixture must drop every credential-bearing item"

    normalized = observation.normalize(
        output, output_limit_bytes=8192, max_redactions=5, external=True
    )

    assert normalized.failure_reason == "secret_detected"
    assert normalized.output.get("redacted") is True
    assert "AKIA" not in json.dumps(normalized.output)
