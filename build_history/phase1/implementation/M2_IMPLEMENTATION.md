# M2 Implementation: Chat API, Context Assembly, and LLM Client

*Backfilled 2026-07-19 from the M2 commit, `DECISIONS.md` §M2, and
`PROGRESS.md`, closing the one missing per-milestone record found in the
2026-07-19 build_history audit.*

## Purpose

M2 put the durable core behind an HTTP surface: the OpenAI-compatible LLM
client with schema-constrained structured output, verbatim §6.2 context
assembly, and `POST /chat` committing through the M1 turn contract.

## Implementation

- `harness/llm/client.py` with `chat` and `chat_structured`
  (`response_format json_schema`, never JSON-from-free-text), plus
  `llm/fake.py` for the offline suite; embeddings deferred to their
  milestone.
- The FastAPI app behind a `create_app` factory and a lazy ASGI wrapper, so
  importing the module has no side effects; consequence recorded in
  DECISIONS: a bad config fails closed at first request (500s, nothing
  served unauthenticated) rather than at process start.
- `POST /chat` assembles the verbatim §6.2 system prompt with prior turns,
  calls the model, commits both turns atomically via the M1 contract, and
  returns `{session_id, turn_id, response, trace_id}`; storage failures map
  to 500 with the trace_id and commit nothing.
- The §6.1 structured-output failure contract (one retry, then plain-chat
  fallback with an `invalid_control_output` event) implemented in
  `generate_response` ahead of its M3 wiring — no M2 route requests control
  output because the router and gateway arrive in M3.
- Bearer auth enforced on every route (including `/health`) whenever the
  host is not 127.0.0.1, compared with `hmac.compare_digest`; a
  non-localhost bind with an empty token is refused.

## Recorded interpretations (DECISIONS §M2)

The spec names no database path — production uses `harness.db` in the
working directory, tests inject temp paths through the factory. Unknown
`session_id` → 404 (spec silent on the status). Empty messages are
accepted and committed; the CLI treats an empty line as quit.

## Definition of Done

Thirteen acceptance tests: round trip, context assembly, failure paths,
auth, and fake-provider behavior; verified end-to-end against a stub
OpenAI-compatible server through uvicorn and the CLI
(`M2_VERIFICATION.md`).
