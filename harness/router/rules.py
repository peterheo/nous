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
_REQUEST_OPENERS = {
    "can",
    "could",
    "do",
    "does",
    "find",
    "give",
    "help",
    "how",
    "plan",
    "please",
    "read",
    "recall",
    "recommend",
    "remind",
    "set",
    "search",
    "show",
    "should",
    "tell",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "would",
}


@dataclass(frozen=True, slots=True)
class RouteDecision:
    use_retrieval: bool
    candidate_tools: list[str]
    retrieval_queries: list[str]


def is_transient_smalltalk(message: str) -> bool:
    """Return the extraction prefilter independently of retrieval intent."""
    words = [word.lower() for word in _WORD.findall(message)]
    has_noun = any(word not in _NON_NOUNS and word.isalpha() for word in words)
    return len(words) < 4 and not has_noun


def decide(message: str, session: Any) -> RouteDecision:  # noqa: ARG001 - reserved for rules
    """Choose retrieval and offered read-only tools from message text alone."""
    words = _WORD.findall(message)
    lowercase = [word.lower() for word in words]
    # Pure assertions feed the asynchronous extraction pipeline; retrieving
    # old memories into them adds no answer value and dominated the first
    # Gate-2 false-positive window. Questions and explicit requests retain
    # retrieval, including short noun-bearing recall probes.
    first = lowercase[0] if lowercase else ""
    use_retrieval = bool("?" in message or first in _REQUEST_OPENERS)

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
