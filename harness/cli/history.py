"""Persistent up/down-arrow command history for the interactive CLIs.

Backed by the stdlib readline module (GNU readline on Linux), so it adds no
dependency. The Console decides which prompts are recorded: real requests
land in history exactly once, gate prompts (y/n confirmations, detach) never
do, and consecutive duplicates collapse.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path

try:
    import readline
except ImportError:  # pragma: no cover - platform without readline
    readline = None  # type: ignore[assignment]

_ANSI_RUN = re.compile(r"\033\[[0-9;]*m")

HISTORY_LIMIT = 1000


def default_history_file() -> Path:
    return Path.home() / ".nous_history"


def readline_safe_prompt(prompt: str) -> str:
    r"""Wrap ANSI color runs in \001/\002 so readline measures the prompt correctly.

    Without the markers readline counts escape bytes as printable columns and
    garbles the line repaint the first time the user presses up-arrow.
    """
    return _ANSI_RUN.sub(lambda match: f"\001{match.group(0)}\002", prompt)


def slash_completer(
    commands: Sequence[str],
    *,
    buffer_fn: Callable[[], str] | None = None,
) -> Callable[[str, int], str | None]:
    """Tab-complete slash commands, but only as the first word of the line."""
    if buffer_fn is None and readline is not None:
        buffer_fn = readline.get_line_buffer

    def complete(text: str, state: int) -> str | None:
        line = buffer_fn() if buffer_fn is not None else ""
        if not line.startswith("/") or " " in line.rstrip():
            return None
        matches = [command + " " for command in commands if command.startswith(text)]
        return matches[state] if state < len(matches) else None

    return complete


def install_completer(commands: Sequence[str]) -> None:
    if readline is None:
        return
    readline.set_completer(slash_completer(commands))
    readline.set_completer_delims(" \t")
    readline.parse_and_bind("tab: complete")


class PromptHistory:
    """Cross-session prompt history stored in an owner-only file."""

    def __init__(self, path: Path, *, limit: int = HISTORY_LIMIT) -> None:
        self.path = Path(path)
        self.limit = limit

    @property
    def available(self) -> bool:
        return readline is not None

    def load(self) -> None:
        if readline is None:
            return
        readline.set_history_length(self.limit)
        try:
            readline.read_history_file(self.path)
        except OSError:
            pass

    def length(self) -> int:
        return readline.get_current_history_length() if readline is not None else 0

    def reconcile(self, before: int, line: str, *, record: bool) -> None:
        """Settle history after one read: add a recorded line once, drop the rest.

        At a real terminal readline appends the typed line itself; with an
        injected input function nothing is appended. Comparing against the
        pre-read length handles both without double entries.
        """
        if readline is None:
            return
        auto_added = self.length() > before
        if not record or not line.strip():
            if auto_added:
                readline.remove_history_item(self.length() - 1)
            return
        if not auto_added:
            previous = readline.get_history_item(self.length()) if self.length() else None
            if line != previous:
                readline.add_history(line)
        self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            readline.write_history_file(self.path)
            self.path.chmod(0o600)
        except OSError:
            pass
