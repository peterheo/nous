"""Behavioral golden set: real tasks against the deployed harness and the
real model (invariant 5 of `tests/evals/CLAUDE.md` — regression, not score).

Seeded 2026-08-20 from a shipped defect: `task_758f38d5` finished with
"Here's the weather for Falls Church, Virginia today... per WeatherBug:" —
non-empty, schema-valid, and missing every fact the tool observations had
already fetched. The fake LLM cannot exercise this: it says what a test
told it to say. Only a live run against the real engine can catch the next
model, prompt, or engine swap reintroducing the same hedge.

    .venv/bin/pytest -q -m live tests/evals/agent

Skips cleanly when the harness is unreachable or no token is set — same
contract as `tests/live/test_chat_probes.py`.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

from harness.config import load
from tests.evals.agent.runner import evaluate_case_live, load_cases

CASES = Path(__file__).with_name("golden_cases.jsonl")


def _harness_base_url() -> tuple[str, str]:
    settings = load()
    token = settings.server.bearer_token or os.environ.get("HARNESS_TOKEN", "")
    if not token:
        pytest.skip("HARNESS_TOKEN is not set; export it to run the agent golden set")
    base = f"http://{settings.server.host}:{settings.server.port}"
    try:
        httpx.get(f"{base}/health", headers={"authorization": f"Bearer {token}"}, timeout=10.0)
    except httpx.HTTPError as error:  # pragma: no cover - environment dependent
        pytest.skip(f"harness unreachable at {base}: {error}")
    return base, token


def test_the_golden_case_file_loads_and_every_case_is_complete():
    cases = load_cases(CASES)

    assert cases, "the agent golden set has shrunk to nothing"
    assert all(case.case and case.goal for case in cases)
    assert len({case.goal for case in cases}) == len(cases), "duplicate goal"


@pytest.mark.live
@pytest.mark.parametrize("case", load_cases(CASES), ids=lambda case: case.case)
def test_a_golden_agent_case_does_not_regress(case):
    base_url, token = _harness_base_url()
    evaluate_case_live(case, base_url=base_url, token=token)
