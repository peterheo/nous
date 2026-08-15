"""Deterministic completion-criterion validators."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.memory import secrets
from harness.store import tasks
from harness.store.db import Database
from harness.tools.gateway import PathDeniedError, resolve_workspace_path

_CALL = re.compile(r"^(?P<name>[a-z_]+)\((?P<arguments>.*)\)$")
_ACTION_ID = re.compile(r"^action_[0-9a-f]{8}$")
_RECEIPT_PATH = re.compile(
    r"^(?:error|ok|tool_id|truncated|(?:output|reconciliation)(?:\.[A-Za-z0-9_-]+)*)$"
)

# The closed set of deterministic validators, with the arity `evaluate` accepts.
# Written as signatures because this is what the planner is shown and what a
# rejection quotes back: naming the set without its call shape produced plans
# with the right validator and the wrong number of arguments. Keep the keys and
# `REGISTERED` in step — the plan validator checks membership, `evaluate`
# dispatches on the same names.
SIGNATURES = {
    "file_exists": "file_exists(path)",
    "file_contains": "file_contains(path, text)",
    "observation_equals": "observation_equals(target, path, expected)",
    "observation_field_true": "observation_field_true(target, path)",
}
REGISTERED = frozenset(SIGNATURES)
_ARITIES = {name: signature.count(",") + 1 for name, signature in SIGNATURES.items()}

# `latest` resolved to nothing: no tool has run for this step in any plan
# version. Distinct from a named action id that does not exist, because this one
# is repairable — the model can call the tool.
NO_STEP_OBSERVATION = "no observation for this step"

# The step has a receipt but the criterion addresses a path that is not in it.
# Distinct from a path that resolves to null/false: only this one is repaired by
# writing a different path, and calling the tool again cannot help.
UNRESOLVED_EVIDENCE = "evidence path absent from the receipt"

# The receipt envelope. `plan` validates written evidence against this same set,
# and `resolvable_paths` will not offer a path outside it. `reconciliation`
# holds what a verify handler observed of an external mutation; it is null on
# every other receipt, so no path under it resolves there.
RECEIPT_FIELDS = frozenset({"error", "ok", "output", "reconciliation", "tool_id", "truncated"})

MAX_RESOLVABLE_PATHS = 24
# Tighter than the refusal's cap: this set rides every planning prompt, in the
# per-turn region that is re-prefilled on each call, and it is offered for every
# tool the goal allows rather than for one step's receipts.
MAX_OFFERED_TOOL_PATHS = 8
_MAX_EVIDENCE_DEPTH = 6
# A path segment is a key name chosen by whatever produced the receipt, so an
# MCP server picks it. Bounded in spelling and in length: without the length
# bound an identifier-shaped segment is still an arbitrary string, and a
# credential-shaped key (`key-AKIA...-suffix`) passed the charset test intact.
# Every offered path is additionally screened by the secret detector below.
_PATH_SEGMENT = re.compile(r"[A-Za-z0-9_-]{1,40}")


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


def call_syntax_error(value: str) -> str | None:
    """Return why a registered validator call cannot execute as written.

    Registration answers only whether the validator name exists. Plans also
    need a viable call: exact arity, a real receipt target rather than a
    signature placeholder, and a path relative to the receipt envelope. Keep
    named action IDs valid because the Phase 3 contract permits them, while
    rejecting arbitrary prose that runtime would otherwise treat as an ID.
    """
    name, arguments = _arguments(value)
    expected = _ARITIES.get(name)
    if expected is None:
        return "validator is not registered"
    if len(arguments) != expected:
        return f"expected {expected} arguments, received {len(arguments)}"
    if name not in {"observation_equals", "observation_field_true"}:
        return None

    target = _literal(arguments[0])
    if not isinstance(target, str) or (target != "latest" and _ACTION_ID.fullmatch(target) is None):
        return 'receipt target must be "latest" or an action_<8 hex> ID'

    path = _literal(arguments[1])
    if not isinstance(path, str):
        return "receipt path must be a string"
    normalized = path.removeprefix("$.").strip(".")
    if _RECEIPT_PATH.fullmatch(normalized) is None:
        return "receipt path must be relative to the receipt envelope"
    return None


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


def _latest_dispatch(
    database: Database,
    task_id: str,
    *,
    step_id: str | None,
) -> list[dict[str, Any]]:
    """Every receipt the newest dispatch produced, in declared order.

    A parallel batch is one dispatch, so its members are one observation: the
    step issued them together and no member is newer than another. Resolving
    only the last of them is what stalled `task_9c6e0837` (2026-08-08), whose
    criteria named a field carried by the batch's search member while `latest`
    saw its third member, a fetch.

    Deliberately narrower than `evaluate_observational`, which searches the
    whole step lineage: a deterministic gate judges the most recent dispatch,
    so a retry that failed cannot pass on a receipt an earlier attempt earned.
    """
    scope = None if step_id is None else set(tasks.equivalent_step_ids(database, step_id))
    settled = [
        action
        for action in tasks.list_actions(database, task_id)
        if action.receipt is not None and (scope is None or action.step_id in scope)
    ]
    if not settled:
        return []
    newest = settled[-1]
    if newest.batch_id is None:
        return [newest.receipt]
    return [
        action.receipt
        for action in sorted(
            (value for value in settled if value.batch_id == newest.batch_id),
            key=lambda value: value.batch_seq or 0,
        )
    ]


def _observation(
    database: Database,
    task_id: str,
    action_id: str,
    *,
    step_id: str | None = None,
) -> dict[str, Any] | None:
    if action_id == "latest":
        receipts = _latest_dispatch(database, task_id, step_id=step_id)
        return receipts[-1] if receipts else None
    try:
        action = tasks.get_action(database, action_id)
    except tasks.ActionNotFound:
        return None
    if action.task_id != task_id:
        return None
    return action.receipt


def _observations(
    database: Database,
    task_id: str,
    *,
    step_id: str | None,
) -> list[dict[str, Any]]:
    """Receipts in durable order, optionally scoped across a step's lineage."""
    # A revision replaces every step id. Follow work-equivalent ids so criteria
    # keep the receipts already earned by an unchanged step or a criterion-only
    # repair, while a description/tool edit still starts clean.
    scope = None if step_id is None else set(tasks.equivalent_step_ids(database, step_id))
    return [
        action.receipt
        for action in tasks.list_actions(database, task_id)
        if action.receipt is not None and (scope is None or action.step_id in scope)
    ]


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
            candidates = (
                _latest_dispatch(database, task_id, step_id=step_id)
                if target == "latest"
                else [
                    receipt
                    for receipt in [_observation(database, task_id, target, step_id=step_id)]
                    if receipt is not None
                ]
            )
            if not candidates:
                return ValidationResult(
                    False, NO_STEP_OBSERVATION if target == "latest" else "observation not found"
                )
            path = str(_literal(arguments[1]))
            # Members of one batch are concurrent, so declared order is the only
            # order there is; a later member still wins a path two of them carry.
            found, value = False, None
            for receipt in reversed(candidates):
                found, value = _field(receipt, path)
                if found:
                    break
            if name == "observation_equals":
                return ValidationResult(
                    found and value == _literal(arguments[2]), "field comparison"
                )
            return ValidationResult(found and value is True, "boolean field check")
    except (OSError, PathDeniedError, ValueError):
        return ValidationResult(False, "validator policy or I/O failure")
    return ValidationResult(False, "unknown or malformed validator")


