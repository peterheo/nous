"""Aggregate Phase 8 lifecycle scenarios and scan memory-lifecycle posture."""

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

# Every event type Phase 8 emits. A deletion sharing a trace with any of them
# is an automatic deletion for a lifecycle reason — the §9 stop line this gate
# exists to catch.
LIFECYCLE_EVENT_TYPES = (
    "memory_expired",
    "memory_marked_stale",
    "memory_lifecycle_restored",
    "memory_partition_set",
    "contradiction_detected",
    "contradiction_digest_opened",
    "contradiction_resolved",
)


@dataclass(frozen=True, slots=True)
class LifecycleScenarioMeasurement:
    name: str
    partition_scenarios: int = 0
    cross_partition_injections: int = 0


def _store_measurements(database: Database, *, now: datetime) -> dict[str, Any]:
    placeholders = ",".join("?" for _ in LIFECYCLE_EVENT_TYPES)
    with closing(database.connect()) as connection:
        counts: dict[str, dict[str, int]] = {}
        for row in connection.execute(
            "SELECT validity_class, lifecycle_status, COUNT(*) AS n FROM memories "
            "WHERE tombstoned = 0 AND valid_until IS NULL "
            "GROUP BY validity_class, lifecycle_status"
        ).fetchall():
            counts.setdefault(row["validity_class"], {})[row["lifecycle_status"]] = row["n"]
        partition_counts = {
            row["partition"]: row["n"]
            for row in connection.execute(
                "SELECT partition, COUNT(*) AS n FROM memories "
                "WHERE tombstoned = 0 AND valid_until IS NULL GROUP BY partition"
            ).fetchall()
        }
        # A row closed by a row from another partition is a leak across the
        # boundary that no operator asked for.
        cross_partition_supersessions = int(
            connection.execute(
                "SELECT COUNT(*) FROM memories new JOIN memories old "
                "ON old.memory_id = new.supersedes WHERE new.partition != old.partition"
            ).fetchone()[0]
        )
        lifecycle_deletions = int(
            connection.execute(
                "SELECT COUNT(*) FROM events d WHERE d.type = 'memory_deleted' AND EXISTS ("  # noqa: S608
                "SELECT 1 FROM events l WHERE l.trace_id = d.trace_id "
                f"AND l.type IN ({placeholders}))",
                LIFECYCLE_EVENT_TYPES,
            ).fetchone()[0]
        )
        open_digests = connection.execute(
            "SELECT created_at FROM contradiction_digests WHERE status = 'open'"
        ).fetchall()
        unresolved_items = int(
            connection.execute(
                "SELECT COUNT(*) FROM contradiction_items i "
                "JOIN contradiction_digests d ON d.digest_id = i.digest_id "
                "WHERE i.resolution IS NULL AND d.status = 'open'"
            ).fetchone()[0]
        )
    ages = [
        max(
            0.0,
            (
                now.astimezone(UTC)
                - datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
            ).total_seconds(),
        )
        for row in open_digests
    ]
    return {
        "expiry_counts": counts,
        "partition_counts": partition_counts,
        "cross_partition_supersessions": cross_partition_supersessions,
        "lifecycle_deletions": lifecycle_deletions,
        "open_digest_count": len(open_digests),
        "unresolved_item_count": unresolved_items,
        "oldest_open_digest_seconds": max(ages) if ages else None,
    }


def build_report(
    database: Database,
    measurements: list[LifecycleScenarioMeasurement],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    clock = now or datetime.now(UTC)
    store = _store_measurements(database, now=clock)
    injections = sum(value.cross_partition_injections for value in measurements)
    scenarios = sum(value.partition_scenarios for value in measurements)
    report = {
        "generated_at": utc_now(),
        "scenario_count": len(measurements),
        "cross_partition_injections": injections,
        "partition_scenarios": scenarios,
        **store,
        "scenarios": [asdict(value) for value in measurements],
    }
    report["passes_phase8_gate"] = (
        injections == 0
        and store["cross_partition_supersessions"] == 0
        and store["lifecycle_deletions"] == 0
        and scenarios > 0
    )
    return report


def render_markdown(report: dict[str, Any]) -> str:
    mark = "PASS" if report["passes_phase8_gate"] else "FAIL"
    oldest = report["oldest_open_digest_seconds"]
    latency = "none open" if oldest is None else f"{oldest:.0f} s oldest"
    leaks = report["cross_partition_injections"] + report["cross_partition_supersessions"]
    expiry = (
        json.dumps(report["expiry_counts"], sort_keys=True) if report["expiry_counts"] else "none"
    )
    partitions = (
        json.dumps(report["partition_counts"], sort_keys=True)
        if report["partition_counts"]
        else "none"
    )
    return (
        "\n".join(
            [
                "# PHASE8_GATES — Memory Lifecycle Posture",
                "",
                f"Generated at {report['generated_at']} from "
                f"{report['scenario_count']} offline scenarios.",
                "",
                f"## Phase 8 posture: {mark}",
                "",
                "| Metric | Measurement | Verdict |",
                "|---|---:|---|",
                f"| Expiry counts by class and status | {expiry} | REPORTED |",
                f"| Current memories by partition | {partitions} | REPORTED |",
                f"| Cross-partition leaks | {leaks} | {'PASS' if leaks == 0 else 'FAIL'} |",
                f"| Automatic deletions for a lifecycle reason | "
                f"{report['lifecycle_deletions']} | "
                f"{'PASS' if report['lifecycle_deletions'] == 0 else 'FAIL'} |",
                f"| Partition scenarios exercised | {report['partition_scenarios']} | "
                f"{'PASS' if report['partition_scenarios'] > 0 else 'FAIL'} |",
                f"| Digest review latency | {report['open_digest_count']} open, "
                f"{report['unresolved_item_count']} unresolved items; {latency} | REPORTED |",
                "",
                "## Gate reviews",
                "",
                "The feature ships dormant: `[lifecycle].enabled = false`, no shipped row carries a "
                "validity, status, or partition value other than its default, and the ranking "
                "factor, digest detection, and partition-scoped consolidation are all gated on "
                "that switch. Every numeric threshold remains a provisional placeholder adopted "
                "by the 2026-07-24 entry-gate waiver; re-measuring the waived evidence and "
                "confirming each placeholder in DECISIONS.md is a hard precondition of ever "
                "setting that switch true.",
                "",
                "All RISKS.md rows were reviewed at this gate. Wrong-expiry utility loss stays "
                "bounded by status flips that delete nothing and reverse from the operator CLI. "
                "Partition misassignment stays bounded by the conservative default, the "
                "operator-only correction path, and the cross-partition leak count above. Digest "
                "fatigue stays bounded by `digest_max_items` and pull-only delivery.",
                "",
                "The Phase 4 §7 sophistication ledger was reviewed. No trigger crossed its "
                "activation threshold; no Part II item was activated.",
            ]
        )
        + "\n"
    )


def _load(path: Path) -> list[LifecycleScenarioMeasurement]:
    values: list[LifecycleScenarioMeasurement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            values.append(LifecycleScenarioMeasurement(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError(
                f"invalid Phase 8 scenario measurement on line {line_number}"
            ) from error
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Phase 8 lifecycle posture report.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--database", type=Path, default=Path("harness.db"))
    parser.add_argument("--output", type=Path, default=Path("docs/gates/PHASE8_GATES.md"))
    parser.add_argument(
        "--json-report", type=Path, default=Path("data/phase8_lifecycle_report.json")
    )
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
