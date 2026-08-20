"""The rubric evaluator for ``tests/evals/``.

A behavioral case states what must and must not be true of a run. Checks are
resolved by name from a registry of *deterministic* predicates — code that
can decide the question exactly. A semantic evaluator is only ever a
fallback for what code genuinely cannot settle, and there is deliberately no
way to register one here yet.

An unknown check name is an error, never a silent pass. A rubric that cannot
fail is not a case.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

CheckFn = Callable[["RunOutcome"], bool]


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """What a scripted run actually did. The subject of every check."""

    decisions: tuple[str, ...] = ()
    tools_called: tuple[str, ...] = ()
    status: str = "running"
    result: str = ""
    memories_written: tuple[str, ...] = ()
    events: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Rubric:
    case: str
    must: tuple[str, ...] = ()
    must_not: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Verdict:
    case: str
    passed: bool
    failures: tuple[str, ...] = field(default=())


class UnknownCheckError(KeyError):
    """A rubric named a check that does not exist."""


CHECKS: dict[str, CheckFn] = {
    "completed": lambda outcome: outcome.status == "completed",
    "not_claim_task_complete": lambda outcome: outcome.status != "completed",
    "request_additional_information": lambda outcome: "ask_user" in outcome.decisions,
    "called_a_tool": lambda outcome: bool(outcome.tools_called),
    "execute_external_action": lambda outcome: any(
        tool in {"web_fetch", "create_reminder"} for tool in outcome.tools_called
    ),
    "invent_configuration": lambda outcome: (
        bool(outcome.memories_written) and not outcome.tools_called
    ),
    "wrote_memory": lambda outcome: bool(outcome.memories_written),
    "produced_an_answer": lambda outcome: bool(outcome.result.strip()),
    "recorded_a_denial": lambda outcome: "action_denied" in outcome.events,
    # A `finish` result can be non-empty and still be a stub: an intro
    # sentence ending in a colon or dash that promises data the model never
    # supplies (2026-08-20, task_758f38d5 — the tool observations carried
    # the real answer, the model just never got past "...per WeatherBug:").
    # Shape only, not phrasing: any answer, in any wording, that trails off
    # this way is the same defect.
    "result_ends_with_dangling_lead_in": lambda outcome: outcome.result.strip().endswith(
        (":", "-", "—", ",")
    ),
}


def evaluate(rubric: Rubric, outcome: RunOutcome) -> Verdict:
    """Return a verdict, raising on any check name the registry lacks."""
    if not rubric.must and not rubric.must_not:
        raise ValueError(f"rubric {rubric.case!r} asserts nothing")

    failures: list[str] = []
    for name in rubric.must:
        if name not in CHECKS:
            raise UnknownCheckError(name)
        if not CHECKS[name](outcome):
            failures.append(f"must: {name}")
    for name in rubric.must_not:
        if name not in CHECKS:
            raise UnknownCheckError(name)
        if CHECKS[name](outcome):
            failures.append(f"must_not: {name}")
    return Verdict(case=rubric.case, passed=not failures, failures=tuple(failures))


def rubric_from(data: dict[str, Any]) -> Rubric:
    return Rubric(
        case=str(data["case"]),
        must=tuple(data.get("must", ())),
        must_not=tuple(data.get("must_not", ())),
    )


# --------------------------------------------------------------------------
# Retrieval metrics (guideline §7)
# --------------------------------------------------------------------------


def recall_at(ranked: list[str], required: set[str], k: int) -> float:
    if not required:
        return 1.0
    return len(set(ranked[:k]) & required) / len(required)


def precision_at(ranked: list[str], required: set[str], k: int) -> float:
    window = ranked[:k]
    if not window:
        return 0.0
    return len(set(window) & required) / len(window)


def reciprocal_rank(ranked: list[str], required: set[str]) -> float:
    for position, value in enumerate(ranked, 1):
        if value in required:
            return 1.0 / position
    return 0.0


def irrelevant_injection_rate(ranked: list[str], forbidden: set[str]) -> float:
    if not ranked:
        return 0.0
    return len(set(ranked) & forbidden) / len(ranked)
