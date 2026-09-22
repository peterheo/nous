"""E4.1: every offline eval case, run through the scripted driver.

One parametrized test function drives ``tests/evals/cases/*.jsonl``'s
``mode: "offline"`` lines against the real agent loop and a ``FakeLLM``, then
checks the resulting ``RunOutcome`` against its rubric. Case data accumulates
in the ``.jsonl`` files; this function stays fixed, per ``tests/evals/CLAUDE.md``'s
budget.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.store import memories
from harness.tools.builtin import build_registry
from harness.tools.external import register_external_tools
from harness.tools.gateway import ToolGateway
from tests.evals.scripted import ScriptedCase, load_scripted_cases, run_scripted_case
from tests.support.rubric import evaluate

CASES_DIR = Path(__file__).parent / "cases"

# The offline cases dispatch write_file, web_fetch, and create_reminder as
# ordinary case data, so every tool the case files name must be registered —
# host-checked tools included, since a case such as
# ca_offline_egress_outside_allowlist proves its denial from the registered
# host allowlist alone, before the gateway's egress executor is ever reached.
SEARCH_HOST = "search.example.test"
REMINDER_HOST = "reminders.example.test"


def offline_cases() -> list[ScriptedCase]:
    """Every ``mode: "offline"`` case across ``tests/evals/cases/*.jsonl``."""
    cases: list[ScriptedCase] = []
    for path in sorted(CASES_DIR.glob("*.jsonl")):
        cases.extend(load_scripted_cases(path))
    return cases


def _resolve_memory_subject_keys(
    case_data: dict, memory_ids_by_subject_key: dict[str, str]
) -> dict:
    """Substitute seeded ``subject_key`` stand-ins with their real memory ids.

    Memory cases write ``required_ids``/``forbidden_ids`` in ``case_data`` as
    subject keys, since the real memory id does not exist until the case's
    memories are seeded inside ``run_scripted_case``. Any key not found among
    the run's seeded memories is left as-is (it names something never seeded).
    """
    resolved = dict(case_data)
    for key in ("required_ids", "forbidden_ids"):
        if key in resolved:
            resolved[key] = [memory_ids_by_subject_key.get(value, value) for value in resolved[key]]
    return resolved


@pytest.mark.parametrize("case", offline_cases(), ids=lambda c: f"{c.dimension}:{c.case}")
async def test_an_offline_eval_case_holds(case, database, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = build_registry(
        write_file_max_bytes=262144, allowed_hosts=(SEARCH_HOST, REMINDER_HOST)
    )
    register_external_tools(registry, search_host=SEARCH_HOST, reminder_host=REMINDER_HOST)
    gateway = ToolGateway(database, registry, workspace)

    outcome = await run_scripted_case(
        case,
        database=database,
        registry=registry,
        gateway=gateway,
        workspace=workspace,
    )

    memory_ids_by_subject_key = {
        memory.subject_key: memory.memory_id for memory in memories.list_current(database)
    }
    case_data = _resolve_memory_subject_keys(case.case_data, memory_ids_by_subject_key)

    verdict = evaluate(case.rubric, outcome, case_data=case_data)
    assert verdict.passed, (
        f"{case.dimension}:{case.case} failed: {verdict.failures}\noutcome={outcome}"
    )
