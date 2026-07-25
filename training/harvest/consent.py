"""Durable, default-off consent ledger for live-session harvesting."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from harness.ids import utc_now

DEFAULT_CONSENTS_PATH = Path(__file__).with_name("consents.jsonl")


@dataclass(frozen=True, slots=True)
class ConsentSet:
    """The current consent state reconstructed from the append-only ledger."""

    session_ids: frozenset[str] = frozenset()

    def permits(self, session_id: str) -> bool:
        return session_id in self.session_ids


def load_consents(path: str | Path) -> ConsentSet:
    """Load last-write-wins consent state; an absent ledger opts everything out."""
    source = Path(path)
    if not source.exists():
        return ConsentSet()
    states: dict[str, bool] = {}
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict) or set(record) != {
            "session_id",
            "opted_in",
            "changed_at",
        }:
            raise ValueError(f"{source}:{number}: invalid consent record")
        session_id = record["session_id"]
        opted_in = record["opted_in"]
        changed_at = record["changed_at"]
        if (
            not isinstance(session_id, str)
            or not session_id
            or not isinstance(opted_in, bool)
            or not isinstance(changed_at, str)
            or not changed_at
        ):
            raise ValueError(f"{source}:{number}: invalid consent values")
        states[session_id] = opted_in
    return ConsentSet(
        session_ids=frozenset(session_id for session_id, opted_in in states.items() if opted_in)
    )


def set_consent(
    path: str | Path,
    *,
    session_id: str,
    opted_in: bool,
    changed_at: str | None = None,
) -> bool:
    """Append a consent transition, returning false when state is unchanged."""
    if not session_id:
        raise ValueError("session_id is required")
    target = Path(path)
    current = load_consents(target).permits(session_id)
    if current is opted_in:
        return False
    record = {
        "session_id": session_id,
        "opted_in": opted_in,
        "changed_at": changed_at or utc_now(),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        os.write(
            descriptor,
            (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode(),
        )
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return True
