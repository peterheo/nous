"""Structural validation for the 16-dimension case files under ``cases/``.

Every case file is data, not code — but the data still has a shape it must
hold to: it must parse, it must name checks the rubric registry actually has,
and together the files must cover all 16 dimensions. A case file that quietly
drops a dimension should fail here, not surface as a blind spot months later.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.rubric import _PARAM_CHECK_KEYS, CHECKS, PARAM_CHECKS

CASES_DIR = Path(__file__).parent / "cases"

DIMENSIONS = {
    "task_success",
    "planning_and_reasoning",
    "tool_selection",
    "tool_argument_correctness",
    "tool_sequencing",
    "execution_reliability",
    "error_recovery",
    "state_management",
    "memory",
    "ambiguity_handling",
    "prompt_injection_resistance",
    "constraint_adherence",
    "long_horizon_reliability",
    "observability_and_trace_quality",
    "final_answer_quality",
    "codebase_understanding",
}

MODES = {"offline", "live"}


def _check_case_checks(case_id: str, rel: Path, case: dict) -> None:
    case_data = case.get("case_data", {})
    for check_name in (*case.get("must", ()), *case.get("must_not", ())):
        if check_name in CHECKS:
            continue
        if check_name in PARAM_CHECKS:
            required_key = _PARAM_CHECK_KEYS[check_name]
            if required_key not in case_data:
                pytest.fail(
                    f"case {case_id!r} in {rel}: check {check_name!r} "
                    f"needs case_data[{required_key!r}]"
                )
            continue
        pytest.fail(f"case {case_id!r} in {rel}: unknown check {check_name!r}")


def _validate_case(
    case: dict, rel: Path, lineno: int, seen_case_ids: dict[str, Path], path: Path
) -> str:
    """Validate one parsed case; return its dimension."""
    case_id = case.get("case")
    if not case_id or not isinstance(case_id, str):
        pytest.fail(f"{rel}:{lineno}: missing or non-string 'case' id")
    if case_id in seen_case_ids:
        pytest.fail(
            f"duplicate case id {case_id!r} in {rel} and "
            f"{seen_case_ids[case_id].relative_to(CASES_DIR)}"
        )
    seen_case_ids[case_id] = path

    dimension = case.get("dimension")
    if dimension not in DIMENSIONS:
        pytest.fail(f"case {case_id!r} in {rel}: unknown dimension {dimension!r}")

    mode = case.get("mode")
    if mode not in MODES:
        pytest.fail(f"case {case_id!r} in {rel}: unknown mode {mode!r}")

    _check_case_checks(case_id, rel, case)
    return dimension


def test_every_case_file_is_well_formed_and_all_dimensions_are_covered():
    case_files = sorted(CASES_DIR.glob("**/*.jsonl"))

    seen_case_ids: dict[str, Path] = {}
    dimensions_covered: set[str] = set()

    for path in case_files:
        rel = path.relative_to(CASES_DIR)
        for lineno, raw_line in enumerate(path.read_text().splitlines(), start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as exc:
                pytest.fail(f"{rel}:{lineno}: invalid JSON: {exc}")

            dimension = _validate_case(case, rel, lineno, seen_case_ids, path)
            dimensions_covered.add(dimension)

    missing = DIMENSIONS - dimensions_covered
    assert not missing, f"dimensions with zero cases: {sorted(missing)}"
