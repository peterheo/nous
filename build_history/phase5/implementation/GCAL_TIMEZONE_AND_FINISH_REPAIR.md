# Google Calendar Timezone and Finish Repair

## Problem

A live request for “tomorrow at 5pm” created an event at 17:00 UTC, displayed by Google as 1pm
Eastern. The `get_current_time(zone=local)` receipt proved the Python slim container was using UTC.
After the event was successfully created and reconciled, the model's concise final confirmation began
with “Created”; the short meta-summary guard rejected that valid side-effect answer three times and
exhausted `max_consecutive_failures`.

## Implementation

- The personal Compose deployment now sets `TZ=America/New_York`, matching the operator's timezone.
  Time tools remain timezone-aware and retain the explicit UTC option.
- `created` was removed from the short retrospective-result denylist. A concise confirmation such as
  “Created your calendar event for Tuesday, July 21 at 5:00 PM” is a valid user-facing result for a
  completed side effect. Other meta openings (`provided`, `completed`, `prepared`, and so on) retain
  the established repair behavior.

No calendar authority, confirmation, recurrence, duration, or external-write policy changed.
