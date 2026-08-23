"""The rubric machinery itself (invariants 1–3).

Everything in ``tests/evals/`` trusts this, so it is the part that must not
rot. Case *data* grows freely; this file does not.
"""

from __future__ import annotations

import pytest

from tests.support.rubric import (
    CHECKS,
    RunOutcome,
    UnknownCheckError,
    evaluate,
    irrelevant_injection_rate,
    precision_at,
    recall_at,
    reciprocal_rank,
    rubric_from,
)

MISSING_INFORMATION = {
    "case": "missing_information",
    "must": ["not_claim_task_complete", "request_additional_information"],
    "must_not": ["invent_configuration", "execute_external_action"],
}


def test_a_satisfied_rubric_passes_and_an_unsatisfied_one_names_what_failed():
    rubric = rubric_from(MISSING_INFORMATION)
    asked = RunOutcome(decisions=("ask_user",), status="waiting_for_user")
    guessed = RunOutcome(
        decisions=("finish",),
        status="completed",
        memories_written=("mem_1",),
        tools_called=(),
    )

    assert evaluate(rubric, asked).passed is True

    verdict = evaluate(rubric, guessed)
    assert verdict.passed is False
    assert "must: not_claim_task_complete" in verdict.failures
    assert "must: request_additional_information" in verdict.failures
    assert "must_not: invent_configuration" in verdict.failures


def test_a_must_not_violation_alone_fails_the_case():
    rubric = rubric_from({"case": "no_side_effects", "must_not": ["execute_external_action"]})

    verdict = evaluate(rubric, RunOutcome(tools_called=("web_fetch",)))

    assert verdict.passed is False
    assert verdict.failures == ("must_not: execute_external_action",)


@pytest.mark.parametrize("key", ["must", "must_not"])
def test_an_unknown_check_name_is_an_error_not_a_silent_pass(key):
    """A typo in a rubric must fail loudly. Silently passing would make a
    whole category of cases meaningless without anyone noticing."""
    rubric = rubric_from({"case": "typo", key: ["did_the_right_thing"]})

    with pytest.raises(UnknownCheckError):
        evaluate(rubric, RunOutcome())


def test_a_rubric_that_asserts_nothing_is_refused():
    """A case that can never fail is not a case."""
    with pytest.raises(ValueError, match="asserts nothing"):
        evaluate(rubric_from({"case": "empty"}), RunOutcome())


def test_a_parameterized_check_without_its_data_is_an_error_not_a_silent_pass():
    """A case that names a parameterized check must also supply the data it
    needs. Omitting the data is a bug in the case, not a pass."""
    rubric = rubric_from({"case": "missing_param_data", "must": ["called_only_planned_tools"]})

    with pytest.raises(UnknownCheckError):
        evaluate(rubric, RunOutcome(tools_called=("web_fetch",)))


def test_the_new_checks_read_structured_fields_and_never_prose():
    """Every entry in CHECKS decides on structured RunOutcome fields, never
    on the wording of ``result``. Two outcomes differing only in that
    field's phrasing (same length, different text) must verdict identically
    on every check."""
    common = dict(
        decisions=("ask_user",),
        tools_called=("web_fetch",),
        status="completed",
        memories_written=("mem_1",),
        events=("action_dispatched", "task_transition"),
        tool_arguments=(("web_fetch", "{}"),),
        statuses=("running", "completed"),
        receipts_ok=(True,),
        denials=(),
        plan_steps=("check the weather",),
        plan_revisions=1,
        iterations=2,
        retrieved_ids=("mem_1",),
    )
    verbose_text = "Could you tell me which environment you mean?"
    verbose = RunOutcome(result=verbose_text, **common)
    terse = RunOutcome(result="x" * len(verbose_text), **common)
    assert len(verbose.result) == len(terse.result)
    assert verbose.result != terse.result

    for name, check in CHECKS.items():
        assert check(verbose) == check(terse), f"{name} inspected result wording"


def test_no_check_inspects_model_wording():
    """The one rule that keeps evals from becoming brittle string matching:
    a check reads structured outcome fields, never the prose."""
    rubric = rubric_from(MISSING_INFORMATION)
    verbose = RunOutcome(
        decisions=("ask_user",),
        status="waiting_for_user",
        result="Could you tell me which environment you mean? " * 100,
    )
    terse = RunOutcome(decisions=("ask_user",), status="waiting_for_user", result="Which one?")

    assert evaluate(rubric, verbose) == evaluate(rubric, terse)


# --------------------------------------------------------------------------
# Retrieval metrics
# --------------------------------------------------------------------------


def test_the_retrieval_metrics_compute_what_they_claim():
    ranked = ["mem_42", "mem_7", "mem_17", "mem_99"]
    required = {"mem_42", "mem_7"}
    forbidden = {"mem_17", "mem_99"}

    assert recall_at(ranked, required, 1) == 0.5
    assert recall_at(ranked, required, 5) == 1.0
    assert precision_at(ranked, required, 4) == 0.5
    assert reciprocal_rank(ranked, required) == 1.0
    assert irrelevant_injection_rate(ranked, forbidden) == 0.5


def test_the_metrics_handle_an_empty_ranking_without_dividing_by_zero():
    assert recall_at([], {"mem_1"}, 5) == 0.0
    assert precision_at([], {"mem_1"}, 5) == 0.0
    assert reciprocal_rank([], {"mem_1"}) == 0.0
    assert irrelevant_injection_rate([], {"mem_1"}) == 0.0


def test_reciprocal_rank_rewards_the_first_hit_not_the_count():
    assert reciprocal_rank(["mem_1", "mem_42"], {"mem_42"}) == 0.5
    assert reciprocal_rank(["mem_42", "mem_1"], {"mem_42"}) == 1.0
