# M14 Implementation: Verifiable External Tools

## Purpose

M14 activates the ratified production surface: `web_search`, `web_fetch`, and `create_reminder`.
Requests are declared by handlers but executed only by the gateway, so provider code cannot bypass
egress policy or access credentials directly.

## Implementation

- `ExternalRequest` is the narrow handler-to-gateway contract for method, URL, headers, parameters,
  and JSON body.
- `web_search` and `web_fetch` are read-only verifiable tools whose capped response is their receipt.
  Fetched content remains inside the existing untrusted observation envelope.
- `create_reminder` is always-confirmed, sends a durable idempotency key, and verifies by that key.
- Failed or interrupted verifiable mutations reconcile before any retry. Provider `processing` state
  parks the pending action in `waiting_for_external_condition`; worker polling uses queued jobs with
  `run_after`, never a busy loop.
- Startup recovery recognizes registry receipt class. A pending verifiable external action remains
  pending and is queued for reconciliation rather than failed into a new attempt.
- Reminder intent is goal-scoped before planning, while all external steps still inherit the Phase 3
  deterministic/observational precondition rule through `side_effect_level != "none"`.

## Production Registration

External tools register only when at least one exact host is configured. The first configured host is
the search/reminder provider endpoint; `web_fetch` may use any exact configured host. With the shipped
empty allowlist, no network capability is registered and all egress remains disabled.
