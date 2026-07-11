"""Evaluation suite runner for Phase 1 baseline metrics."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.observability.metrics import metrics
from src.pipeline import Pipeline


@dataclass
class TestCase:
    id: str
    input: str
    expected_tier: str
    description: str = ""
    expected_memories: int = 0
    expected_plan_steps: int = 0
    pass_criteria: str = ""


@dataclass
class TestResult:
    case_id: str
    passed: bool
    tier: str
    expected_tier: str
    latency_ms: float
    tokens_used: int
    memories_injected: int
    reflection_cycles: int = 0
    plan_steps: int = 0
    thermal_downgraded: bool = False
    transparency_note: str = ""
    error: str = ""
    response_preview: str = ""


class EvalRunner:
    """Run evaluation test suite and produce baseline metrics."""

    def __init__(self, test_file: str = "tests/fixtures/test_cases.json"):
        self._pipeline = Pipeline()
        self._test_file = Path(test_file)
        self._results: list[TestResult] = []

    def load_tests(self) -> list[tuple[str, TestCase]]:
        with open(self._test_file) as f:
            data = json.load(f)

        tests: list[tuple[str, TestCase]] = []
        for category, cases in data.items():
            for case in cases:
                tests.append((category, TestCase(**case)))
        return tests

    async def run_test(self, category: str, case: TestCase) -> TestResult:
        try:
            start = time.monotonic()
            result = await self._pipeline.process(case.input)
            latency_ms = (time.monotonic() - start) * 1000

            tier_match = result.tier == case.expected_tier
            response_preview = result.response[:200]

            return TestResult(
                case_id=case.id,
                passed=tier_match,
                tier=result.tier,
                expected_tier=case.expected_tier,
                latency_ms=round(latency_ms, 1),
                tokens_used=result.tokens_used,
                memories_injected=result.memories_injected,
                reflection_cycles=result.reflection_cycles,
                plan_steps=result.plan_steps,
                thermal_downgraded=result.thermal_downgraded,
                transparency_note=result.transparency_note,
                response_preview=response_preview,
            )
        except Exception as e:
            return TestResult(
                case_id=case.id,
                passed=False,
                tier="error",
                expected_tier=case.expected_tier,
                latency_ms=0,
                tokens_used=0,
                memories_injected=0,
                error=str(e),
            )

    async def run_all(self) -> dict[str, Any]:
        tests = self.load_tests()
        print(f"Running {len(tests)} test cases...")

        for category, case in tests:
            print(f"  [{category}] {case.id}: {case.description or case.input[:50]}...")
            result = await self.run_test(category, case)
            self._results.append(result)
            status = "PASS" if result.passed else "FAIL"
            print(
                f"    {status} | tier={result.tier} (expected {result.expected_tier}) | {result.latency_ms:.0f}ms"
            )

        return self._generate_report()

    def _generate_report(self) -> dict[str, Any]:
        passed = sum(1 for r in self._results if r.passed)
        total = len(self._results)

        latencies_by_tier: dict[str, list[float]] = {}
        for r in self._results:
            latencies_by_tier.setdefault(r.tier, []).append(r.latency_ms)

        tier_latency = {}
        for tier, lats in latencies_by_tier.items():
            sorted_l = sorted(lats)
            tier_latency[tier] = {
                "count": len(lats),
                "avg_ms": round(sum(lats) / len(lats), 1),
                "p50_ms": round(sorted_l[len(sorted_l) // 2], 1),
                "p95_ms": round(
                    sorted_l[int(len(sorted_l) * 0.95)] if len(sorted_l) > 1 else sorted_l[0], 1
                ),
                "max_ms": round(max(lats), 1),
            }

        errors = [r for r in self._results if r.error]

        reflection_total = sum(1 for r in self._results if r.reflection_cycles > 0)
        reflection_with_note = sum(1 for r in self._results if r.transparency_note)
        plan_generated = sum(1 for r in self._results if r.plan_steps > 0)
        thermal_downgrades = sum(1 for r in self._results if r.thermal_downgraded)

        return {
            "summary": {
                "total": total,
                "passed": passed,
                "failed": total - passed,
                "pass_rate": round(passed / total, 3) if total > 0 else 0,
            },
            "tier_latency": tier_latency,
            "phase2_metrics": {
                "reflection_invoked": reflection_total,
                "transparency_notes_issued": reflection_with_note,
                "plans_generated": plan_generated,
                "thermal_downgrades": thermal_downgrades,
                "avg_reflection_cycles": round(
                    sum(r.reflection_cycles for r in self._results) / max(reflection_total, 1), 2
                ),
                "avg_plan_steps": round(
                    sum(r.plan_steps for r in self._results) / max(plan_generated, 1), 2
                ),
            },
            "errors": [{"id": r.case_id, "error": r.error} for r in errors],
            "metrics": metrics.report(),
        }


def run_eval():
    runner = EvalRunner()
    report = asyncio.run(runner.run_all())

    print("\n" + "=" * 60)
    print("EVALUATION REPORT")
    print("=" * 60)
    print(json.dumps(report, indent=2, default=str))

    report_path = Path("eval/results.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"\nReport saved to {report_path}")