def step_observation(database: Database, *, task_id: str, step_id: str) -> dict[str, Any] | None:
    """The latest receipt for this step, following its lineage across revisions."""
    return _observation(database, task_id, "latest", step_id=step_id)


def has_step_observation(database: Database, *, task_id: str, step_id: str) -> bool:
    """Whether any tool has produced a receipt for this step, lineage included."""
    return step_observation(database, task_id=task_id, step_id=step_id) is not None


def observed_tool_ids(database: Database, *, task_id: str, step_id: str) -> set[str]:
    """Tools that have produced a receipt for this step, lineage included."""
    return {
        receipt["tool_id"]
        for receipt in _observations(database, task_id, step_id=step_id)
        if isinstance(receipt.get("tool_id"), str)
    }


def resolvable_paths(receipt: Any) -> list[str]:
    """Evidence paths into ``receipt`` that an observational criterion could satisfy.

    Offered to the model when the path it wrote does not resolve, so that the
    refusal names the legal alternative instead of only the violation. A
    criterion passes on a value that is neither absent, null, nor false, so
    paths to null and false are left out — offering them would move the refusal
    rather than end it.

    Lists contribute index 0 only: the planner needs the shape, not an
    enumeration. Depth, count, and segment spelling are all bounded because the
    keys come from tool output, and a path outside `RECEIPT_FIELDS` or using
    segments `plan` will not accept is never offered.
    """
    found: list[str] = []

    def walk(value: Any, prefix: str, depth: int) -> None:
        if len(found) >= MAX_RESOLVABLE_PATHS or depth > _MAX_EVIDENCE_DEPTH:
            return
        if isinstance(value, dict):
            items: list[tuple[str, Any]] = [(str(key), item) for key, item in value.items()]
        elif isinstance(value, list):
            items = [("0", value[0])] if value else []
        else:
            return
        for key, child in items:
            if len(found) >= MAX_RESOLVABLE_PATHS:
                return
            if _PATH_SEGMENT.fullmatch(key) is None or secrets.check(key) is not None:
                continue
            if depth == 1 and key not in RECEIPT_FIELDS:
                continue
            path = f"{prefix}.{key}"
            if child is not None and child is not False:
                found.append(path)
            walk(child, path, depth + 1)

    walk(receipt, "latest", 1)
    return found


