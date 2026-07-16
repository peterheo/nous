# M14 Verification — Verifiable External Tools

- **Verified:** 2026-07-16
- **Milestone cases:** `pytest -q tests/m14` → 6 passed
- **Verdict:** complete

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Ratified production list only | registry equals `web_search`, `web_fetch`, `create_reminder` |
| Disclosure before confirmation | reminder action and external-call row commit together |
| Argument and disclosure binding | confirmation event carries both durable hashes |
| No retry before reconciliation | startup fixture performs only provider GET, never a second POST |
| Startup recovery is class-aware | pending reminder stays pending and enters external wait state |
| Provider delay parks safely | `processing` verdict retains action and wait state |
| Untrusted bounded fetch | hostile response is capped and returned only as a tool observation |

The startup crash case observes an already-created reminder through its idempotency key and completes
the original action without a second mutation request.
