# M2 Verification — LLM client + minimal chat

- **Verified:** 2026-07-11
- **Commit verified:** `2862a9f M2: LLM client and minimal chat`
- **Suite state at verification:** 20 passed (7 M1 + 13 M2); `ruff check` and `ruff format --check` clean
- **Verdict:** complete and correct; no revisions required

## Method

Line-by-line review of all four deliverables (`harness/llm/client.py`,
`harness/llm/fake.py`, `harness/api/app.py`, `harness/cli/chat.py`) and the
acceptance tests (`tests/m2/test_chat.py`), checked against BUILD_SPEC §6.1,
§6.2, §7, and the M2 milestone criteria. The §6.2 system prompt was compared
byte-for-byte against the spec text; the test reproduces it inline so any
drift fails the suite.

## Acceptance criteria (BUILD_SPEC §8, M2)

| Criterion | Evidence |
|---|---|
| `/chat` round-trips through the fake, commits turns, returns trace_id | `test_chat_round_trip_commits_turns_and_returns_trace_id` — asserts both turns persisted, session counters, `turn_committed` event carrying the trace_id, and the enqueued `extract` job |
| Structured-output failure falls back to plain chat and logs the event | `test_structured_failure_retries_once_then_falls_back_to_plain_chat` — one retry with the same schema, exactly one plain-chat fallback, one `invalid_control_output` event with correct trace/session |
| Bearer token enforced when host ≠ 127.0.0.1 | `test_bearer_token_enforced_when_host_is_not_localhost` (401 missing/wrong, 200 correct), `test_non_localhost_host_with_empty_token_refuses_to_start`, `test_localhost_requires_no_token` |

## Additional checks

- Structured output requested exclusively via `response_format json_schema`
  (`client.py`); the JSON parse is of the grammar-constrained message
  content, not extraction from free text.
- Bearer comparison uses `hmac.compare_digest`.
- Storage failure maps to 500 with trace_id and commits nothing
  (`test_storage_failure_returns_500_with_trace_id_and_commits_nothing`).
- Context assembly order for M2 scope (system prompt + prior turns + current
  request) verified against the fake's recorded calls.
- PROGRESS.md paragraph present; DECISIONS.md records the M2 deviations
  (no-control-route note, `harness.db` path choice, lazy ASGI trade-off,
  404 for unknown session); commit message follows the milestone convention.

## Findings (non-blocking, accepted)

1. `tests/m2/test_chat.py:133` runs a raw `SELECT COUNT(*) FROM turns` —
   technically outside the "all SQL through `harness/store/`" rule, but it
   is a test assertion, not application code.
2. The lazy ASGI wrapper means an unsafe non-localhost/empty-token
   configuration is rejected on first request rather than at process
   startup. It fails closed (nothing is ever served unauthenticated) and
   DECISIONS.md documents the trade-off.

## Revisions made during verification

None.