def step_resolvable_paths(database: Database, *, task_id: str, step_id: str) -> list[str]:
    """Evidence paths satisfiable by *any* receipt this step has earned.

    `evaluate_observational` resolves `latest.<path>` against every receipt in
    the step's lineage, newest first, precisely so a step may mix tools with
    different envelopes. An offer built from the newest receipt alone therefore
    withholds paths the evaluator would have accepted — it can even omit the one
    the criterion was reaching for. Offer the same set the evaluator searches,
    in the same newest-first order, deduplicated and under the same cap.
    """
    found: list[str] = []
    seen: set[str] = set()
    for receipt in reversed(_observations(database, task_id, step_id=step_id)):
        for path in resolvable_paths(receipt):
            if path in seen:
                continue
            seen.add(path)
            found.append(path)
            if len(found) >= MAX_RESOLVABLE_PATHS:
                return found
    return found


def offered_tool_paths(database: Database, tool_ids: list[str]) -> dict[str, list[str]]:
    """Receipt paths each tool has actually produced, to offer the planner.

    The dead evidence path was the most expensive planning defect on the live
    deployment: 14 of 98 tasks between 2026-07-25 and 08-08 wrote a criterion
    whose path never resolves, and those tasks ran a median 170s against 43s and
    failed half the time against a quarter. Every path they got wrong was a
    guess at a field name — `mcp_result.event_id` where the tool returns
    `mcp_result.event`, `mcp_result.events` where it returns `results` — and in
    every case the right one was already sitting in a stored receipt.

    Built from `resolvable_paths`, which is the same projection the dead-path
    refusal already offers, so there is one hardened definition of what a
    receipt path may look like rather than two. Capped harder here than there:
    this rides in the prompt on the happy path, not only in a refusal.

    Returns nothing for a tool with no successful receipt yet. That is the
    normal state for a newly registered tool, and it must stay silent rather
    than guess — the envelope rules in the planner instruction still apply.
    """
    offered: dict[str, list[str]] = {}
    for tool_id in tool_ids:
        found: list[str] = []
        seen: set[str] = set()
        for receipt in tasks.recent_tool_receipts(database, tool_id):
            for path in resolvable_paths(receipt):
                if path in seen:
                    continue
                seen.add(path)
                found.append(path)
                if len(found) >= MAX_OFFERED_TOOL_PATHS:
                    break
            if len(found) >= MAX_OFFERED_TOOL_PATHS:
                break
        if found:
            offered[tool_id] = found
    return offered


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
    receipts = (
        _observations(database, task_id, step_id=step_id)
        if action_id == "latest" and step_id is not None
        else []
    )
    if receipts:
        # A step may legally use tools with different receipt envelopes. Resolve
        # each path against the newest receipt that carries it: a later MCP fetch
        # must not erase an earlier HTTP-search observation. When two receipts
        # carry the same path, the newer value still wins.
        for receipt in reversed(receipts):
            found, value = _field(receipt, path)
            if found:
                return ValidationResult(
                    value is not None and value is not False, "observational evidence"
                )
        return ValidationResult(False, UNRESOLVED_EVIDENCE)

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
    if not found:
        # Repairable only by rewriting the path, so it must not be reported as
        # the same failure as a path that resolves to nothing useful.
        return ValidationResult(False, UNRESOLVED_EVIDENCE)
    return ValidationResult(value is not None and value is not False, "observational evidence")
