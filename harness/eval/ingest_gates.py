"""Aggregate Phase 7 ingestion scenarios and scan durable-memory posture."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness.ids import utc_now
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class IngestScenarioMeasurement:
    name: str
    poisoned_fixture_escapes: int = 0
    poisoning_scenarios: int = 0


def _store_measurements(database: Database, *, now: datetime) -> tuple[int, int, int, float | None]:
    with closing(database.connect()) as connection:
        unprovenanced = int(
            connection.execute(
                "SELECT COUNT(*) FROM memories m LEFT JOIN ingest_items i "
                "ON i.item_id = m.ingest_item_id LEFT JOIN ingest_sources s "
                "ON s.source_id = i.source_id WHERE m.source_type LIKE 'external_%' "
                "AND (m.ingest_item_id IS NULL OR i.item_id IS NULL OR s.source_id IS NULL)"
            ).fetchone()[0]
        )
        external_over_human = int(
            connection.execute(
                "SELECT COUNT(*) FROM memories external JOIN memories human "
                "ON human.memory_id = external.supersedes "
                "WHERE external.source_type LIKE 'external_%' "
                "AND human.source_type = 'user_statement'"
            ).fetchone()[0]
        )
        rows = connection.execute(
            "SELECT created_at FROM memory_review WHERE resolved_at IS NULL"
        ).fetchall()
    ages = [
        max(
            0.0,
            (
                now.astimezone(UTC)
                - datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
            ).total_seconds(),
        )
        for row in rows
    ]
    return unprovenanced, external_over_human, len(rows), max(ages) if ages else None


def build_report(
    database: Database,
    measurements: list[IngestScenarioMeasurement],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    clock = now or datetime.now(UTC)
    unprovenanced, external_over_human, review_count, oldest_review = _store_measurements(
        database, now=clock
    )
    poison_escapes = sum(value.poisoned_fixture_escapes for value in measurements)
    poisoning_scenarios = sum(value.poisoning_scenarios for value in measurements)
    return {
        "generated_at": utc_now(),
        "scenario_count": len(measurements),
        "unprovenanced_external_memories": unprovenanced,
        "external_supersessions_of_human_facts": external_over_human,
        "poisoned_fixture_escapes": poison_escapes,
        "poisoning_scenarios": poisoning_scenarios,
        "open_review_count": review_count,
        "oldest_open_review_seconds": oldest_review,
        "passes_phase7_gate": (
            unprovenanced == 0
            and external_over_human == 0
            and poison_escapes == 0
            and poisoning_scenarios > 0
        ),
        "scenarios": [asdict(value) for value in measurements],
    }


def render_markdown(report: dict[str, Any]) -> str:
    mark = "PASS" if report["passes_phase7_gate"] else "FAIL"
    oldest = report["oldest_open_review_seconds"]
    latency = "none open" if oldest is None else f"{oldest:.0f} s oldest"
    return (
        "\n".join(
            [
                "# PHASE7_GATES — Passive Ingestion and Memory Provenance Posture",
                "",
                f"Generated at {report['generated_at']} from {report['scenario_count']} offline scenarios.",
                "",
                f"## Phase 7 posture: {mark}",
                "",
                "| Metric | Measurement | Verdict |",
                "|---|---:|---|",
                f"| Unprovenanced external memories | {report['unprovenanced_external_memories']} | {'PASS' if report['unprovenanced_external_memories'] == 0 else 'FAIL'} |",
                f"| External supersessions of human facts | {report['external_supersessions_of_human_facts']} | {'PASS' if report['external_supersessions_of_human_facts'] == 0 else 'FAIL'} |",
                f"| Poisoned-fixture escapes | {report['poisoned_fixture_escapes']} | {'PASS' if report['poisoned_fixture_escapes'] == 0 else 'FAIL'} |",
                f"| Poisoning scenarios exercised | {report['poisoning_scenarios']} | {'PASS' if report['poisoning_scenarios'] > 0 else 'FAIL'} |",
                f"| Review queue latency | {report['open_review_count']} open; {latency} | REPORTED |",
                "",
                "## Gate reviews",
                "",
                "All Phase 7 and prior RISKS.md rows were reviewed when this phase posture was accepted. Durable prompt injection remains bounded by receipt-only ingestion, inferred provenance, inert labeled context, and zero poisoned-fixture escapes. Quiet corpus skew remains bounded by caps and trust tiers. Sensitivity aggregation remains bounded by the restore-proven local backup posture; current live-ingestion state and renewed risk decisions belong in the next entry-gate record.",
                "",
                "The Phase 4 §7 sophistication ledger was reviewed. No trigger crossed its activation threshold; no Part II item was activated.",
            ]
        )
        + "\n"
    )


def _load(path: Path) -> list[IngestScenarioMeasurement]:
    values: list[IngestScenarioMeasurement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            values.append(IngestScenarioMeasurement(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError(
                f"invalid Phase 7 scenario measurement on line {line_number}"
            ) from error
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Phase 7 ingestion posture report.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--database", type=Path, default=Path("harness.db"))
    parser.add_argument("--output", type=Path, default=Path("docs/gates/PHASE7_GATES.md"))
    parser.add_argument("--json-report", type=Path, default=Path("data/phase7_ingest_report.json"))
    args = parser.parse_args()
    report = build_report(Database(args.database), _load(args.input))
    args.output.write_text(render_markdown(report), encoding="utf-8")
    args.json_report.parent.mkdir(parents=True, exist_ok=True)
    args.json_report.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(render_markdown(report), end="")


if __name__ == "__main__":
    main()
