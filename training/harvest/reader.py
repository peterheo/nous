"""Opt-in session reader for live-session harvesting.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md §3 step 1 (consent
scope). Reads only sessions the operator has EXPLICITLY opted in by passing
their IDs; there is deliberately no "read all sessions" path, so a session can
never be harvested without being named. Imports harness read-only.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from harness.store import sessions
from harness.store.db import Database


@dataclass(frozen=True, slots=True)
class HarvestedTurn:
    session_id: str
    seq: int
    role: str
    content: str


def read_opt_in_sessions(
    database: Database, session_ids: Iterable[str]
) -> list[HarvestedTurn]:
    """Return the turns of the named opt-in sessions, in (session, seq) order.

    Consent is by construction: only ``session_ids`` are read. A missing session
    raises ``sessions.SessionNotFound`` — the caller decides whether to skip.
    """
    out: list[HarvestedTurn] = []
    for session_id in session_ids:
        _session, turns = sessions.load_with_turns(database, session_id)
        out.extend(
            HarvestedTurn(
                session_id=turn.session_id,
                seq=turn.seq,
                role=turn.role,
                content=turn.content,
            )
            for turn in turns
        )
    return out


def user_turns(harvested: Iterable[HarvestedTurn]) -> list[HarvestedTurn]:
    """Only the trusted user turns — the sole authoritative source for harvest."""
    return [turn for turn in harvested if turn.role == "user"]
