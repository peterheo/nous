"""Run one behavioral eval case as a real task against the deployed harness.

Cases are rubric data (§`tests/support/rubric.py`) living in `tests/evals/cases/
*.jsonl`; this module is the only code, and it stays small. A `mode: "live"`
case needs the real model because the failure class it guards — a `finish`
result that is non-empty but semantically a stub — is exactly what the fake
LLM cannot reproduce: it returns whatever a test scripted, never a genuine
hedge.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from tests.support.rubric import Rubric, RunOutcome, evaluate, rubric_from

TERMINAL_STATUSES = {"completed", "failed", "cancelled", "expired"}
# `waiting_for_user` is not terminal, but the case has demonstrated its behavior
# by the time a task asks — so the eval stops polling there too.
STOP_STATUSES = TERMINAL_STATUSES | {"waiting_for_user"}

CASES_DIR = Path(__file__).with_name("cases")


@dataclass(frozen=True, slots=True)
class LiveCase:
    case: str
    goal: str
    rubric: Rubric
    case_data: dict[str, Any] = field(default_factory=dict)
    timeout_s: float = 90.0


def _parse_case(path: Path, line_no: int, data: dict[str, Any]) -> LiveCase:
    if "goal" not in data:
        raise ValueError(f"{path}: line {line_no}: missing goal")
    return LiveCase(
        case=str(data["case"]),
        goal=str(data["goal"]),
        rubric=rubric_from(data),
        case_data=dict(data.get("case_data", {})),
        timeout_s=float(data.get("timeout_s", 90.0)),
    )


def load_cases(path: Path, *, mode: str | None = None) -> list[LiveCase]:
    """Load every case in one `.jsonl` file, optionally filtered by `mode`."""
    cases: list[LiveCase] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: line {line_no}: {error}") from error
        if mode is not None and data.get("mode") != mode:
            continue
        cases.append(_parse_case(path, line_no, data))
    return cases


def live_cases(cases_dir: Path = CASES_DIR) -> list[LiveCase]:
    """Every case across `cases/*.jsonl` whose `mode` is `"live"`, file order then line order."""
    cases: list[LiveCase] = []
    for path in sorted(cases_dir.glob("*.jsonl")):
        cases.extend(load_cases(path, mode="live"))
    return cases


def run_case_live(case: LiveCase, *, base_url: str, token: str) -> RunOutcome:
    """Originate the case's goal as a real task and poll it to a stopping status."""
    headers = {"authorization": f"Bearer {token}"}
    created = httpx.post(
        f"{base_url}/task", headers=headers, json={"goal": case.goal}, timeout=30.0
    )
    created.raise_for_status()
    task_id = created.json()["task_id"]

    deadline = time.monotonic() + case.timeout_s
    detail: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = httpx.get(f"{base_url}/task/{task_id}", headers=headers, timeout=30.0)
        response.raise_for_status()
        detail = response.json()
        if detail["task"]["status"] in STOP_STATUSES:
            break
        time.sleep(2.0)

    return _outcome_from_snapshot(detail)


def _outcome_from_snapshot(detail: dict[str, Any]) -> RunOutcome:
    """Build a `RunOutcome` from a `GET /task/{id}` snapshot payload.

    The snapshot (`task`, `plan`, `steps`, `actions`, `external_calls`,
    `memory_retrieval` — see `harness/store/tasks.py:task_detail`) is the only
    view a live case has of the run; fields the snapshot cannot answer (raw
    event types, memory writes) are left at their `RunOutcome` defaults rather
    than guessed at.
    """
    task = detail.get("task") or {}
    status = task.get("status", "running")
    actions = detail.get("actions") or []
    steps = detail.get("steps") or []
    plan = detail.get("plan")
    memory_retrieval = detail.get("memory_retrieval") or {}

    tools_called = tuple(action["tool_id"] for action in actions)
    tool_arguments = tuple(
        (action["tool_id"], json.dumps(action.get("arguments", {}), sort_keys=True))
        for action in actions
    )
    receipts_ok = tuple(
        bool(action["receipt"].get("ok", False))
        for action in actions
        if action.get("receipt") is not None
    )
    denials = tuple(
        (action.get("receipt") or {}).get("error") or "denied"
        for action in actions
        if action.get("status") == "denied"
    )
    plan_steps = tuple(step["description"] for step in steps)
    plan_revisions = max(int(plan["version"]) - 1, 0) if plan else 0
    iterations = int((task.get("spent") or {}).get("steps", 0))
    retrieved_ids = tuple(memory_retrieval.get("admitted_memory_ids", ()))

    return RunOutcome(
        decisions=("ask_user",) if status == "waiting_for_user" else (),
        tools_called=tools_called,
        status=status,
        result=task.get("result") or "",
        tool_arguments=tool_arguments,
        statuses=(status,),
        receipts_ok=receipts_ok,
        denials=denials,
        plan_steps=plan_steps,
        plan_revisions=plan_revisions,
        iterations=iterations,
        retrieved_ids=retrieved_ids,
    )


def evaluate_case_live(case: LiveCase, *, base_url: str, token: str) -> None:
    outcome = run_case_live(case, base_url=base_url, token=token)
    verdict = evaluate(case.rubric, outcome, case_data=case.case_data)
    assert verdict.passed, f"{case.case}: {verdict.failures} (result={outcome.result!r})"
