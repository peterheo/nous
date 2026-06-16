"""Metrics collection and reporting."""

from collections import defaultdict
from dataclasses import dataclass, field
import statistics
from typing import Any

from .tracer import Span


@dataclass
class TierLatency:
    latencies: list[float] = field(default_factory=list)

    @property
    def p50(self) -> float:
        if not self.latencies:
            return 0.0
        return statistics.median(self.latencies)

    @property
    def p95(self) -> float:
        if not self.latencies:
            return 0.0
        sorted_l = sorted(self.latencies)
        idx = int(len(sorted_l) * 0.95)
        return sorted_l[min(idx, len(sorted_l) - 1)]

    @property
    def count(self) -> int:
        return len(self.latencies)


class MetricsCollector:
    """In-memory metrics collector for pipeline performance tracking."""

    def __init__(self):
        self.tier_latencies: dict[str, TierLatency] = defaultdict(TierLatency)
        self.stage_latencies: dict[str, list[float]] = defaultdict(list)
        self.retrieval_scores: list[float] = []
        self.reflection_passes: int = 0
        self.reflection_total: int = 0
        self.revision_cycles: list[int] = []
        self.token_utilization: dict[str, list[float]] = defaultdict(list)

    def record_latency(self, tier: str, latency_ms: float):
        self.tier_latencies[tier].latencies.append(latency_ms)

    def record_stage_latency(self, stage: str, latency_ms: float):
        self.stage_latencies[stage].append(latency_ms)

    def record_retrieval_score(self, score: float):
        self.retrieval_scores.append(score)

    def record_reflection(self, passed: bool, cycles: int = 0):
        self.reflection_total += 1
        if passed:
            self.reflection_passes += 1
        self.revision_cycles.append(cycles)

    def record_token_utilization(self, tier: str, used: int, cap: int):
        self.token_utilization[tier].append(used / cap if cap > 0 else 0)

    def process_spans(self, spans: list[Span]):
        for span in spans:
            self.record_stage_latency(span.stage, span.latency_ms)
            if span.tier and span.stage == "pipeline":
                self.record_latency(span.tier, span.latency_ms)

    @property
    def retrieval_precision_at5(self) -> float:
        if not self.retrieval_scores:
            return 0.0
        return statistics.mean(self.retrieval_scores)

    @property
    def reflection_pass_rate(self) -> float:
        if self.reflection_total == 0:
            return 0.0
        return self.reflection_passes / self.reflection_total

    @property
    def avg_revision_cycles(self) -> float:
        if not self.revision_cycles:
            return 0.0
        return statistics.mean(self.revision_cycles)

    def report(self) -> dict[str, Any]:
        tier_report = {}
        for tier, data in self.tier_latencies.items():
            tier_report[tier] = {
                "count": data.count,
                "p50_ms": round(data.p50, 1),
                "p95_ms": round(data.p95, 1),
            }

        stage_report = {}
        for stage, latencies in self.stage_latencies.items():
            stage_report[stage] = {
                "count": len(latencies),
                "avg_ms": round(statistics.mean(latencies), 1),
                "max_ms": round(max(latencies), 1),
            }

        return {
            "tier_latency": tier_report,
            "stage_latency": stage_report,
            "retrieval_precision_at5": round(self.retrieval_precision_at5, 3),
            "reflection_pass_rate": round(self.reflection_pass_rate, 3),
            "avg_revision_cycles": round(self.avg_revision_cycles, 2),
        }


metrics = MetricsCollector()
