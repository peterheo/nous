"""Every JSON Schema the harness sends through ``chat_structured``, enumerated.

Grammar backends disagree about which JSON Schema keywords they accept, and
they disagree badly: vLLM answers a strict schema carrying `uniqueItems` with
HTTP 500 and an empty error message, while llama.cpp accepts the identical
document. That single keyword on the relevance judge made every retrieval run
unjudged from the 2026-08-16 engine swap until it was found on 2026-08-17 —
invisibly, because the judge fails open by design.

Nothing offline could have caught it. The fake model never sees a schema, so
the only two things that can are a keyword allowlist vetted against a real
engine and a live sweep that posts each of these schemas to the configured
server. Both consume this module: `tests/unit/test_model_interface.py` for the
first, `tests/live/test_commissioning.py` for the second.

`SUPPORTED_KEYWORDS` is *evidence*, not a reading of any specification: every
keyword in it appears in a schema below that the deployed vLLM build accepted
(2026-08-17 sweep). Adding one is a live-sweep act, not an editorial one.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_KEYWORDS: frozenset[str] = frozenset(
    {
        "additionalProperties",
        "const",
        "description",
        "enum",
        "items",
        "maxItems",
        "maxLength",
        "minItems",
        "minLength",
        "oneOf",
        "pattern",
        "properties",
        "required",
        "type",
    }
)


def structured_schemas() -> dict[str, dict[str, Any]]:
    """Name → schema for every structured call the harness makes.

    Schemas that vary with runtime input are represented by the widest shape
    they can take, since a keyword rejection depends on the shape and never on
    the enum values filled into it. Imports are local: this module is a
    registry of callers, and importing it must not drag the API router into
    the LLM package's import graph.
    """
    from harness.agent.plan import _plan_schema
    from harness.agent.schema import DECISION_SCHEMA
    from harness.api.routers.chat import CONTROL_SCHEMA
    from harness.ingest.pipeline import ingest_extraction_schema
    from harness.initiative.compose import NARRATIVE_SCHEMA
    from harness.memory.answers import answer_schema
    from harness.memory.contradiction import CONTRADICTION_SCHEMA
    from harness.memory.extraction import extraction_schema
    from harness.memory.retrieval import _relevance_schema

    return {
        "chat_control": CONTROL_SCHEMA,
        "agent_decision": DECISION_SCHEMA,
        "agent_plan": _plan_schema(["web_search", "web_fetch"]),
        "extraction": extraction_schema(lifecycle_enabled=True),
        "ingest_extraction": ingest_extraction_schema(lifecycle_enabled=True),
        "relevance": _relevance_schema(["mem_probe_a", "mem_probe_b"]),
        "contradiction": CONTRADICTION_SCHEMA,
        "initiative_narrative": NARRATIVE_SCHEMA,
        "answer_distillation": answer_schema(max_claims=8),
    }


def unsupported_keywords(schema: Any) -> set[str]:
    """Every keyword in ``schema`` that no engine sweep has vouched for.

    Walks the whole document, because the keyword that broke the judge sat two
    levels down beside an `items` that was itself fine. Values under
    `properties` and `enum` are data, not keywords, so their names are not
    inspected — a memory whose field is legitimately called `uniqueItems`
    would otherwise read as a rejection.
    """
    if isinstance(schema, list):
        return set().union(*(unsupported_keywords(item) for item in schema)) if schema else set()
    if not isinstance(schema, dict):
        return set()
    found: set[str] = set()
    for keyword, value in schema.items():
        if keyword not in SUPPORTED_KEYWORDS:
            found.add(keyword)
            continue
        if keyword == "properties" and isinstance(value, dict):
            found |= set().union(set(), *(unsupported_keywords(item) for item in value.values()))
        elif keyword != "enum":
            found |= unsupported_keywords(value)
    return found
