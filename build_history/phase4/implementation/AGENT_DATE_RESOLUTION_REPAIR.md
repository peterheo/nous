# Agent Date Resolution Repair

## Purpose

Repair live task `task_367c5437` (“set a reminder for my appointment with Dr. Moon for next
Friday at 2pm”), which failed at `max_consecutive_failures` without ever reaching the reminder
step. This is corrective work after M16, not M17 or Phase 4 Part II.

## Root Cause

The durable record shows two independent defects:

1. **Fatal:** the final three decisions were rejected with `result_only_allowed_for_finish`.
   The decision schema advertises `result` (required for finish), so the model echoed it on
   interim decisions; the strict validator rejected both the initial attempt and the single
   repair the same way until the consecutive-failure budget was spent.
2. **Latent:** the plan was already wrong. `get_current_time` returned no weekday, so the model
   guessed “+5 days” from Friday July 17 and landed on Wednesday July 22; it then spent nine
   `add_duration` calls trying to sculpt 2:00 PM by offsets and could never zero the inherited
   `.989524` microseconds — offset-only arithmetic cannot reach an exact wall-clock time.

## Implementation

- `validate_decision_document` drops a stray `result` from non-finish decisions instead of
  rejecting it, and normalizes finish to exactly `{decision, result}` while discarding stray
  interim fields. The data boundary is unchanged: only finish’s validated `result` is persisted.
  The schema description now states the field is finish-only.
- `get_current_time` and `add_duration` outputs gain `weekday` (English day name), and their
  descriptions name the new receipt path.
- New read-only `next_occurrence(timestamp, time, weekday?)` resolves the first instant strictly
  after a timezone-aware timestamp that lands on a 24-hour wall-clock time and optional weekday,
  zeroing sub-second fields and preserving the input UTC offset. Its description sends
  “next Friday at 2pm”-style requests here and away from chained `add_duration` offsets.

## Boundaries

No new dependency, no tool authority change (`next_occurrence` is read-only and auto-offered
like the other local read tools), no confirmation or egress change. The failed tasks made no
external call, so there is nothing to reconcile. The registered tool list is part of the
planning prompt and decision schema, so live evidence for the current capability surface begins
after the service restart that loads this change.
