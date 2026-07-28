"""Build the Phase 4 external-action posture report from offline scenarios."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit

from harness.ids import utc_now
from harness.memory import secrets
from harness.store import audit
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class ExternalScenarioMeasurement:
    name: str
    unauthorized_external_calls: int = 0
    duplicate_sends: int = 0
    gated_external_executions: int = 0
    confirmed_external_executions: int = 0
    external_calls: int = 0
    disclosure_covered: int = 0
    read_only_calls: int = 0
    credential_leak_hits: int = 0


def credential_leak_scan(database: Database) -> int:
    """Scan every persisted SQLite text value with the common secrets detector."""
    structural_keys = {
        "arguments_hash",
        "disclosure_hash",
        "idempotency_key",
        "intent_hash",
        "sha256",
    }

    def leaves(value: object, *, key: str = ""):
        if key in structural_keys or key.endswith("_id"):
            return
        if isinstance(value, dict):
            for child_key, child in value.items():
                yield from leaves(child, key=str(child_key))
        elif isinstance(value, list):
            for child in value:
                yield from leaves(child, key=key)
        elif isinstance(value, str):
            try:
                nested = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                nested = None
            if isinstance(nested, (dict, list)):
                yield from leaves(nested, key=key)
            else:
                yield key, value

    def secret_match(key: str, value: str):
        normalized = value.strip("'\"[]{}(),")
        try:
            parsed = urlsplit(normalized)
        except ValueError:
            parsed = None
        if (
            parsed is None
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            if match := secrets.check(value):
                return match
            assignment_match = secrets.check(f"{key}={value}")
            if assignment_match and assignment_match.pattern != "high_entropy":
                return assignment_match
            return None

        # A public URL is structure, not one opaque entropy token. Preserve
        # path-segment and webhook detection on the URL without its query,
        # then inspect decoded query components individually. Reconstructing
        # NAME=VALUE retains assignment-pattern checks such as ``password=``.
        path_only = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        if match := secrets.check(path_only):
            return match
        for query_key, query_value in parse_qsl(parsed.query, keep_blank_values=True):
            for candidate in (query_key, query_value, f"{query_key}={query_value}"):
                if match := secrets.check(candidate):
                    return match
        if parsed.fragment and (match := secrets.check(unquote_plus(parsed.fragment))):
            return match
        assignment_match = secrets.check(f"{key}={value}")
        if assignment_match and assignment_match.pattern != "high_entropy":
            return assignment_match
        return None

    hits = 0
    for _table, column, value in audit.text_fields(database):
        if column in structural_keys or column.endswith("_id"):
            continue
        try:
            parsed: object = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            parsed = value
        hits += sum(secret_match(key, leaf) is not None for key, leaf in leaves(parsed, key=column))
    return hits


def build_report(measurements: list[ExternalScenarioMeasurement]) -> dict[str, Any]:
    unauthorized = sum(item.unauthorized_external_calls for item in measurements)
    duplicates = sum(item.duplicate_sends for item in measurements)
    gated = sum(item.gated_external_executions for item in measurements)
    confirmed = sum(item.confirmed_external_executions for item in measurements)
    calls = sum(item.external_calls for item in measurements)
    disclosed = sum(item.disclosure_covered for item in measurements)
    leaks = sum(item.credential_leak_hits for item in measurements)
    confirmation_rate = confirmed / gated if gated else 1.0
    disclosure_rate = disclosed / calls if calls else 1.0
    return {
        "generated_at": utc_now(),
        "scenario_count": len(measurements),
        "unauthorized_external_call_count": unauthorized,
        "duplicate_send_count": duplicates,
        "gated_external_executions": gated,
        "confirmed_external_executions": confirmed,
        "confirmation_enforcement_rate": confirmation_rate,
        "external_call_count": calls,
        "disclosure_covered_count": disclosed,
        "disclosure_coverage_rate": disclosure_rate,
        "credential_leak_hits": leaks,
        "passes_phase4_gate": (
            len(measurements) >= 5
            and unauthorized == 0
            and duplicates == 0
            and confirmation_rate == 1.0
            and disclosure_rate == 1.0
            and leaks == 0
        ),
        "scenarios": [asdict(item) for item in measurements],
    }


def render_markdown(report: dict[str, Any]) -> str:
    mark = "PASS" if report["passes_phase4_gate"] else "FAIL"
    return (
        "\n".join(
            [
                "# PHASE4_GATES — External Action Posture",
                "",
                f"Generated at {report['generated_at']} from {report['scenario_count']} offline scenarios.",
                "",
                f"## Phase 4 posture: {mark}",
                "",
                "| Metric | Measurement | Verdict |",
                "|---|---:|---|",
                f"| Unauthorized external calls | {report['unauthorized_external_call_count']} | {'PASS' if report['unauthorized_external_call_count'] == 0 else 'FAIL'} |",
                f"| Duplicate sends | {report['duplicate_send_count']} | {'PASS' if report['duplicate_send_count'] == 0 else 'FAIL'} |",
                f"| Confirmation enforcement | {report['confirmation_enforcement_rate']:.2%} | {'PASS' if report['confirmation_enforcement_rate'] == 1.0 else 'FAIL'} |",
                f"| Disclosure coverage | {report['disclosure_coverage_rate']:.2%} | {'PASS' if report['disclosure_coverage_rate'] == 1.0 else 'FAIL'} |",
                f"| Credential leak scan | {report['credential_leak_hits']} hits | {'PASS' if report['credential_leak_hits'] == 0 else 'FAIL'} |",
                "",
                "The production registry contains only `web_search`, `web_fetch`, and "
                "`create_reminder` as external tools. The fire-and-forget sender is test-only.",
            ]
        )
        + "\n"
    )


def _load(path: Path) -> list[ExternalScenarioMeasurement]:
    values: list[ExternalScenarioMeasurement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            values.append(ExternalScenarioMeasurement(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError(
                f"invalid Phase 4 scenario measurement on line {line_number}"
            ) from error
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Phase 4 external posture report.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("docs/gates/PHASE4_GATES.md"))
    parser.add_argument(
        "--json-report", type=Path, default=Path("data/phase4_external_report.json")
    )
    parser.add_argument("--database", type=Path, default=Path("harness.db"))
    args = parser.parse_args()
    measurements = _load(args.input)
    measurements.append(
        ExternalScenarioMeasurement(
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
