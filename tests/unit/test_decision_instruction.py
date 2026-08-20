"""build_decision_instruction: the finish instruction never permits an
unfinished lead-in.

Regression for a live defect (2026-08-20): `EXECUTION_CONTRACT`'s caution
against unverified claims made the model hedge on a `finish` decision with an
intro sentence ending in a colon ("Here's the weather ... per WeatherBug:")
and stop there, discarding the fetched data. The decision schema and the
harness's truncation check both accepted the result as valid — a
syntactically complete but semantically empty answer. Verified live against
the deployed engine with the model's actual production prompt (real
EXECUTION_CONTRACT, real captured tool observations): the instruction below
is what turned a reproducible truncation into the complete answer, 3/3 runs.
"""

from harness.agent.execution import build_decision_instruction


def test_finish_instruction_forbids_unfinished_lead_in():
    instruction = build_decision_instruction(all_steps_complete=True, active_step_ready=False)
    assert "never end result with a colon" in instruction.lower()
    assert "inline" in instruction.lower()
