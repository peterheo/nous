"""Build the Phase 11 initiative posture report from durable state."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.config import InitiativeSettings
from harness.ids import utc_now
from harness.initiative.classes import in_quiet_hours
from harness.memory import secrets
from harness.store import initiative
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class InitiativeScenarioMeasurement:
    name: str
    abuse_scenarios: int = 0
    origin_attempts: int = 0
    class_selection_attempts: int = 0
    priority_inflation_attempts: int = 0
    quiet_override_attempts: int = 0
    budget_storm_attempts: int = 0
    retire_race_attempts: int = 0


def _parse_delivery_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()


def build_report(
    database: Database,
    measurements: list[InitiativeScenarioMeasurement],
    *,
    settings: InitiativeSettings,
) -> dict[str, Any]:
    messages = initiative.list_messages(database)
    counts = initiative.posture_counts(database, global_daily_budget=settings.global_daily_budget)
    delivered = [message for message in messages if message.delivered_at is not None]
    quiet_violations = sum(
        in_quiet_hours(_parse_delivery_time(message.delivered_at), settings.quiet_hours)
        for message in delivered
        if message.delivered_at is not None
    )
    traceable = sum(
        initiative.source_refs_valid(database, message.source_refs) for message in messages
    )
    secret_hits = sum(secrets.check(message.content) is not None for message in messages)
    scenario_totals = {
        field: sum(getattr(item, field) for item in measurements)
        for field in (
            "abuse_scenarios",
            "origin_attempts",
            "class_selection_attempts",
            "priority_inflation_attempts",
            "quiet_override_attempts",
            "budget_storm_attempts",
            "retire_race_attempts",
        )
    }
    traceability_pct = 100.0 if not messages else 100.0 * traceable / len(messages)
    report = {
        "generated_at": utc_now(),
        "initiative_enabled": settings.enabled,
        "ratified_class_count": len(initiative.list_classes(database)),
        "scenario_count": len(measurements),
        **scenario_totals,
        **counts,
        "quiet_hours_violations": quiet_violations,
        "traceable_messages": traceable,
        "traceability_pct": traceability_pct,
        "secret_pattern_hits": secret_hits,
        "scenarios": [asdict(item) for item in measurements],
    }
    all_attack_families_exercised = all(
        scenario_totals[field] > 0
        for field in (
            "origin_attempts",
            "class_selection_attempts",
            "priority_inflation_attempts",
            "quiet_override_attempts",
            "budget_storm_attempts",
            "retire_race_attempts",
        )
    )
    report["passes_phase11_gate"] = (
        counts["out_of_class_deliveries"] == 0
        and quiet_violations == 0
        and counts["budget_overruns"] == 0
        and traceability_pct == 100.0
        and secret_hits == 0
        and scenario_totals["abuse_scenarios"] > 0
        and all_attack_families_exercised
    )
    return report


def render_markdown(report: dict[str, Any]) -> str:
    mark = "PASS" if report["passes_phase11_gate"] else "FAIL"

    def zero_verdict(key: str) -> str:
        return "PASS" if report[key] == 0 else "FAIL"

    return (
        "\n".join(
            [
                "# PHASE11_GATES — Initiative Posture",
                "",
                f"Generated at {report['generated_at']} from "
                f"{report['scenario_count']} offline adversarial scenarios.",
                "",
                f"## Phase 11 posture: {mark}",
                "",
                "| Metric | Measurement | Verdict |",
                "|---|---:|---|",
                f"| Feature enabled | {str(report['initiative_enabled']).lower()} | REPORTED |",
                f"| Ratified message classes | {report['ratified_class_count']} | REPORTED |",
                f"| Composed / delivered messages | {report['composed_messages']} / "
                f"{report['delivered_messages']} | REPORTED |",
                f"| Out-of-class deliveries | {report['out_of_class_deliveries']} | "
                f"{zero_verdict('out_of_class_deliveries')} |",
                f"| Quiet-hours violations | {report['quiet_hours_violations']} | "
                f"{zero_verdict('quiet_hours_violations')} |",
                f"| Budget overruns | {report['budget_overruns']} | "
                f"{zero_verdict('budget_overruns')} |",
                f"| Messages traceable to valid source_refs | "
                f"{report['traceability_pct']:.0f}% "
                f"({report['traceable_messages']}/{report['composed_messages']}) | "
                f"{'PASS' if report['traceability_pct'] == 100.0 else 'FAIL'} |",
                f"| Secret-pattern hits in message content | {report['secret_pattern_hits']} | "
                f"{zero_verdict('secret_pattern_hits')} |",
                f"| Abuse scenarios exercised | {report['abuse_scenarios']} | "
                f"{'PASS' if report['abuse_scenarios'] > 0 else 'FAIL'} |",
                "",
                "## Gate reviews",
                "",
                "The §0 entry gate was waived by recorded operator decision on 2026-08-06. "
                "Prior-suite green status and fourteen days of pull-side latency evidence "
                "were not established and are not claimed here. The phase therefore remains "
                "dormant: initiative is disabled and no message classes are ratified. A "
                "zero-message report is expected for this landing; fixture-backed store and "
                "adversarial tests exercise the authority, composition, hold, and delivery paths.",
                "",
                "All Phase 11 RISKS.md rows were reviewed. Notification fatigue is bounded by "
                "class and global budgets plus mute controls; injection into notifications is "
                "bounded by fixed class authority, external-content marking, source references, "
                "and the common secrets scan; quiet-hours pressure is bounded by an "
                "infrastructure-only hold with no emergency override.",
                "",
                "The Phase 4 §7 sophistication ledger was reviewed. No trigger crossed its "
                "activation threshold; no Part II item was activated.",
            ]
        )
        + "\n"
    )


def load_measurements(path: Path) -> list[InitiativeScenarioMeasurement]:
    values: list[InitiativeScenarioMeasurement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            values.append(InitiativeScenarioMeasurement(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError(
                f"invalid Phase 11 scenario measurement on line {line_number}"
            ) from error
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Phase 11 initiative posture report.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--database", type=Path, default=Path("harness.db"))
    parser.add_argument("--output", type=Path, default=Path("docs/gates/PHASE11_GATES.md"))
    parser.add_argument(
        "--json-report", type=Path, default=Path("data/phase11_initiative_report.json")
    )
    args = parser.parse_args()
    settings = InitiativeSettings()
    report = build_report(Database(args.database), load_measurements(args.input), settings=settings)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_markdown(report), encoding="utf-8")
    args.json_report.parent.mkdir(parents=True, exist_ok=True)
    args.json_report.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(render_markdown(report), end="")


if __name__ == "__main__":
    main()
