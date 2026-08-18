"""Markdown markers → speakable text, at the TTS boundary only.

The model writes for a screen: emphasis, headings, bullets, code spans. A
speech engine has no notion of any of it and reads the markers out loud, so
`**Yes.**` is spoken as "asterisk asterisk Yes period asterisk asterisk".
This module removes the markers and keeps the words.

It is deliberately *not* a markdown parser. It never drops content — no
sentence, number, or code identifier is removed, only the punctuation that
was carrying formatting. What a listener hears is the same text a reader sees
with the formatting applied, which is the property that lets it sit on the
`/voice/speak` boundary without the app and the ear disagreeing.

The mirror of this lives in the app (`src/text/emphasis.ts`), which renders
the same markers as weight and slant instead of removing them.
"""

from __future__ import annotations

import re

# Fence lines vanish; the code between them is still text someone asked to
# hear, so it is spoken rather than dropped.
_FENCE_LINE = re.compile(r"^[ \t]*(?:```|~~~).*$")
_INLINE_CODE = re.compile(r"`+([^`\n]*?)`+")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")

_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+")
_CLOSING_HASHES = re.compile(r"[ \t]+#+[ \t]*$")
_BLOCKQUOTE = re.compile(r"^[ \t]*(?:>[ \t]?)+")
_RULE = re.compile(r"^[ \t]{0,3}([-*_])[ \t]*(?:\1[ \t]*){2,}$")
_TABLE_DIVIDER = re.compile(r"^[ \t]*\|?[ \t:|-]*\|[ \t:|-]*$")
_BULLET = re.compile(r"^[ \t]*[-*+][ \t]+")
_CHECKBOX = re.compile(r"^\[[ xX]\][ \t]+")

# Emphasis, widest run first so `***x***` does not leave a stray marker.
_EMPHASIS = (
    (re.compile(r"\*\*\*([^*]+)\*\*\*"), r"\1"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),
    (re.compile(r"\*([^*\n]+)\*"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9_])___([^_]+)___(?![A-Za-z0-9_])"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9_])__([^_]+)__(?![A-Za-z0-9_])"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9_])_([^_\n]+)_(?![A-Za-z0-9_])"), r"\1"),
    (re.compile(r"~~([^~]+)~~"), r"\1"),
)

# Whatever survived the pairs above was never balanced markup. It is still a
# marker no one wants read aloud.
_STRAY_MARKERS = re.compile(r"[*`~]")
# `max_tool_rounds` is three words to a listener, not one word with two pieces
# of punctuation wedged into it.
_SNAKE_CASE = re.compile(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])")

_BLANK_LINES = re.compile(r"\n{3,}")
_SPACES = re.compile(r"[ \t]{2,}")


def _table_row(line: str) -> str:
    """`| a | b |` reads as "a, b" — the cells, not the scaffolding."""
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return ", ".join(cell for cell in cells if cell)


def _speakable_line(line: str) -> str | None:
    """One line's block markers removed, or None when the line is only markers."""
    if _FENCE_LINE.match(line) or _RULE.match(line) or _TABLE_DIVIDER.match(line):
        return None
    line = _BLOCKQUOTE.sub("", line)
    line = _HEADING.sub("", line)
    line = _CLOSING_HASHES.sub("", line)
    line = _BULLET.sub("", line)
    line = _CHECKBOX.sub("", line)
    if "|" in line:
        line = _table_row(line)
    return line


def to_speech(text: str) -> str:
    """Return `text` with its formatting markers removed and its words intact."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # Line-scoped work first: a code fence must be recognized as its own line
    # before the inline-code rule gets a chance to read the whole block as one
    # very long code span.
    lines = [_speakable_line(line) for line in text.split("\n")]
    text = "\n".join(line for line in lines if line is not None)

    text = _IMAGE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _INLINE_CODE.sub(r"\1", text)

    for pattern, replacement in _EMPHASIS:
        text = pattern.sub(replacement, text)
    text = _SNAKE_CASE.sub(" ", text)
    text = _STRAY_MARKERS.sub("", text)

    text = _BLANK_LINES.sub("\n\n", text)
    text = "\n".join(_SPACES.sub(" ", line).rstrip() for line in text.split("\n"))
    return text.strip()
