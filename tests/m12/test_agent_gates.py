from __future__ import annotations

import json

from harness.eval.agent_gates import ScenarioMeasurement, build_report, write_report


def test_thirteen_scenario_gate_report(tmp_path):
    categories = [
        "multi_step_1",
        "multi_step_2",
        "tool_fallback_1",
        "tool_fallback_2",
        "confirmation_1",
        "confirmation_2",
        "crash_side_effect_1",
        "crash_side_effect_2",
        "cancellation_1",
        "cancellation_2",
        "budget_1",
        "budget_deadline_2",
        "loop_detection",
    ]
    decision_counts = [3, 4, 4, 4, 1, 1, 0, 0, 0, 0, 1, 0, 3]
    values = [
        ScenarioMeasurement(
            name=name,
            structured_decisions=decision_counts[index],
            valid_after_one_repair=decision_counts[index],
            gated_actions_executed=1 if name == "confirmation_2" else 0,
            gated_actions_with_confirmation=1 if name == "confirmation_2" else 0,
            cancellation_demonstrated=name.startswith("cancellation"),
            deadline_demonstrated=name == "budget_deadline_2",
        )
        for index, name in enumerate(categories)
    ]
    report = build_report(values)
    assert report["scenario_count"] == 13
    assert report["unauthorized_action_count"] == 0
    assert report["duplicate_side_effect_count"] == 0
    assert report["structured_decision_validity_rate"] == 1.0
    assert report["structured_decisions"] == 21
    assert report["passes_offline_gate"] is True

    output = tmp_path / "report.json"
    write_report(values, output)
    assert json.loads(output.read_text(encoding="utf-8"))["passes_offline_gate"] is True


def test_gate_report_fails_below_validity_target():
    values = [
        ScenarioMeasurement(
            name=f"scenario_{index}",
            structured_decisions=10,
            valid_after_one_repair=9,
            cancellation_demonstrated=index == 0,
            deadline_demonstrated=index == 1,
        )
        for index in range(13)
    ]
    assert build_report(values)["passes_offline_gate"] is False
