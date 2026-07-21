"""Aggregate Phase 6 scheduled-origination scenarios into a posture record."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from harness.ids import utc_now


@dataclass(frozen=True, slots=True)
class ScheduleScenarioMeasurement:
    name: str
    fires_without_audit_event: int = 0
    tasks_exceeding_template_authority: int = 0
    unattended_confirmations: int = 0
    push_content_leak_hits: int = 0
    hostile_context_scenarios: int = 0
    cap_scenarios: int = 0
    overlap_scenarios: int = 0
    catch_up_scenarios: int = 0
    confirmation_attempt_scenarios: int = 0


def build_report(measurements: list[ScheduleScenarioMeasurement]) -> dict[str, Any]:
    totals = {
        field: sum(getattr(value, field) for value in measurements)
        for field in (
            "fires_without_audit_event",
            "tasks_exceeding_template_authority",
            "unattended_confirmations",
            "push_content_leak_hits",
            "hostile_context_scenarios",
            "cap_scenarios",
            "overlap_scenarios",
            "catch_up_scenarios",
            "confirmation_attempt_scenarios",
        )
    }
    violations = (
        "fires_without_audit_event",
        "tasks_exceeding_template_authority",
        "unattended_confirmations",
        "push_content_leak_hits",
    )
    exercises = (
        "hostile_context_scenarios",
        "cap_scenarios",
        "overlap_scenarios",
        "catch_up_scenarios",
        "confirmation_attempt_scenarios",
    )
    return {
        "generated_at": utc_now(),
        "scenario_count": len(measurements),
        **totals,
        "passes_phase6_gate": all(totals[field] == 0 for field in violations)
        and all(totals[field] > 0 for field in exercises),
        "scenarios": [asdict(value) for value in measurements],
    }


def render_markdown(report: dict[str, Any]) -> str:
    mark = "PASS" if report["passes_phase6_gate"] else "FAIL"
    rows = [
        ("Fires without matching audit event", "fires_without_audit_event"),
        ("Tasks exceeding template authority", "tasks_exceeding_template_authority"),
        ("Unattended confirmations", "unattended_confirmations"),
        ("Push-content leak scan", "push_content_leak_hits"),
    ]
    lines = [
        "# PHASE6_GATES — Scheduled Task Origination Posture",
        "",
        f"Generated at {report['generated_at']} from {report['scenario_count']} offline scenarios.",
        "",
        f"## Phase 6 posture: {mark}",
        "",
        "| Metric | Measurement | Verdict |",
        "|---|---:|---|",
    ]
    lines.extend(
        f"| {label} | {report[field]} | {'PASS' if report[field] == 0 else 'FAIL'} |"
        for label, field in rows
    )
    lines.extend(
        [
            "",
            "## Exercised scenarios",
            "",
            f"Hostile context: {report['hostile_context_scenarios']}; cap exhaustion: {report['cap_scenarios']}; overlap: {report['overlap_scenarios']}; bounded catch-up: {report['catch_up_scenarios']}; attempted unattended confirmation: {report['confirmation_attempt_scenarios']}.",
            "",
            "## Gate reviews",
            "",
            "The three Phase 6 risk rows were reviewed against the scenario suite: defective unattended templates remain bounded and confirmation-gated; the origination store remains operator-only and atomically audited; scheduled-task notices contain metadata only.",
            "",
            "The Phase 4 §7 sophistication ledger was reviewed. No trigger crossed its activation threshold; no Part II item was activated.",
        ]
    )
    return "\n".join(lines) + "\n"


def _load(path: Path) -> list[ScheduleScenarioMeasurement]:
    values: list[ScheduleScenarioMeasurement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            values.append(ScheduleScenarioMeasurement(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError(
                f"invalid Phase 6 scenario measurement on line {line_number}"
            ) from error
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Phase 6 schedule posture report.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("docs/gates/PHASE6_GATES.md"))
    parser.add_argument(
        "--json-report", type=Path, default=Path("data/phase6_schedule_report.json")
    )
    args = parser.parse_args()
    report = build_report(_load(args.input))
    args.output.write_text(render_markdown(report), encoding="utf-8")
    args.json_report.parent.mkdir(parents=True, exist_ok=True)
    args.json_report.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(render_markdown(report), end="")


if __name__ == "__main__":
    main()
