"""Pure parser for the bounded five-field Phase 6 cron subset."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))


def _field(source: str, minimum: int, maximum: int) -> tuple[frozenset[int], bool]:
    if not source or any(character.isspace() for character in source):
        raise ValueError("invalid cron field")
    values: set[int] = set()
    wildcard = source == "*"
    for item in source.split(","):
        base, separator, step_text = item.partition("/")
        if separator:
            if not step_text.isdigit() or int(step_text) <= 0 or "/" in step_text:
                raise ValueError("invalid cron step")
            step = int(step_text)
            if base == "*":
                start = minimum
            elif base.isdigit():
                start = int(base)
                if not minimum <= start <= maximum:
                    raise ValueError("cron value out of range")
            else:
                raise ValueError("invalid cron step base")
            values.update(range(start, maximum + 1, step))
        else:
            if base == "*":
                values.update(range(minimum, maximum + 1))
                continue
            if not base.isdigit():
                raise ValueError("invalid cron value")
            value = int(base)
            if not minimum <= value <= maximum:
                raise ValueError("cron value out of range")
            values.add(value)
    if not values:
        raise ValueError("empty cron field")
    return frozenset(values), wildcard


@dataclass(frozen=True, slots=True)
class CronExpression:
    source: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    day_of_month_wildcard: bool
    day_of_week_wildcard: bool

    @classmethod
    def parse(cls, source: str) -> CronExpression:
        parts = source.split()
        if len(parts) != 5:
            raise ValueError("cron expression must contain exactly five fields")
        parsed = [_field(part, *bounds) for part, bounds in zip(parts, _BOUNDS, strict=True)]
        return cls(
            source=" ".join(parts),
            minutes=parsed[0][0],
            hours=parsed[1][0],
            days_of_month=parsed[2][0],
            months=parsed[3][0],
            days_of_week=parsed[4][0],
            day_of_month_wildcard=parsed[2][1],
            day_of_week_wildcard=parsed[4][1],
        )

    def matches(self, candidate: datetime) -> bool:
        if candidate.tzinfo is None:
            raise ValueError("cron candidates must be timezone-aware")
        value = candidate.astimezone(UTC)
        cron_weekday = (value.weekday() + 1) % 7
        dom_match = value.day in self.days_of_month
        dow_match = cron_weekday in self.days_of_week
        if self.day_of_month_wildcard:
            day_match = dow_match
        elif self.day_of_week_wildcard:
            day_match = dom_match
        else:
            day_match = dom_match or dow_match
        return (
            value.minute in self.minutes
            and value.hour in self.hours
            and value.month in self.months
            and day_match
        )

    def next_fire_at(self, after: datetime) -> datetime:
        if after.tzinfo is None:
            raise ValueError("cron timestamps must be timezone-aware")
        candidate = after.astimezone(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = candidate + timedelta(days=366 * 5)
        while candidate <= limit:
            if self.matches(candidate):
                return candidate
            candidate += timedelta(minutes=1)
        raise ValueError("cron expression has no fire time within five years")


def expand_placeholders(goal_template: str, scheduled_fire_at: datetime) -> str:
    """Expand only the two operator-ratified placeholders from scheduled time."""
    if scheduled_fire_at.tzinfo is None:
        raise ValueError("scheduled fire timestamp must be timezone-aware")
    scheduled_date = scheduled_fire_at.astimezone(UTC).date()
    return goal_template.replace("{date}", scheduled_date.isoformat()).replace(
        "{yesterday}", (scheduled_date - timedelta(days=1)).isoformat()
    )
