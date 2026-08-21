"""Run one behavioral golden case as a real task against the deployed harness.

Cases live in ``golden_cases.jsonl`` as rubric data (§`tests/support/rubric.py`);
this module is the only code, and it stays small. A case needs the real model
because the failure class it guards — a `finish` result that is non-empty but
semantically a stub — is exactly what the fake LLM cannot reproduce: it
returns whatever a test scripted, never a genuine hedge.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from tests.support.rubric import Rubric, RunOutcome, evaluate, rubric_from

TERMINAL_STATUSES = {"completed", "failed", "cancelled", "expired"}
# `waiting_for_user` is not terminal, but the case has demonstrated its behavior
# by the time a task asks — so the eval stops polling there too.
STOP_STATUSES = TERMINAL_STATUSES | {"waiting_for_user"}


@dataclass(frozen=True, slots=True)
class GoldenCase:
    case: str
    goal: str
    rubric: Rubric


def load_cases(path: Path) -> list[GoldenCase]:
    cases: list[GoldenCase] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: line {line_no}: {error}") from error
        if "goal" not in data:
            raise ValueError(f"{path}: line {line_no}: missing goal")
        cases.append(
            GoldenCase(case=str(data["case"]), goal=str(data["goal"]), rubric=rubric_from(data))
        )
    return cases


def run_case_live(
    case: GoldenCase, *, base_url: str, token: str, timeout_s: float = 90.0
) -> RunOutcome:
    """Originate the case's goal as a real task and poll it to a stopping status."""
    headers = {"authorization": f"Bearer {token}"}
    created = httpx.post(
        f"{base_url}/task", headers=headers, json={"goal": case.goal}, timeout=30.0
    )
    created.raise_for_status()
    task_id = created.json()["task_id"]

    deadline = time.monotonic() + timeout_s
    detail: dict = {}
    while time.monotonic() < deadline:
        response = httpx.get(f"{base_url}/task/{task_id}", headers=headers, timeout=30.0)
        response.raise_for_status()
        detail = response.json()
        if detail["task"]["status"] in STOP_STATUSES:
            break
        time.sleep(2.0)

    task = detail.get("task", {})
    status = task.get("status", "running")
    tools_called = tuple(action["tool_id"] for action in detail.get("actions", []))
    return RunOutcome(
        tools_called=tools_called,
        status=status,
        result=task.get("result") or "",
        decisions=("ask_user",) if status == "waiting_for_user" else (),
    )


def evaluate_case_live(case: GoldenCase, *, base_url: str, token: str) -> None:
    outcome = run_case_live(case, base_url=base_url, token=token)
    verdict = evaluate(case.rubric, outcome)
    assert verdict.passed, f"{case.case}: {verdict.failures} (result={outcome.result!r})"
