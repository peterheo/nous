"""Deterministic completion-criterion validators."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.store import tasks
from harness.store.db import Database
from harness.tools.gateway import PathDeniedError, resolve_workspace_path

_CALL = re.compile(r"^(?P<name>[a-z_]+)\((?P<arguments>.*)\)$")
REGISTERED = frozenset(
    {"file_exists", "file_contains", "observation_equals", "observation_field_true"}
)

# `latest` resolved to nothing: no tool has run for this step in any plan
# version. Distinct from a named action id that does not exist, because this one
# is repairable — the model can call the tool.
NO_STEP_OBSERVATION = "no observation for this step"


@dataclass(frozen=True, slots=True)
class ValidationResult:
    passed: bool
    detail: str


def validator_name(value: str) -> str | None:
    match = _CALL.fullmatch(value.strip())
    return match.group("name") if match else (value if value in REGISTERED else None)


def is_registered(value: str) -> bool:
    return validator_name(value) in REGISTERED


def _arguments(value: str) -> tuple[str, list[str]]:
    match = _CALL.fullmatch(value.strip())
    if match is None:
        return value.strip(), []
    name = match.group("name")
    source = match.group("arguments").strip()
    if not source:
        return name, []
    # Criterion arguments are deliberately simple. JSON string literals may
    # contain commas, so scan while tracking quotes/brackets.
    parts: list[str] = []
    start = 0
    quote = False
    escaped = False
    depth = 0
    for index, character in enumerate(source):
        if escaped:
            escaped = False
        elif character == "\\" and quote:
            escaped = True
        elif character == '"':
            quote = not quote
        elif not quote and character in "[{(":
            depth += 1
        elif not quote and character in "]})":
            depth -= 1
        elif not quote and depth == 0 and character == ",":
            parts.append(source[start:index].strip())
            start = index + 1
    parts.append(source[start:].strip())
    return name, parts


def _literal(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value.strip().strip("'\"")


def _safe_path(workspace: Path, value: str) -> Path:
    relative = resolve_workspace_path(workspace, str(_literal(value)))
    return workspace / relative


def _field(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    normalized = path.removeprefix("$.").strip(".")
    if not normalized:
        return True, current
    for part in normalized.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _observation(
    database: Database,
    task_id: str,
    action_id: str,
    *,
    step_id: str | None = None,
) -> dict[str, Any] | None:
    if action_id == "latest":
        # Follow the step's lineage rather than its identity alone: a plan
        # revision replaces every step id, so a step the revision left untouched
        # would otherwise lose the work already done for it and could never be
        # completed. `equivalent_step_ids` matches on the full step text, so an
        # edited step still starts clean.
        scope = None if step_id is None else set(tasks.equivalent_step_ids(database, step_id))
        actions = [
            action
            for action in tasks.list_actions(database, task_id)
            if action.receipt is not None and (scope is None or action.step_id in scope)
        ]
        return actions[-1].receipt if actions else None
    try:
        action = tasks.get_action(database, action_id)
    except tasks.ActionNotFound:
        return None
    if action.task_id != task_id:
        return None
    return action.receipt


def evaluate(
    database: Database,
    *,
    task_id: str,
    workspace: str | Path,
    validator: str,
    step_id: str | None = None,
) -> ValidationResult:
    workspace_path = Path(workspace).expanduser().resolve()
    name, arguments = _arguments(validator)
    try:
        if name == "file_exists" and len(arguments) == 1:
            path = _safe_path(workspace_path, arguments[0])
            return ValidationResult(
                path.is_file() and not path.is_symlink(), f"checked {path.name}"
            )
        if name == "file_contains" and len(arguments) == 2:
            path = _safe_path(workspace_path, arguments[0])
            literal = str(_literal(arguments[1]))
            passed = (
                path.is_file()
                and not path.is_symlink()
                and literal in path.read_text(encoding="utf-8", errors="replace")
            )
            return ValidationResult(passed, f"checked {path.name}")
        if name in {"observation_equals", "observation_field_true"}:
            expected_count = 3 if name == "observation_equals" else 2
            if len(arguments) != expected_count:
                return ValidationResult(False, "invalid validator arguments")
            target = str(_literal(arguments[0]))
            receipt = _observation(database, task_id, target, step_id=step_id)
            if receipt is None:
                return ValidationResult(
                    False, NO_STEP_OBSERVATION if target == "latest" else "observation not found"
                )
            found, value = _field(receipt, str(_literal(arguments[1])))
            if name == "observation_equals":
                return ValidationResult(
                    found and value == _literal(arguments[2]), "field comparison"
                )
            return ValidationResult(found and value is True, "boolean field check")
    except (OSError, PathDeniedError, ValueError):
        return ValidationResult(False, "validator policy or I/O failure")
    return ValidationResult(False, "unknown or malformed validator")


def has_step_observation(database: Database, *, task_id: str, step_id: str) -> bool:
    """Whether any tool has produced a receipt for this step, lineage included."""
    return _observation(database, task_id, "latest", step_id=step_id) is not None


def evaluate_observational(
    database: Database,
    *,
    task_id: str,
    evidence: str,
    step_id: str | None = None,
) -> ValidationResult:
    """Resolve ``<action-id>.<json.path>`` or ``latest.<json.path>`` evidence."""
    action_id, separator, path = evidence.partition(".")
    if not separator:
        return ValidationResult(False, "invalid evidence path")
    receipt = _observation(database, task_id, action_id, step_id=step_id)
    if receipt is None:
        # Distinguish "this step has produced no observation at all" from "the
        # action id you named does not exist". Only the first is repairable by
        # calling the tool, and `evaluate_criteria` renders it as that
        # instruction.
        return ValidationResult(
            False, NO_STEP_OBSERVATION if action_id == "latest" else "observation not found"
        )
    found, value = _field(receipt, path)
    return ValidationResult(
        found and value is not None and value is not False, "observational evidence"
    )
