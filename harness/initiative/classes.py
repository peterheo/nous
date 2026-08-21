"""Closed Phase 11 class registry and infrastructure-owned timing policy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time


@dataclass(frozen=True, slots=True)
class ClassContract:
    class_id: str
    description: str
    template_fields: tuple[str, ...]
    model_narrative: bool


CONTRACTS = {
    "schedule_digest": ClassContract(
        "schedule_digest", "Summary of one ratified scheduled task", ("task", "status"), True
    ),
    "goal_report": ClassContract(
        "goal_report", "Progress report for a future Phase 10 goal wake", ("task", "status"), True
    ),
    "contradiction_review": ClassContract(
        "contradiction_review",
        "Reminder that a contradiction review is available",
        ("task", "status"),
        False,
    ),
    "parked_action_reminder": ClassContract(
        "parked_action_reminder",
        "Reminder that a scheduled action is waiting",
        ("task", "action", "status"),
        False,
    ),
    "deadline_warning": ClassContract(
        "deadline_warning",
        "Warning that a bounded task is approaching its deadline",
        ("task", "deadline", "status"),
        False,
    ),
    "governance_digest": ClassContract(
        "governance_digest",
        "Periodic governance summary: posture results, crossed triggers, due reviews, open drafts",
        ("posture", "watches", "drafts"),
        # Phase 12 §0.3: the digest is the inventory, rendered deterministically.
        # A narrative field here would be model prose about governance state.
        False,
    ),
}
PRIORITIES = frozenset({"digest", "timely"})


def contract(class_id: str) -> ClassContract:
    try:
        return CONTRACTS[class_id]
    except KeyError as error:
        raise ValueError("message class is not in the closed registry") from error


def _clock(value: str) -> time:
    hour, minute = value.split(":", 1)
    return time(int(hour), int(minute))


def in_quiet_hours(now: datetime, quiet_hours: tuple[str, str]) -> bool:
    """Compare local wall-clock time; no priority or caller override exists."""
    start, end = (_clock(value) for value in quiet_hours)
    current = now.timetz().replace(tzinfo=None)
    if start < end:
        return start <= current < end
    return current >= start or current < end
