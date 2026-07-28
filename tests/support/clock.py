"""A controllable clock. Never make a test wait in real time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


class FakeClock:
    """A clock a test can move forwards or backwards.

    ``set`` deliberately permits going backwards: NTP corrections, VM
    resumes, and manual clock changes are real scheduler hazards, so the
    ability to reproduce them is the point of this class.
    """

    def __init__(self, start: datetime | str = "2026-01-01T00:00:00Z") -> None:
        self._now = parse(start)
        self.reads = 0

    def now(self) -> datetime:
        self.reads += 1
        return self._now

    def iso(self) -> str:
        return self._now.isoformat().replace("+00:00", "Z")

    def advance(self, **delta: float) -> datetime:
        self._now += timedelta(**delta)
        return self._now

    def set(self, moment: datetime | str) -> datetime:
        self._now = parse(moment)
        return self._now


def parse(moment: datetime | str) -> datetime:
    """Parse an ISO-8601 instant, defaulting to UTC."""
    if isinstance(moment, datetime):
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return datetime.fromisoformat(moment.replace("Z", "+00:00"))


utc = parse
