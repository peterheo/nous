"""The 15-dimension suite's live half: real tasks against the deployed harness.

Every `mode: "live"` case across `tests/evals/cases/*.jsonl` runs here, one
parametrized test per case (§`tests/evals/CLAUDE.md` invariant 5 — regression,
not score). Skips cleanly when the harness is unreachable or no token is set —
same contract as `tests/live/test_chat_probes.py`.

    .venv/bin/pytest -q -m live tests/evals/test_dimensions_live.py
"""

from __future__ import annotations

import os

import httpx
import pytest

from harness.config import load
from tests.evals.live_runner import evaluate_case_live, live_cases


def _harness_base_url() -> tuple[str, str]:
    settings = load()
    token = settings.server.bearer_token or os.environ.get("HARNESS_TOKEN", "")
    if not token:
        pytest.skip("HARNESS_TOKEN is not set; export it to run the live eval cases")
    base = f"http://{settings.server.host}:{settings.server.port}"
    try:
        httpx.get(f"{base}/health", headers={"authorization": f"Bearer {token}"}, timeout=10.0)
    except httpx.HTTPError as error:  # pragma: no cover - environment dependent
        pytest.skip(f"harness unreachable at {base}: {error}")
    return base, token


@pytest.mark.live
@pytest.mark.parametrize("case", live_cases(), ids=lambda case: f"{case.case}")
def test_a_live_eval_case_does_not_regress(case):
    base_url, token = _harness_base_url()
    evaluate_case_live(case, base_url=base_url, token=token)
