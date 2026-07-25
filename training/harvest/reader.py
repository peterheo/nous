"""Opt-in session reader for live-session harvesting.

Governed by docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md §3 step 1 (consent
scope). Reads only sessions with a current durable consent grant whose IDs the
operator also names; there is deliberately no "read all sessions" path.
Imports harness read-only.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from harness.store import sessions
from harness.store.db import Database
from training.harvest.consent import ConsentSet


class HarvestConsentRequiredError(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class HarvestedTurn:
    turn_id: str
    session_id: str
    seq: int
    role: str
    content: str


def read_opt_in_sessions(
    database: Database,
    session_ids: Iterable[str],
    *,
    consents: ConsentSet,
) -> list[HarvestedTurn]:
    """Return the turns of the named opt-in sessions, in (session, seq) order.

    Both a current ledger grant and an explicitly supplied ID are required. A
    missing session raises ``sessions.SessionNotFound`` — the caller decides
    whether to skip.
    """
    out: list[HarvestedTurn] = []
    for session_id in session_ids:
        if not consents.permits(session_id):
            raise HarvestConsentRequiredError(
                f"session is not opted in for live harvest: {session_id}"
            )
        _session, turns = sessions.load_with_turns(database, session_id)
        out.extend(
            HarvestedTurn(
                turn_id=turn.turn_id,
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
