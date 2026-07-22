"""Authoritative operator-local clock context for model-facing prompts and tools."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_FUTURE_RELATIVE = re.compile(
    r"\b(?:today|tonight|tomorrow|next|upcoming|this|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday)\b",
    re.IGNORECASE,
)
_CALENDAR_TIME_FIELDS = ("start", "end", "time_min", "time_max")


def operator_timezone() -> tuple[tzinfo, str]:
    """Return the configured IANA timezone when available, else the host-local zone."""
    configured = os.environ.get("TZ", "").strip()
    if configured:
        try:
            return ZoneInfo(configured), configured
        except ZoneInfoNotFoundError:
            pass
    local = datetime.now().astimezone().tzinfo
    if local is None:  # pragma: no cover - datetime supplies a local zone on supported hosts
        return UTC, "UTC"
    return local, str(local)


def clock_snapshot(
    *,
    now: datetime | None = None,
    zone: str = "local",
) -> dict[str, str]:
    """Return one internally consistent UTC or operator-local clock snapshot."""
    instant = now or datetime.now(UTC)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("clock snapshot requires a timezone-aware datetime")
    utc = instant.astimezone(UTC)
    if zone == "UTC":
        current = utc
        timezone_name = "UTC"
    elif zone == "local":
        local_zone, timezone_name = operator_timezone()
        current = utc.astimezone(local_zone)
    else:
        raise ValueError("invalid clock zone")
    return {
        "date": current.date().isoformat(),
        "iso8601": current.isoformat(),
        "timezone": timezone_name,
        "utc_iso8601": utc.isoformat().replace("+00:00", "Z"),
        "utc_offset": current.strftime("%z"),
        "weekday": current.strftime("%A"),
    }


def grounding_block(*, now: datetime | None = None) -> str:
    """Render trusted clock data plus rules that prevent model-invented dates."""
    snapshot = clock_snapshot(now=now, zone="local")
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return (
        "[CURRENT TIME trust=runtime_clock authoritative=true]\n"
        f"{encoded}\n"
        "Use this clock as the sole meaning of now, today, tomorrow, relative weekdays, and the "
        "current year. Never infer the current date or year from training data. Preserve explicit "
        "user dates exactly. Derive calendar timestamps from this block or a deterministic time-tool "
        "receipt; never guess a year. For a follow-up about a prior calendar action, reuse its stable "
        "event ID and exact timestamps from prior action context when available."
    )


def relative_calendar_year_error(
    arguments: dict[str, object],
    *,
    goals: list[str],
    now: datetime | None = None,
) -> str | None:
    """Reject stale or implausibly distant years for future-relative calendar requests.

    Absolute and historical requests remain untouched. This narrow guard catches a model copying
    an obsolete year into a calendar call after the user said, for example, "next Tuesday".
    """
    combined = "\n".join(goals)
    if _YEAR.search(combined) or _FUTURE_RELATIVE.search(combined) is None:
        return None
    current_year = int(clock_snapshot(now=now)["date"][:4])
    years: set[int] = set()
    for name in _CALENDAR_TIME_FIELDS:
        value = arguments.get(name)
        if not isinstance(value, str):
            continue
        match = re.match(r"^(\d{4})-\d{2}-\d{2}(?:$|T)", value)
        if match:
            years.add(int(match.group(1)))
    if any(year < current_year or year > current_year + 1 for year in years):
        return "relative_calendar_year_mismatch"
    return None
