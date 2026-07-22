# Agent Temporal Grounding Repair

- **Date:** 2026-07-21
- **Trigger:** Calendar correction task `task_534f353a` searched July 28 in **2025** even though the
  original request had resolved “next Tuesday” to July 28, 2026.
- **Verdict:** repaired, deployed, and deterministically verified live. The end-to-end generation
  smoke was inconclusive because the configured model provider timed out before its first decision.

## Root cause

Agent prompts had no authoritative current date, weekday, year, or timezone. The model could call
`get_current_time`, but that was optional, and a follow-up task received only prior task goals and
final text. It did not receive the successful prior Calendar action's stable event ID, arguments, or
receipt. In the incident, the correction therefore invented a 2025 search window and found no event.

## Repair

1. Every chat, planning call, and agent decision now carries a trusted runtime-clock block with
   operator-local and UTC time, local date/weekday, UTC offset, and IANA timezone.
2. The prompt contract forbids deriving the current year from model training and directs Calendar
   calls to use clock/tool receipts.
3. Same-session follow-ups receive bounded, explicitly untrusted records for successful prior tool
   actions. Calendar event IDs and exact timestamps therefore survive into correction tasks.
4. Future-relative Calendar calls without a user-supplied absolute year are denied when their
   arguments use a year before the current year or after the next year. This rejects the exact 2025
   incident while leaving explicit historical requests untouched.
5. `next_occurrence` accepts an IANA timezone and preserves wall-clock time across DST transitions.

## Offline verification

- Focused temporal, prompt, prior-action, agent, and evidence-path regressions: **15 passed**.
- Ruff lint and formatting on all touched Python files: **passed**.
- Regression cases include the exact 2025/2026 stale-year arguments, local-date rollover relative
  to UTC, durable reuse of event ID `00539c42d551787dec63ae664c3ce854`, and the November 2026
  America/New_York DST transition.

## Live verification

- Rebuilt and restarted the `nous` container with the repair.
- Deployed runtime clock returned Tuesday, `2026-07-21`, timezone `America/New_York`, offset
  `-04:00`.
- Deployed `next_occurrence` resolved Tuesday `2026-07-21T20:49:24-04:00` plus the requested
  Tuesday wall time to `2026-07-28T16:45:00-04:00`.
- Deployed stale-year guard returned `relative_calendar_year_mismatch` for the incident's
  `2025-07-28`–`2025-07-29` range under a “next Tuesday” goal.
- The final read-only agent task `task_0b440960` produced a valid two-tool temporal plan, but its
  first decision job exhausted two attempts while the configured model provider was unresponsive.
  It made zero tool calls and zero external calls and was cancelled cleanly. This is a provider/job
  retry issue, not a date-resolution result; no Calendar data was changed.
