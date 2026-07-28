"""Gate-5 latency replay against a running harness API.

Usage: python -m harness.eval.latency [--base-url http://127.0.0.1:8321]
                                      [--n 50] [--mode both|simple|memory]
                                      [--facts tests/evals/retrieval/facts.jsonl]
                                      [--report data/latency-report.json]

Memory-mode messages are the probe fields of the given facts file, so they
exercise retrieval against memories the serving store actually holds. Run
while the assistant is otherwise idle; an in-flight P2 job can add
contention to early samples.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

import httpx

from harness.eval.golden import load_facts
from harness.ids import utc_now

SIMPLE_MESSAGES = [
    "hello there",
    "thanks",
    "hi",
    "okay please continue",
    "how are you",
    "hey there",
    "okay thanks",
    "hello hello",
    "please continue",
    "okay",
]

TARGETS_S = {"simple": (6.0, 12.0), "memory": (15.0, 30.0)}


def summarize(times: list[float]) -> dict[str, float | int]:
    """p50/p95/max over the sample; p95 by nearest-rank on the sorted list."""
    ordered = sorted(times)
    rank = max(0, min(len(ordered) - 1, round(0.95 * len(ordered)) - 1))
    return {
        "n": len(ordered),
        "p50": round(statistics.median(ordered), 2),
        "p95": round(ordered[rank], 2),
        "max": round(ordered[-1], 2),
    }


def _run_mode(client: httpx.Client, messages: list[str], n: int) -> list[float]:
    times: list[float] = []
    for index in range(n):
        start = time.monotonic()
        response = client.post(
            "/chat", json={"session_id": None, "message": messages[index % len(messages)]}
        )
        times.append(time.monotonic() - start)
        response.raise_for_status()
    return times


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure gate-5 chat latency per mode.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8321")
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--mode", choices=["both", "simple", "memory"], default="both")
    parser.add_argument("--facts", default="tests/evals/retrieval/facts.jsonl")
    parser.add_argument("--report", default="data/latency-report.json")
    args = parser.parse_args()

    report: dict[str, object] = {"base_url": args.base_url, "generated_at": utc_now()}
    with httpx.Client(base_url=args.base_url, timeout=120) as client:
        if args.mode in ("both", "simple"):
            report["simple"] = summarize(_run_mode(client, SIMPLE_MESSAGES, args.n))
        if args.mode in ("both", "memory"):
            facts_path = Path(args.facts)
            if not facts_path.exists():
                parser.error(
                    f"{args.facts} not found - memory mode needs probes for stored facts "
                    f"(use --mode simple until the corpus exists)"
                )
            probes = [fact.probe for fact in load_facts(facts_path)]
            if not probes:
                parser.error(f"{args.facts} contains no facts")
            report["memory"] = summarize(_run_mode(client, probes, args.n))

    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
