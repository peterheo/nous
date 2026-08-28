"""`apply_patch` — multi-hunk, multi-file edits in one call, Phase 13 §6.3.

Marker-line format (OpenCode's, simpler than unified diff for a model to
write):

```
*** Begin Patch
*** Update File: path/to/file.py
@@ optional context anchor, informational only
 context line (must match exactly)
-line to remove
+line to add
*** Add File: path/to/new_file.py
+new file content
*** Delete File: path/to/old_file.py
*** End Patch
```

Matching is strict — the same exact-substring, count-checked match
`edit_file` already uses (`harness.tools.code.apply_edit`), reused rather than
reimplemented. Each hunk's context-and-removed block must appear exactly once
in the file's current content; anything else is refused, mutating nothing.
This is not the approximate-content matching §6.3 forbids by name — it is the
same exact match `edit_file` performs, applied hunk by hunk, with the added
ability to touch several files and several places in one call. A hunk that
fails to match exactly raises the same `edit_no_match` / `edit_match_not_unique`
reasons `edit_file` does: both mean the model does not know which text it is
changing, and both are fixed the same way — quote more surrounding lines.

Atomic: every referenced path is resolved and existence-checked first, then
every update's new content is computed in memory, and only once every action
in the patch has succeeded does anything touch disk. A parse failure, a path
violation, or a content-match failure on any one file rejects the entire
patch.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.tools.code import apply_edit, read_for_edit
from harness.tools.paths import resolve_workspace_path
from harness.tools.registry import (
    ToolInputError,
    ToolRegistry,
    ToolSpec,
    protected_paths,
)

_BEGIN = "*** Begin Patch"
_END = "*** End Patch"
_UPDATE_PREFIX = "*** Update File: "
_ADD_PREFIX = "*** Add File: "
_DELETE_PREFIX = "*** Delete File: "
_MARKER_PREFIXES = (_UPDATE_PREFIX, _ADD_PREFIX, _DELETE_PREFIX)


@dataclass(frozen=True, slots=True)
class Hunk:
    old_lines: list[str]
    new_lines: list[str]
    additions: int
    removals: int


@dataclass(frozen=True, slots=True)
class UpdateAction:
    path: str
    hunks: list[Hunk]


@dataclass(frozen=True, slots=True)
class AddAction:
    path: str
    content: str
    additions: int


@dataclass(frozen=True, slots=True)
class DeleteAction:
    path: str


ParsedAction = UpdateAction | AddAction | DeleteAction


def _is_marker(line: str) -> bool:
    return line == _END or line.startswith(_MARKER_PREFIXES)


def _parse_update_hunks(body: list[str], index: int) -> tuple[list[Hunk], int]:
    hunks: list[Hunk] = []
    old_lines: list[str] = []
    new_lines: list[str] = []
    additions = 0
    removals = 0

    def flush() -> None:
        nonlocal additions, removals
        if old_lines or new_lines:
            hunks.append(Hunk(list(old_lines), list(new_lines), additions, removals))
        old_lines.clear()
        new_lines.clear()
        additions = 0
        removals = 0

    while index < len(body) and not _is_marker(body[index]):
        line = body[index]
        if line.startswith("@@"):
            flush()
        elif line.startswith(" "):
            old_lines.append(line[1:])
            new_lines.append(line[1:])
        elif line.startswith("-"):
            old_lines.append(line[1:])
            removals += 1
        elif line.startswith("+"):
            new_lines.append(line[1:])
            additions += 1
        elif line == "":
            old_lines.append("")
            new_lines.append("")
        else:
            raise ToolInputError("invalid_patch_format")
        index += 1
    flush()
    if not hunks:
        raise ToolInputError("invalid_patch_format")
    return hunks, index


def _parse_add_content(body: list[str], index: int) -> tuple[str, int, int]:
    lines: list[str] = []
    while index < len(body) and not _is_marker(body[index]):
        line = body[index]
        if line.startswith("+"):
            lines.append(line[1:])
        elif line == "":
            lines.append("")
        else:
            raise ToolInputError("invalid_patch_format")
        index += 1
    content = "\n".join(lines) + ("\n" if lines else "")
    return content, len(lines), index


def _claim_path(path: str, seen_paths: set[str]) -> None:
    if path in seen_paths:
        raise ToolInputError("duplicate_path_in_patch")
    seen_paths.add(path)


def parse_patch(text: str) -> list[ParsedAction]:
    """Parse a marker-line patch into an ordered list of file actions.

    Raises `ToolInputError` named from the closed reason vocabulary; never a
    raw parser message, which would echo attacker- or model-authored text.
    """
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or lines[0].strip() != _BEGIN or lines[-1].strip() != _END:
        raise ToolInputError("invalid_patch_format")

    body = lines[1:-1]
    actions: list[ParsedAction] = []
    seen_paths: set[str] = set()
    index = 0
    while index < len(body):
        line = body[index]
        if line.startswith(_UPDATE_PREFIX):
            path = line[len(_UPDATE_PREFIX) :].strip()
            _claim_path(path, seen_paths)
            hunks, index = _parse_update_hunks(body, index + 1)
            actions.append(UpdateAction(path=path, hunks=hunks))
        elif line.startswith(_ADD_PREFIX):
            path = line[len(_ADD_PREFIX) :].strip()
            _claim_path(path, seen_paths)
            content, additions, index = _parse_add_content(body, index + 1)
            actions.append(AddAction(path=path, content=content, additions=additions))
        elif line.startswith(_DELETE_PREFIX):
            path = line[len(_DELETE_PREFIX) :].strip()
            _claim_path(path, seen_paths)
            actions.append(DeleteAction(path=path))
            index += 1
        else:
            raise ToolInputError("invalid_patch_format")
    if not actions:
        raise ToolInputError("empty_patch")
    return actions


def _resolve_and_check(
    workspace: Path, action: ParsedAction, protected: tuple[str, ...]
) -> tuple[str, Path]:
    """Confine ``action``'s path and check the existence its kind requires.

    The single confinement site (`resolve_workspace_path`), called once per
    referenced path -- there is no array-of-paths field for `validate_paths`
    to have resolved instead.
    """
    relative = resolve_workspace_path(workspace, action.path, protected=protected, mutating=True)
    target = workspace / relative
    if isinstance(action, AddAction):
        if target.exists():
            raise ToolInputError("file_already_exists")
    elif not target.is_file() or target.is_symlink():
        raise ToolInputError("file_not_found")
    return relative, target


def _compute_change(action: ParsedAction, target: Path) -> tuple[str | None, str, int, int]:
    """Return (new content or None for a delete, action kind, additions, removals)."""
    if isinstance(action, UpdateAction):
        content = read_for_edit(target)
        additions = removals = 0
        for hunk in action.hunks:
            content = apply_edit(content, "\n".join(hunk.old_lines), "\n".join(hunk.new_lines), 1)
            additions += hunk.additions
            removals += hunk.removals
        return content, "update", additions, removals
    if isinstance(action, AddAction):
        return action.content, "add", action.additions, 0
    return None, "delete", 0, len(read_for_edit(target).splitlines())


def apply_patch(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    """Parse, validate, and atomically apply a multi-file patch.

    Every path is resolved through `resolve_workspace_path`, the single
    confinement site, exactly as `edit_file` and `write_file` are — this
    handler just resolves several instead of relying on `validate_paths`,
    because the schema carries paths embedded in `patch_text` rather than as
    a field of their own (no array-of-paths surface is introduced).

    Every result is computed before anything is written, so a parse failure,
    a path violation, or a content-match failure on any one file leaves the
    whole patch unapplied.
    """
    actions = parse_patch(arguments["patch_text"])
    protected = protected_paths()

    writes: list[tuple[Path, str]] = []
    deletes: list[Path] = []
    details: list[dict[str, object]] = []
    additions = 0
    removals = 0
    for action in actions:
        relative, target = _resolve_and_check(workspace, action, protected)
        content, kind, adds, rems = _compute_change(action, target)
        additions += adds
        removals += rems
        details.append({"path": relative, "action": kind})
        if content is None:
            deletes.append(target)
        else:
            writes.append((target, content))

    for target, content in writes:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for target in deletes:
        target.unlink()

    return {
        "files_changed": len(details),
        "additions": additions,
        "removals": removals,
        "details": details,
    }


def register_apply_patch(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            tool_id="apply_patch",
            description=(
                "Apply a multi-hunk, multi-file patch inside the configured project in one "
                "call. Format: `*** Begin Patch`, then one or more of `*** Update File: <path>` "
                "(hunks of lines starting ' ' for context, '-' for removed, '+' for added), "
                "`*** Add File: <path>` (all lines start '+'), or `*** Delete File: <path>`, "
                "ending with `*** End Patch`. Matching is exact: an update hunk's context and "
                "removed lines must appear exactly once in the file's current content, quoted "
                "the same way edit_file requires. Prefer edit_file for one change to one file; "
                "use this for several related changes in a single call. Returns "
                "output.files_changed, output.additions, output.removals, and output.details "
                "(each entry's path and action)."
            ),
            input_schema={
                "type": "object",
                "required": ["patch_text"],
                "additionalProperties": False,
                "properties": {
                    "patch_text": {
                        "type": "string",
                        "minLength": 10,
                        "maxLength": 500_000,
                        "maxUtf8Bytes": 500_000,
                    },
                },
            },
            handler=apply_patch,
            timeout_s=30.0,
            output_limit_bytes=200_000,
            receipt_class="transactional",
            side_effect_level="local_reversible",
            confirmation_policy="required_when_overwriting",
            parallel_safe=False,
        )
    )
