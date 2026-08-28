"""Precise editing inside a registered project root — Phase 13 §6.3.

`write_file` overwrites whole files, which is the wrong instrument for code: a
local model rewriting a long module silently drops things, and the tool gives
it no way to say "change this one line". `edit_file` is exact-string
replacement with a uniqueness requirement, so an ambiguous edit is refused
rather than applied somewhere the model did not mean.

Two properties are worth stating once rather than at each call site.

*A refused edit mutates nothing.* The match count is checked before the write,
so both failure reasons leave the file byte-identical. An edit that
half-applied would be worse than one that never ran.

*`apply_edit` is the single computation.* The prepare step calls it to hash the
result into `intent_hash`, and the handler calls it to write. If those two
disagreed, a crash-reconciled write would differ from the write the operator
confirmed. This is also why `edit_file` needs no idempotency key of its own:
its precondition is the old text being present, which its own success removes,
so a retry after an interrupted edit fails closed rather than double-applying.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from harness.tools.registry import ToolInputError, ToolRegistry, ToolSpec

# Every tool that mutates a file in the tree, named once. Four sites decide
# something from this — the prepare step, the dispatch prior-state loader, the
# pre-execution target-changed check, and crash reconciliation — and they were
# each spelled `== "write_file"` before `edit_file` existed. A fifth reader
# added later inherits the set rather than a fifth string literal.
#
# `apply_patch` is deliberately NOT a member. It mutates files inside a
# project and must not run unsnapshotted (§5.1 contract 1) — but that
# protection comes from `PROJECT_ONLY_TOOLS`/`agent/snapshot.py`'s branch
# requirement, not from this set. The four call sites above key their
# prior-state and reconciliation logic on a single `arguments["path"]`, which
# `apply_patch` does not have (`patch_text` carries several paths). Adding it
# here without extending those sites to a multi-path shape sends
# `apply_patch` dispatched through the full agent loop into an unhandled
# `KeyError` in `agent/execution.py:prepare_write` and its callers. Multi-file
# prior-state tracking for `apply_patch` is a future enhancement; until then
# the snapshot branch is its only rollback mechanism.
MUTATING_FILE_TOOLS: frozenset[str] = frozenset({"write_file", "edit_file"})


def apply_edit(text: str, old_text: str, new_text: str, expect_count: int) -> str:
    """Return ``text`` with ``old_text`` replaced, or raise a named reason.

    Exact match only, deliberately. Multiplicity is not the fault; ambiguity
    is. A model that states how many occurrences it expects has demonstrated it
    knows what it is changing, so a counted multi-replacement is legal and an
    uncounted one is not.

    Relaxed matching is *measured* rather than applied — see
    `match_diagnostics`. The reasoning is in DECISIONS.md 2026-08-16: the case
    for forgiving layout rests on another harness's model, not ours, and the
    tier that would pay is the tier our own miss rate names.
    """
    if old_text == new_text:
        raise ToolInputError("edit_no_change")
    count = text.count(old_text)
    if count == 0:
        raise ToolInputError("edit_no_match")
    if count != expect_count:
        raise ToolInputError("edit_match_not_unique")
    return text.replace(old_text, new_text)


def _without_common_indent(text: str) -> str:
    lines = text.split("\n")
    body = [line for line in lines if line.strip()]
    if not body:
        return text
    indent = min(len(line) - len(line.lstrip()) for line in body)
    return "\n".join(line if not line.strip() else line[indent:] for line in lines)


def _count_indentation_flexible(text: str, old_text: str) -> int:
    """Matches ignoring a uniform indentation shift. Every token still identical."""
    span = len(old_text.split("\n"))
    lines = text.split("\n")
    if span > len(lines):
        return 0
    normalized = _without_common_indent(old_text)
    return sum(
        1
        for start in range(len(lines) - span + 1)
        if _without_common_indent("\n".join(lines[start : start + span])) == normalized
    )


def _count_line_trimmed(text: str, old_text: str) -> int:
    """Matches ignoring per-line leading and trailing whitespace."""
    find_lines = old_text.split("\n")
    if find_lines and find_lines[-1] == "":
        find_lines.pop()
    span = len(find_lines)
    lines = text.split("\n")
    if span == 0 or span > len(lines):
        return 0
    wanted = [line.strip() for line in find_lines]
    return sum(
        1
        for start in range(len(lines) - span + 1)
        if [line.strip() for line in lines[start : start + span]] == wanted
    )


# Relaxations that forgive *layout* while preserving every token, in the order
# a future implementation would try them. Approximate-content strategies are
# deliberately absent: opencode's BlockAnchorReplacer accepts a block whose
# middle lines score >= 0.65 Levenshtein and its ContextAwareReplacer accepts
# >= 50% matching middle lines, which is how a model that misremembers the
# middle of a function gets the real block replaced by text written against
# code that does not exist (sst/opencode #2433, #1261). Measuring cannot tell
# us those are safe, so they are not measured.
_RELAXATIONS = (
    ("indentation_flexible", _count_indentation_flexible),
    ("line_trimmed", _count_line_trimmed),
)


def match_diagnostics(text: str, old_text: str, expect_count: int) -> dict[str, object]:
    """What a relaxed matcher *would* have found, computed and never applied.

    The shadow half of the exact-match decision: it answers "how often does a
    layout-only relaxation rescue a failed edit, on this model, on this
    codebase" from the `events` record instead of from inference. Adopting a
    tier later is a code change with its own evidence.

    Derived facts only, never the quoted text. `old_text` is model-authored and
    drawn from a source file, so it can carry a credential, and an event
    payload is durable — the same rule that has `events` record a secret's
    pattern name and never its value.
    """
    exact = text.count(old_text)
    report: dict[str, object] = {
        "expect_count": expect_count,
        "exact": exact,
        "old_text_lines": len(old_text.split("\n")),
        "old_text_bytes": len(old_text.encode("utf-8")),
        "file_lines": len(text.split("\n")),
        "rescued_by": None,
    }
    for name, count_matches in _RELAXATIONS:
        count = count_matches(text, old_text)
        report[name] = count
        # Relaxation only ever adds matches, so it can never resolve an
        # ambiguity -- only a miss. Recording both rates separately matters:
        # a miss is a matching problem and an ambiguity is a prompt problem.
        if report["rescued_by"] is None and exact != expect_count and count == expect_count:
            report["rescued_by"] = name
    return report


def read_for_edit(path: Path) -> str:
    """Read the file an edit targets, naming what is wrong with it if it cannot
    be edited. Shared with the prepare step so both agree on what counts as
    editable."""
    if not path.is_file() or path.is_symlink():
        raise ToolInputError("file_not_found")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise ToolInputError("not_a_file") from error
    except OSError as error:
        raise ToolInputError("file_not_found") from error


def edit_file(root: Path, arguments: dict[str, Any]) -> dict[str, object]:
    relative = arguments["path"]
    path = root / relative
    text = read_for_edit(path)
    old_text = arguments["old_text"]
    expect_count = int(arguments.get("expect_count", 1))
    updated = apply_edit(text, old_text, arguments["new_text"], expect_count)
    encoded = updated.encode("utf-8")
    path.write_text(updated, encoding="utf-8")
    return {
        "path": relative,
        "bytes": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "replacements": expect_count,
    }


def register_edit_file(registry: ToolRegistry, *, max_bytes: int) -> None:
    registry.register(
        ToolSpec(
            tool_id="edit_file",
            description=(
                "Replace an exact block of text in one file inside the configured project. "
                "`old_text` must appear exactly `expect_count` times (default 1) or the edit "
                "is refused without changing anything, so include enough surrounding lines to "
                "make it unique. Prefer this over write_file for existing files."
            ),
            input_schema={
                "type": "object",
                "required": ["path", "old_text", "new_text"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"},
                    "old_text": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": max_bytes,
                        "maxUtf8Bytes": max_bytes,
                    },
                    "new_text": {
                        "type": "string",
                        "maxLength": max_bytes,
                        "maxUtf8Bytes": max_bytes,
                    },
                    "expect_count": {"type": "integer", "minimum": 1, "maximum": 100},
                },
            },
            handler=edit_file,
            timeout_s=5.0,
            output_limit_bytes=200_000,
            receipt_class="transactional",
            side_effect_level="local_reversible",
            confirmation_policy="required_when_overwriting",
        )
    )
