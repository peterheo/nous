"""Deterministic routing rules; this module never calls a model."""

from __future__ import annotations

import re
from dataclasses import dataclass

_WORD = re.compile(r"[A-Za-z0-9_.-]+")

# The closed set a chat turn may offer (BUILD_SPEC §6.1 step 2, amended
# 2026-08-09). Every member is `side_effect_level: "none"` and
# `confirmation_policy: "not_required"`, which is what makes it executable in a
# turn that has no action row to hang a disclosure on — the gateway admits an
# external call only against a dispatched task action, so an external tool
# offered here would only ever produce a denial the user reads as breakage.
#
# The model chooses among these; the router no longer guesses which one the
# sentence wanted. Adding a member is a capability decision, not a routing
# tweak: `tests/integration/test_chat_tools.py` re-proves the two policy
# properties above against the registry.
#
# `get_current_time` was removed 2026-08-16. It was the most-called tool in
# production (124 calls, p50 0.00s) and returned what the same prompt had
# already stated: `grounding_block` carries the local date, weekday, timezone
# and offset, `current_instant_block` the sub-second `iso8601`. The tool costs
# nothing; the *round* costs a generation call, and three of those are all a
# turn gets. Its one unique field, `utc_iso8601`, is derivable from the instant
# and its offset. It stays registered and stays in the task loop, where a
# timestamp has to be citable evidence and a context block is not a receipt.
#
# Measured live against the deployed model on a copy of the production
# database, three runs each, counting `tool_started` per turn:
#
#     question                  offered   removed
#     "what time is it?"        2 rounds  0 rounds
#     "…in UTC right now?"      3 rounds  3 rounds
#
# The UTC row is why the removal is free rather than a trade. Offered the
# tool, the model calls it two or three times over before answering, so that
# question already exhausted the budget; removing it changes what the wasted
# rounds are spent on, not how many there are. Every answer was correct both
# ways. Do not restore this member on the reasoning that UTC needs a receipt —
# measure the round count first, because that reasoning was tested here and
# the numbers did not support it.
CHAT_TOOLS: tuple[str, ...] = (
    "add_duration",
    "calculate",
    "file_info",
    "list_directory",
    "next_occurrence",
    "read_file",
    "search_files",
)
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


def decide(message: str) -> RouteDecision:
    """Choose retrieval and offered read-only tools from message text alone."""
    words = _WORD.findall(message)
    lowercase = [word.lower() for word in words]
    # Pure assertions feed the asynchronous extraction pipeline; retrieving
    # old memories into them adds no answer value and dominated the first
    # Gate-2 false-positive window. Questions and explicit requests retain
    # retrieval, including short noun-bearing recall probes.
    first = lowercase[0] if lowercase else ""
    use_retrieval = bool("?" in message or first in _REQUEST_OPENERS)

    # Offered on any substantive turn. The old rule — offer the two file tools
    # only when the message said "file", "folder", or looked like a path — was
    # a guess at intent that the model is better placed to make, and it read to
    # the user as "it can't tell me the time". Smalltalk still offers nothing,
    # so a greeting neither implies a capability nor pays for a decision call.
    candidates = [] if is_transient_smalltalk(message) else list(CHAT_TOOLS)

    query = message.strip()
    return RouteDecision(
        use_retrieval=use_retrieval,
        candidate_tools=candidates,
        retrieval_queries=[query] if use_retrieval and query else [],
    )
