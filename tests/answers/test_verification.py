"""Acceptance: the verifier checks the claim's value, not just its citation.

This is the whole reason the typed design was chosen over span checking. A span
check proves the model quoted something real; it does not prove the quote
supports the claim. Here a claim that cites a genuine field but states the wrong
value MUST be rejected.
"""

from __future__ import annotations

import pytest

from harness.memory import answers
from harness.store import tasks
from tests.answers.conftest import OTHER_TASK_ID, disk_receipt


@pytest.fixture
def fields(database, seed_action):
    action_id = seed_action(receipt=disk_receipt())
    return action_id, answers.receipt_fields(tasks.get_action(database, action_id))


def _verify(action_id, fields, *, path, value):
    claim = {
        "subject_key": "harness.disk.free_bytes",
        "action_id": action_id,
        "field_path": path,
        "value": value,
    }
    return answers.verify_claim(claim, {action_id: fields})


def test_a_correct_numeric_claim_verifies(fields):
    action_id, table = fields

    verified, reason = _verify(action_id, table, path="free_bytes", value="41231454208")

    assert reason is None
    assert verified is not None
    assert verified.value == 41231454208


def test_a_wrong_value_on_a_real_field_is_rejected(fields):
    """The entailment hole a span check would let through."""
    action_id, table = fields

    verified, reason = _verify(action_id, table, path="free_bytes", value="41231454209")

    assert verified is None
    assert reason == "value_mismatch"


def test_float_claims_must_match_exactly(fields):
    action_id, table = fields

    assert _verify(action_id, table, path="used_percent", value="62.5")[1] is None
    assert _verify(action_id, table, path="used_percent", value="62.6")[1] == "value_mismatch"


def test_large_integers_are_compared_exactly(database, seed_action):
    """Plan 1.2: past 2**53 a float comparison cannot tell two integers apart."""
    action_id = seed_action(
        receipt={"ok": True, "output": {"mcp_result": {"counter_ns": 2**53 + 1}}}
    )
    table = answers.receipt_fields(tasks.get_action(database, action_id))

    off_by_one = _verify(action_id, table, path="counter_ns", value=str(2**53))
    assert off_by_one[1] == "value_mismatch"

    exact = _verify(action_id, table, path="counter_ns", value=str(2**53 + 1))
    assert exact[1] is None
    assert exact[0] is not None
    assert exact[0].value == 2**53 + 1


def test_a_fractional_claim_on_an_integer_field_keeps_the_tolerance(fields):
    """Only genuinely fractional claims take the float path; 5 and 5.0 agree."""
    action_id, table = fields

    assert _verify(action_id, table, path="free_bytes", value="41231454208.0")[1] is None


def test_equivalent_instants_in_different_offsets_verify(fields):
    action_id, table = fields

    verified, reason = _verify(
        action_id, table, path="checked_at", value="2026-07-01T08:00:00-04:00"
    )

    assert reason is None, "12:00Z and 08:00-04:00 are the same instant"
    assert verified is not None


def test_a_different_instant_is_rejected(fields):
    action_id, table = fields

    assert _verify(action_id, table, path="checked_at", value="2026-07-01T13:00:00Z")[1] == (
        "value_mismatch"
    )


def test_boolean_claims_are_type_strict(fields):
    action_id, table = fields

    assert _verify(action_id, table, path="degraded", value="false")[1] is None
    assert _verify(action_id, table, path="degraded", value="true")[1] == "value_mismatch"
    assert _verify(action_id, table, path="degraded", value="0")[1] == "unparsable_value"


def test_numbers_do_not_match_non_numeric_text(fields):
    action_id, table = fields

    assert _verify(action_id, table, path="free_bytes", value="lots")[1] == "unparsable_value"


def test_unknown_field_paths_are_rejected(fields):
    action_id, table = fields

    assert _verify(action_id, table, path="no_such_field", value="1")[1] == "unknown_field"


def test_unknown_actions_are_rejected(fields):
    action_id, table = fields
    claim = {
        "subject_key": "harness.disk.free_bytes",
        "action_id": "action_99999999",
        "field_path": "free_bytes",
        "value": "41231454208",
    }

    verified, reason = answers.verify_claim(claim, {action_id: table})

    assert verified is None
    assert reason == "unknown_action"


def test_actions_from_another_task_are_not_citable(database, seed_action, completed_task_event):
    """Support must come from the task being distilled, not from history at large."""
    foreign = seed_action(receipt=disk_receipt(), task_id=OTHER_TASK_ID)

    citable = answers.citable_fields(database, task_id="task_00000001")

    assert foreign not in citable
