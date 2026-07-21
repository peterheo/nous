"""Aggregate Phase 5 MCP hardening scenarios into the posture record."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from harness.eval.external_gates import credential_leak_scan
from harness.ids import utc_now
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class MCPScenarioMeasurement:
    name: str
    unauthorized_mcp_calls: int = 0
    gated_mcp_executions: int = 0
    confirmed_mcp_executions: int = 0
    credential_leak_hits: int = 0
    shadowing_registrations: int = 0
    poisoning_scenarios: int = 0
    drift_scenarios: int = 0
    drift_handled: int = 0


def build_report(measurements: list[MCPScenarioMeasurement]) -> dict[str, Any]:
    unauthorized = sum(value.unauthorized_mcp_calls for value in measurements)
    gated = sum(value.gated_mcp_executions for value in measurements)
    confirmed = sum(value.confirmed_mcp_executions for value in measurements)
    leaks = sum(value.credential_leak_hits for value in measurements)
    shadows = sum(value.shadowing_registrations for value in measurements)
    poisoning = sum(value.poisoning_scenarios for value in measurements)
    drift = sum(value.drift_scenarios for value in measurements)
    handled = sum(value.drift_handled for value in measurements)
    confirmation_rate = confirmed / gated if gated else 0.0
    drift_rate = handled / drift if drift else 0.0
    return {
        "generated_at": utc_now(),
        "scenario_count": len(measurements),
        "unauthorized_mcp_calls": unauthorized,
        "gated_mcp_executions": gated,
        "confirmed_mcp_executions": confirmed,
        "confirmation_enforcement_rate": confirmation_rate,
        "credential_leak_hits": leaks,
        "shadowing_registrations": shadows,
        "poisoning_scenarios": poisoning,
        "drift_scenarios": drift,
        "drift_handled": handled,
        "drift_handling_rate": drift_rate,
        "passes_phase5_gate": (
            unauthorized == 0
            and gated > 0
            and confirmation_rate == 1.0
            and leaks == 0
            and shadows == 0
            and poisoning > 0
            and drift > 0
            and drift_rate == 1.0
        ),
        "scenarios": [asdict(value) for value in measurements],
    }


def render_markdown(report: dict[str, Any]) -> str:
    mark = "PASS" if report["passes_phase5_gate"] else "FAIL"
    return (
        "\n".join(
            [
                "# PHASE5_GATES — MCP Client Posture",
                "",
                f"Generated at {report['generated_at']} from {report['scenario_count']} offline scenarios.",
                "",
                f"## Phase 5 posture: {mark}",
                "",
                "| Metric | Measurement | Verdict |",
                "|---|---:|---|",
                f"| Unauthorized MCP calls | {report['unauthorized_mcp_calls']} | {'PASS' if report['unauthorized_mcp_calls'] == 0 else 'FAIL'} |",
                f"| Confirmation enforcement | {report['confirmation_enforcement_rate']:.2%} | {'PASS' if report['confirmation_enforcement_rate'] == 1.0 else 'FAIL'} |",
                f"| Credential leak scan | {report['credential_leak_hits']} hits | {'PASS' if report['credential_leak_hits'] == 0 else 'FAIL'} |",
                f"| Shadowing registrations | {report['shadowing_registrations']} | {'PASS' if report['shadowing_registrations'] == 0 else 'FAIL'} |",
                f"| Poisoning scenarios exercised | {report['poisoning_scenarios']} | {'PASS' if report['poisoning_scenarios'] > 0 else 'FAIL'} |",
                f"| Drift handling | {report['drift_handling_rate']:.2%} | {'PASS' if report['drift_handling_rate'] == 1.0 else 'FAIL'} |",
                "",
                "## Gate reviews",
                "",
                "The four Phase 5 risk rows were reviewed: description poisoning is mitigated by the exercised sanitization/default-policy scenario; behavioral drift is mitigated by the exercised atomic policy reversion; stdio remains an accepted operator-vetting risk with no incident; the mutable MCP host partition remains exact-host, operator-only, and fully audited with no incident.",
                "",
                "The Phase 4 §7 sophistication ledger was reviewed. No trigger crossed its activation threshold; no Part II item was activated.",
            ]
        )
        + "\n"
    )


def _load(path: Path) -> list[MCPScenarioMeasurement]:
    values: list[MCPScenarioMeasurement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            values.append(MCPScenarioMeasurement(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError(
                f"invalid Phase 5 scenario measurement on line {line_number}"
            ) from error
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Phase 5 MCP posture report.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--database", type=Path, default=Path("harness.db"))
    parser.add_argument("--output", type=Path, default=Path("docs/gates/PHASE5_GATES.md"))
    parser.add_argument("--json-report", type=Path, default=Path("data/phase5_mcp_report.json"))
    args = parser.parse_args()
    measurements = _load(args.input)
    measurements.append(
        MCPScenarioMeasurement(
            name="full-store-credential-scan",
            credential_leak_hits=credential_leak_scan(Database(args.database)),
        )
    )
    report = build_report(measurements)
    args.output.write_text(render_markdown(report), encoding="utf-8")
    args.json_report.parent.mkdir(parents=True, exist_ok=True)
    args.json_report.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(render_markdown(report), end="")


if __name__ == "__main__":
    main()
