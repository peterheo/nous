"""Deterministic routing rules; this module never calls a model."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_WORD = re.compile(r"[A-Za-z0-9_.-]+")
_PATH = re.compile(r"(?:^|\s)(?:\.?\.?/|~/|[\w.-]+/[\w./-]+|[\w.-]+\.[A-Za-z0-9]{1,12})(?:\s|$)")
_NON_NOUNS = {
    "a",
    "an",
    "and",
    "are",
    "can",
    "continue",
    "do",
    "hello",
    "hey",
    "hi",
    "how",
    "i",
    "is",
    "it",
    "okay",
    "please",
    "thanks",
    "that",
    "the",
    "there",
    "this",
    "to",
    "what",
    "you",
}


@dataclass(frozen=True, slots=True)
class RouteDecision:
    use_retrieval: bool
    candidate_tools: list[str]
    retrieval_queries: list[str]


def decide(message: str, session: Any) -> RouteDecision:  # noqa: ARG001 - reserved for rules
    """Choose retrieval and offered read-only tools from message text alone."""
    words = _WORD.findall(message)
    lowercase = [word.lower() for word in words]
    has_noun = any(word not in _NON_NOUNS and word.isalpha() for word in lowercase)
    use_retrieval = len(words) >= 4 or has_noun

    mentions_files = bool(_PATH.search(message)) or any(
        term in lowercase for term in ("file", "files", "folder", "directory", "path")
    )
    candidates: list[str] = []
    if mentions_files:
        search_intent = any(term in lowercase for term in ("find", "grep", "locate", "search"))
        read_intent = any(term in lowercase for term in ("cat", "open", "read", "show"))
        if read_intent:
            candidates.append("read_file")
        if search_intent:
            candidates.append("search_files")
        if not read_intent and not search_intent:
            candidates.extend(["read_file", "search_files"])

    query = message.strip()
    return RouteDecision(
        use_retrieval=use_retrieval,
        candidate_tools=candidates,
        retrieval_queries=[query] if use_retrieval and query else [],
    )
