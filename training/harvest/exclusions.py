"""Append-only harvest exclusions and deletion-event synchronization."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from harness.ids import utc_now
from harness.store import events
from harness.store.db import Database

IDENTIFIER_FIELDS = ("session_id", "memory_id", "event_id")
DEFAULT_EXCLUSIONS_PATH = Path(__file__).with_name("exclusions.jsonl")


@dataclass(frozen=True, slots=True)
class ExclusionSet:
    session_ids: frozenset[str] = frozenset()
    memory_ids: frozenset[str] = frozenset()
    event_ids: frozenset[str] = frozenset()

    @property
    def all_ids(self) -> frozenset[str]:
        return self.session_ids | self.memory_ids | self.event_ids

    def contains_any(self, values: object) -> bool:
        """Return true if any excluded opaque id occurs anywhere in ``values``."""
        if isinstance(values, str):
            return any(identifier in values for identifier in self.all_ids)
        if isinstance(values, dict):
            return any(self.contains_any(value) for value in values.values())
        if isinstance(values, (list, tuple, set, frozenset)):
            return any(self.contains_any(value) for value in values)
        return False


def load_exclusions(path: str | Path) -> ExclusionSet:
    source = Path(path)
    values: dict[str, set[str]] = {field: set() for field in IDENTIFIER_FIELDS}
    if not source.exists():
        return ExclusionSet()
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError(f"{source}:{number}: exclusion must be an object")
        unexpected = set(record) - {*IDENTIFIER_FIELDS, "reason", "excluded_at"}
        if unexpected:
            raise ValueError(f"{source}:{number}: unexpected exclusion fields {unexpected}")
        if not isinstance(record.get("reason"), str) or not isinstance(
            record.get("excluded_at"), str
        ):
            raise ValueError(f"{source}:{number}: reason and excluded_at are required")
        present = 0
        for field in IDENTIFIER_FIELDS:
            value = record.get(field)
            if value is not None:
                if not isinstance(value, str) or not value:
                    raise ValueError(f"{source}:{number}: invalid {field}")
                values[field].add(value)
                present += 1
        if present == 0:
            raise ValueError(f"{source}:{number}: exclusion has no opaque id")
    return ExclusionSet(
        session_ids=frozenset(values["session_id"]),
        memory_ids=frozenset(values["memory_id"]),
        event_ids=frozenset(values["event_id"]),
    )


def append_exclusion(
    path: str | Path,
    *,
    reason: str,
    session_id: str | None = None,
    memory_id: str | None = None,
    event_id: str | None = None,
    excluded_at: str | None = None,
) -> bool:
    """Append one id-only record. Returns false when all supplied ids exist."""
    identifiers = {
        key: value
        for key, value in (
            ("session_id", session_id),
            ("memory_id", memory_id),
            ("event_id", event_id),
        )
        if value is not None
    }
    if not identifiers or any(not value for value in identifiers.values()):
        raise ValueError("at least one non-empty opaque id is required")
    if not reason.strip():
        raise ValueError("reason is required")
    target = Path(path)
    current = load_exclusions(target)
    existing = {
        "session_id": current.session_ids,
        "memory_id": current.memory_ids,
        "event_id": current.event_ids,
    }
    if all(value in existing[field] for field, value in identifiers.items()):
        return False
    record = {
        **identifiers,
        "reason": reason.strip(),
        "excluded_at": excluded_at or utc_now(),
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


def sync_memory_deletions(database: Database, path: str | Path) -> int:
    """Import the existing store's deletion events without retaining payload text."""
    appended = 0
    for event in events.list_events(database):
        if event.type != "memory_deleted":
            continue
        memory_id = event.payload.get("memory_id")
        if not isinstance(memory_id, str) or not memory_id:
            continue
        appended += append_exclusion(
            path,
            memory_id=memory_id,
            event_id=event.event_id,
            reason="memory_deleted",
            excluded_at=event.created_at,
        )
    return appended
