"""Git state for the banner, read straight off the filesystem.

The banner repaints on every `/clear`, so a fork per repaint is a real cost
for a fact that changes hourly. `head_state` reads `.git/HEAD` directly
instead of shelling out; the price is that dirty-tree state is not reported,
which is stated here rather than faked.
"""

from __future__ import annotations

from pathlib import Path

_DETACHED_LENGTH = 40


def head_state(root: Path) -> str | None:
    """The current branch (or detached position), or `None` if unreadable."""
    git_dir = root / ".git"
    head_path = git_dir / "HEAD"
    try:
        if not head_path.is_file():
            return None
        content = head_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if content.startswith("ref: "):
        ref = content.removeprefix("ref: ")
        name = ref.removeprefix("refs/heads/")
        suffix = ""
        if (git_dir / "MERGE_HEAD").exists():
            suffix = " (merging)"
        elif (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists():
            suffix = " (rebasing)"
        elif (git_dir / "CHERRY_PICK_HEAD").exists():
            suffix = " (cherry-picking)"
        return f"{name}{suffix}"
    if len(content) == _DETACHED_LENGTH and all(char in "0123456789abcdef" for char in content):
        return f"detached at {content[:7]}"
    return None
