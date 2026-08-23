"""Path confinement: keep a tool call's paths inside its workspace root.

This is the single confinement site named by BUILD_SPEC_PHASE13 §6.2. It moved
out of `gateway.py` on 2026-08-23 for size only; there is still exactly one.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.tools.registry import ToolSpec


class PathDeniedError(ValueError):
    pass


class ProjectDisabledError(ValueError):
    """The task is bound to a project the operator has since disabled."""


class PathProtectedError(PathDeniedError):
    """A write to a path inside the root that the operator marked unwritable.

    Distinct from an escape on purpose. "You left the project" and "you tried
    to rewrite the spec that governs you" are different faults with different
    fixes, and a denial the operator cannot tell apart is one they cannot act
    on. Carries the glob so the audit names the rule that fired.
    """

    def __init__(self, glob: str) -> None:
        super().__init__(glob)
        self.glob = glob


def contains_symlink(workspace: Path, relative: Path) -> bool:
    current = workspace
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            return True
    return False


def resolve_workspace_path(
    workspace: Path,
    value: str,
    *,
    protected: Sequence[str] = (),
    mutating: bool = False,
) -> str:
    """Confine a path to ``workspace``, and refuse to mutate a protected one.

    The single confinement site, and it stays single (`BUILD_SPEC_PHASE13.md`
    §6.2). Phase 13 points it at an operator-registered project root instead
    of `[workspace].root` for tasks that carry a project — the rule does not
    change, only the root it is handed.

    The protected check lives *here*, not beside this function, so "inside the
    root" and "not this subtree" cannot drift apart: a symlink that satisfies
    the first cannot dodge the second, because both decide after resolution.

    ``protected`` denies writes and never reads. Reading the spec that governs
    a coding task is the point of having it in the tree, and §6.4 binds the
    same subtrees read-only inside the command sandbox for the same reason.
    """
    candidate = Path(value)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or contains_symlink(workspace, candidate)
    ):
        raise PathDeniedError
    resolved = (workspace / candidate).resolve()
    if not resolved.is_relative_to(workspace):
        raise PathDeniedError
    relative = resolved.relative_to(workspace).as_posix()
    if mutating:
        glob = protected_match(relative, protected)
        if glob is not None:
            raise PathProtectedError(glob)
    return relative


@dataclass(frozen=True, slots=True)
class PathPolicy:
    """The root a tool call's paths resolve against, and its write-denied set."""

    root: Path
    protected: tuple[str, ...] = ()


_GLOB_TOKEN = re.compile(r"\*\*/|\*\*|\*|[^*]+")


@functools.cache
def _glob_to_regex(glob: str) -> re.Pattern[str]:
    """Compile a protected-path glob to a regex. `**` matches zero or more
    path segments (including none, so it also matches a top-level file);
    `*` matches within a single segment. Python 3.12 has no
    PurePath.full_match, so this is a small hand-rolled equivalent."""
    parts: list[str] = []
    for token in _GLOB_TOKEN.findall(glob):
        if token == "**/":
            parts.append(r"(?:.*/)?")
        elif token == "**":
            parts.append(r".*")
        elif token == "*":
            parts.append(r"[^/]*")
        else:
            parts.append(re.escape(token))
    return re.compile("^" + "".join(parts) + "$")


def protected_match(relative: str, protected: Sequence[str]) -> str | None:
    """The first glob that claims this path, or None. Named so a denial can be
    audited with the glob that matched rather than a bare refusal."""
    for glob in protected:
        if _glob_to_regex(glob).match(relative):
            return glob
    return None


def validate_paths(
    workspace: Path,
    spec: ToolSpec,
    arguments: dict[str, Any],
    *,
    protected: Sequence[str] = (),
) -> dict[str, Any]:
    checked = dict(arguments)
    properties = spec.input_schema.get("properties", {})
    # A tool that cannot change the tree cannot be refused by the protected
    # set. Derived from the spec rather than a second list of tool ids, so a
    # new mutating tool inherits the rule by declaring what it is.
    mutating = spec.side_effect_level != "none"
    for name, field in properties.items():
        if name not in checked:
            continue
        if field.get("format") == "workspace_path":
            checked[name] = resolve_workspace_path(
                workspace, checked[name], protected=protected, mutating=mutating
            )
        elif field.get("format") == "workspace_glob":
            glob = Path(checked[name])
            if glob.is_absolute() or ".." in glob.parts:
                raise PathDeniedError
    return checked
