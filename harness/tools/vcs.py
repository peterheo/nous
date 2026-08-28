"""Harness-initiated git, with fixed argv and no model input — Phase 13 §6.5.

Sibling of `sandbox.py`: both spawn a subprocess, neither is a tool. The
distinction between them is the whole reason this module is separate and is
worth stating once. `sandbox.py` runs a command *the model wrote*, which is why
it needs a namespace jail and why it cost three stop-line amendments. Nothing
here takes model input at all — the argv is built from constants and durable
row values, and there is no shell — so these calls sit inside Phase 5's
existing narrowing and needed none of §0.2.

Every function is a query or a bounded state change on one work tree. There is
deliberately no `commit`, no `merge`, no `push`, no `checkout` of an arbitrary
ref, and no remote operation of any kind: §9 forbids self-deployment, and a
function that does not exist cannot be called by mistake.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_TIMEOUT_S = 30


class GitUnavailable(RuntimeError):  # noqa: N818 - reads as the condition it names
    """git is absent, or the path is not a usable work tree."""


@dataclass(frozen=True, slots=True)
class WorkingDiff:
    stat: str
    porcelain: str
    changed_files: int


@lru_cache(maxsize=1)
def available() -> bool:
    return shutil.which("git") is not None


def _git(root: str | Path, *arguments: str) -> str:
    """Run one git subcommand in ``root``. Fixed argv, never a shell."""
    if not available():
        raise GitUnavailable("git_not_installed")
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell, no model input
            ["git", "-C", str(root), *arguments],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise GitUnavailable("git_failed") from error
    if completed.returncode != 0:
        raise GitUnavailable(completed.stderr.strip()[:200] or "git_failed")
    return completed.stdout


def head_commit(root: str | Path) -> str:
    """The commit a task's work will be measured against.

    Fails on a repository with no commits at all — deliberately. There would be
    nothing to revert to, and §5.1 would rather refuse the task than let it
    mutate an unsnapshottable tree.
    """
    return _git(root, "rev-parse", "HEAD").strip()


def current_branch(root: str | Path) -> str:
    return _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()


def create_branch(root: str | Path, name: str) -> None:
    """Create ``name`` at HEAD and switch to it, or switch to it if it exists.

    Reuse rather than failure, because `ensure_snapshot` is called before every
    mutation and a task that resumes after a restart must land on its own
    branch again rather than on a second one.
    """
    try:
        _git(root, "checkout", "-q", "-b", name)
    except GitUnavailable:
        _git(root, "checkout", "-q", name)


def working_diff(root: str | Path) -> WorkingDiff:
    """What the tree has become, computed now rather than stored at settle.

    On demand because the branch is the source of truth: a diff captured when
    the task settled would go stale the moment the operator touched anything,
    and would then disagree with the tree it claims to describe.
    """
    porcelain = _git(root, "status", "--porcelain")
    return WorkingDiff(
        stat=_git(root, "diff", "--stat", "HEAD"),
        porcelain=porcelain,
        changed_files=len([line for line in porcelain.splitlines() if line.strip()]),
    )


def working_patch(root: str | Path, *, max_bytes: int) -> tuple[str, bool]:
    """The unified patch of the work tree against HEAD, and whether it was cut.

    Returns ``(patch_text, truncated)``. Fixed argv, no model input, no shell.
    ``--no-ext-diff``, ``-c diff.external=``, and ``--no-textconv`` are
    load-bearing, not cosmetic: a checked-out repository's own
    ``.gitattributes`` or ``.git/config`` can name an external diff or
    textconv program, and a git invocation that honours them executes a
    program the operator did not register.
    """
    text = _git(
        root,
        "--no-pager",
        "-c",
        "diff.external=",
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "-U3",
        "HEAD",
    )
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False
    cut = encoded[:max_bytes]
    while cut and cut[-1] & 0xC0 == 0x80:  # cut on a UTF-8 boundary
        cut = cut[:-1]
    return cut.decode("utf-8") + "\n[truncated]", True


def reset_hard(root: str | Path, commit: str) -> None:
    """Discard everything back to ``commit``. Operator-invoked only (§6.5).

    The harness never calls this: `nous code revert` does, behind an explicit
    confirmation, because it destroys uncommitted work. Auto-revert is a §9
    stop line for exactly this reason — deleting work the operator has not seen
    is worse than leaving a branch to clean up.
    """
    _git(root, "reset", "-q", "--hard", commit)
    _git(root, "clean", "-qfd")
