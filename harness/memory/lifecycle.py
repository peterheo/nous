"""Validity transitions for durable memory (BUILD_SPEC_PHASE8 §6.1, M31).

Assignment is rules-first: explicit dates and duration phrases in the user's
own words set the class and horizon deterministically; only the ambiguous
residue uses the resident model's one added enum field, and uncertainty
resolves to ``durable``. Expiry is a per-row status flip with its event in
one transaction — never a deletion, never a supersession.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from harness.config import LifecycleSettings
from harness.ids import utc_now
from harness.store import memories
from harness.store.db import Database

_CLASSES = ("durable", "seasonal", "volatile")
_PARTITIONS = ("personal", "work")
_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if number}

# "until 2026-08-15", "through 2026-09"
_UNTIL_ISO = re.compile(r"\b(?:until|through|thru)\s+(\d{4})-(\d{2})(?:-(\d{2}))?", re.IGNORECASE)
# "until March", "through March 2027", "until March 15", "until March 15, 2027"
_UNTIL_MONTH = re.compile(
    r"\b(?:until|through|thru)\s+(january|february|march|april|may|june|july|august|"
    r"september|october|november|december)(?:\s+(\d{1,2})(?!\d))?(?:,?\s+(\d{4}))?",
    re.IGNORECASE,
)
# "for the next 2 weeks", "for the next 10 days", "for the next 3 months"
_FOR_NEXT = re.compile(r"\bfor\s+the\s+next\s+(\d{1,3})\s+(day|week|month)s?\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ValidityAssignment:
    validity_class: str
    lifecycle_valid_until: str | None
    deterministic: bool


def _isoformat(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _end_of_day(year: int, month: int, day: int) -> datetime | None:
    try:
        return datetime(year, month, day, 23, 59, 59, tzinfo=UTC)
    except ValueError:
        return None


def _parse_explicit_date(text: str, now: datetime) -> datetime | None:
    """Return the explicit end-of-validity date stated in the text, if any."""
    match = _UNTIL_ISO.search(text)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        day = int(match.group(3)) if match.group(3) else calendar.monthrange(year, month)[1]
        return _end_of_day(year, month, day)
    match = _UNTIL_MONTH.search(text)
    if match:
        month = _MONTHS[match.group(1).lower()]
        if match.group(3) is not None:
            year = int(match.group(3))
        else:
            # A bare month means its next occurrence from now.
            year = now.year if month >= now.month else now.year + 1
        day = int(match.group(2)) if match.group(2) else calendar.monthrange(year, month)[1]
        return _end_of_day(year, month, day)
    return None


def _parse_duration(text: str, now: datetime) -> datetime | None:
    match = _FOR_NEXT.search(text)
    if match is None:
        return None
    amount, unit = int(match.group(1)), match.group(2).lower()
    days = {"day": 1, "week": 7, "month": 30}[unit] * amount
    return now + timedelta(days=days)


def _class_for_horizon(until: datetime, now: datetime, settings: LifecycleSettings) -> str:
    days = (until - now).total_seconds() / 86_400
    return "volatile" if days <= settings.volatile_horizon_days else "seasonal"


def assign_validity(
    text: str,
    *,
    settings: LifecycleSettings,
    now: datetime | None = None,
    model_class: str | None = None,
) -> ValidityAssignment:
    """Assign a validity class and horizon for one candidate's source text.

    A user-stated date always wins over the model's class and over any
    computed horizon; without one, the model's enum fills the residue, and
    an absent or invalid enum resolves to ``durable`` — a wrongly-durable
    memory costs a later review, a wrongly-volatile one silently loses a
    fact.
    """
    instant = now or datetime.now(UTC)
    stated = _parse_explicit_date(text, instant) or _parse_duration(text, instant)
    if stated is not None and stated > instant:
        return ValidityAssignment(
            validity_class=_class_for_horizon(stated, instant, settings),
            lifecycle_valid_until=_isoformat(stated),
            deterministic=True,
        )
    resolved = model_class if model_class in _CLASSES else settings.default_validity_class
    if resolved == "durable":
        return ValidityAssignment("durable", None, deterministic=False)
    horizon_days = (
        settings.volatile_horizon_days if resolved == "volatile" else settings.seasonal_horizon_days
    )
    return ValidityAssignment(
        validity_class=resolved,
        lifecycle_valid_until=_isoformat(instant + timedelta(days=horizon_days)),
        deterministic=False,
    )


def assign_partition(
    model_partition: str | None,
    *,
    session_partition: str,
    settings: LifecycleSettings,
) -> str:
    """Assign one memory's partition (BUILD_SPEC_PHASE8 §6.4, §0.3 call 2).

    Deterministic first: the operator-declared session context wins outright,
    because a partition context is only ever set by the operator surface and
    the model may not overrule it. Only a session at the configured default
    leaves room for the model's one enum field, and an absent or unknown
    value resolves to that default — a wrongly-default memory is visible and
    correctable, a wrongly-partitioned one is invisible where it belongs.
    """
    if not settings.enabled:
        return settings.partition_default
    if session_partition in _PARTITIONS and session_partition != settings.partition_default:
        return session_partition
    if model_partition in _PARTITIONS:
        return model_partition
    return settings.partition_default


def set_partition(database: Database, memory_id: str, partition: str, *, trace_id: str):
    """Operator-only partition reassignment for a misassigned memory."""
    return memories.set_partition(database, memory_id, partition, trace_id=trace_id)


def staleness_factor(validity_class: str, age_days: float, settings: LifecycleSettings) -> float:
    """Multiplicative recency factor for retrieval fusion (§6.2).

    Durable rows never decay; volatile and seasonal rows halve every
    ``staleness_halflife_days``. The factor depends only on age and class —
    trust never enters the arithmetic, so rows of equal age and class keep
    their fused order and the trust hierarchy is preserved.
    """
    if validity_class not in {"volatile", "seasonal"} or age_days <= 0:
        return 1.0
    return 0.5 ** (age_days / settings.staleness_halflife_days)


def age_days(created_at: str, now: datetime) -> float:
    created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    return max(0.0, (now - created).total_seconds() / 86_400)


def sweep(database: Database, *, trace_id: str, now: str | None = None) -> int:
    """Transition past-horizon rows ``active → stale``, one transaction each.

    Uses the existing job machinery's clock shape (ISO-8601 UTC strings) and
    flips nothing else: supersession-closed and tombstoned rows are excluded
    by the store query, and content, embeddings, and indexes are untouched.
    """
    instant = now or utc_now()
    flipped = 0
    for memory in memories.list_expiry_due(database, now=instant):
        try:
            memories.set_lifecycle_status(
                database,
                memory.memory_id,
                "stale",
                trace_id=trace_id,
                event_type="memory_expired",
                expected_status="active",
            )
        except LookupError:
            continue  # deleted or already flipped since the due query ran
        flipped += 1
    return flipped


def set_status(database: Database, memory_id: str, status: str, *, trace_id: str):
    """Operator-only lifecycle reassignment: restore, mark stale, or archive."""
    if status not in {"active", "stale", "archived"}:
        raise ValueError(f"unknown lifecycle status: {status}")
    event_type = "memory_lifecycle_restored" if status == "active" else "memory_marked_stale"
    return memories.set_lifecycle_status(
        database, memory_id, status, trace_id=trace_id, event_type=event_type
    )


def expiry_report(database: Database, *, now: str | None = None) -> dict[str, object]:
    """Shape-only expiry report: counts by class and status, plus due-soon."""
    instant = now or utc_now()
    parsed = datetime.fromisoformat(instant.replace("Z", "+00:00"))
    horizon = _isoformat(parsed + timedelta(days=30))
    counts = memories.lifecycle_counts(database, now=instant, due_horizon=horizon)
    return {
        "counts": counts["counts"],
        "due_within_30_days": counts["due_soon"],
        "as_of": instant,
    }


__all__ = [
    "ValidityAssignment",
    "age_days",
    "assign_partition",
    "assign_validity",
    "expiry_report",
    "set_partition",
    "set_status",
    "staleness_factor",
    "sweep",
]
