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
# `get_current_time` looks redundant and is not. It is the most-called tool in
# production (124 calls, p50 0.00s) and returns what the same prompt already
# states — `grounding_block` has the local date, weekday, timezone and offset,
# `current_instant_block` the sub-second `iso8601` — so it was removed from
# this set on 2026-08-16 and restored the same day when the removal was
# measured properly. Same production database snapshot, three runs each:
#
#     "what time is it?"     offered              removed
#     tool calls             1                    0
#     tasks originated       0                    1
#     latency                4.0–5.5s             13.7–16.7s
#
# Without a clock it can call, the model reaches for `start_task` and answers a
# time question by originating a durable task: three times the latency, a
# worker slot, and one of the session's originations spent. Reading the clock
# is the cheapest thing the turn can do; not being able to is expensive.
#
# The first measurement of this counted `tool_started` only, reported "0 rounds"
# for the removed case, and so scored a task origination as free. Count what
# the turn costs, not what it calls.
CHAT_TOOLS: tuple[str, ...] = (
    "add_duration",
    "calculate",
    "file_info",
    "get_current_time",
    "grep_files",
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
