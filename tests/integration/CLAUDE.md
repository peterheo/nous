# CLAUDE.md — `tests/integration/`

Real ASGI app, real temporary SQLite, real router, context assembler, gateway,
and worker. Only the model and the network are faked.

This layer proves components are **wired together correctly**. If a test here
would pass with the gateway stubbed out, it belongs in `unit/`.

## Invariants

1. **A valid request creates exactly one task.** An invalid request, an auth
   failure, or a rejected body creates no persistent state at all.
2. **The same idempotency key does not duplicate work.**
3. **Task origination is a closed surface.** Not model output, not a tool
   observation, not retrieved memory, not an MCP description.
4. **The agent loop is a state machine with bounded termination.** Every budget
   — steps, tool calls, wall clock, consecutive failures, plan revisions —
   terminates the task in a legal state with a recorded reason.
5. **The loop never invents a tool result.** An unknown tool, a denied call, or
   a malformed decision produces a recorded denial and a strike.
6. **A memory correction flows end to end**: statement → extraction → old fact
   superseded → retrieval returns only the new one. Trust multiplies the fused
   score rather than breaking ties under it, so an ingested row outranks a
   human one only by matching both arms; `max_injected_external` bounds
   crowd-out without leaving a slot empty that a deferred row could fill.
7. **An admitted parallel tool batch preserves declared order in its
   receipts**, spends one agent step plus the actual tool calls, and denies the
   whole batch if any member is ineligible.
8. **Phase 9 evidence is operator-only and grants nothing by itself.** A tool
   execution context cannot read the ledger or record a correction; an
   eligibility response carries hashes and counts, never argument values.
9. **A verified external mutation's receipt separates what the tool returned
   from what the verifier observed.** `output` holds the tool's own payload at
   the depth the planner is taught; `reconciliation` holds the evidence,
   scrubbed and capped like any other observation. A verdict that could not
   observe the effect withholds the payload; an unresolved verification writes
   no receipt at all; pre-2026-07-28 receipts still project into memory.
10. **Retrieved memory is recomputed whenever it could have changed, and not
    otherwise.** A task's goal is immutable, so its retrieval is reused across
    iterations; any memory-row change — write, supersession, tombstone, expiry,
    pin, partition edit — forces a fresh one, and a degraded retrieval is never
    reused. Reuse is invisible in context and visible in the audit.
11. **Initiative management is operator-only and dormant means inert.**
12. **Bearer enforcement follows configuration, not the bind address, and
    `"auto"` changes nothing.** `require_bearer = "always"` requires a token on
    every route from every caller, including loopback.
13. **A budget is spent on progress, not on repetition.** A plan revision
    reproducing the plan it replaces is refused at commit with a repair prompt
    naming what to change; `max_plan_revisions` counts repairs attempted, never
    plans re-committed unchanged; refusing one still terminates the task with a
    recorded reason.
14. **Session discovery is read-only and losing a write race is clean.** `GET
    /sessions` returns the listing shape within one partition and caps its
    page; two clients writing one session produce one committed transcript and
    one 409.
15. **The TTS boundary speaks what a reader sees.** `/voice/speak` hands the
    engine text with no formatting markers, refuses marker-only text before any
    engine call, and reads its character cap against the body the client sent.
    The normalizer itself is `unit/` invariant 15.
16. **A completion criterion resolves `latest` against every member of the
    batch that just ran, and a failed retry never inherits an earlier
    success.**
17. **`GET /overview` counts; it never returns rows.**

## What to test

**Request flow** — one happy path proving task, event, and queued job exist;
then the state-free rejections (missing/invalid bearer, oversized payload,
unsupported content type, malformed id, unknown task type), asserting *no rows
written*.

**Agent flow** — the loop as a state machine driven by scripted fake-model
decisions: the happy path, then repeated identical action, max steps, tool
budget, wall-clock deadline, consecutive failures, malformed decision, unknown
tool, cancellation mid-wait.

**Memory flow** — the §8 worked example end to end through the real extraction
path and retriever. Deterministic retrieval filters belong here: expired,
tombstoned, superseded, trust filtering, provenance labels, duplicate merging,
no-match. Ranking *quality* is `evals/`; which tier may displace which is
admission, and belongs here.

**Tool flow** — the gateway is invoked on the real path and its verdict
honored, including `call_tools` fan-out: handler overlap, declared-order
receipts, pre-dispatch denial of an unsafe member.

## What not to test

- The gateway contract matrix (`unit/`); here, prove it is wired in.
- Store transaction atomicity (`store/`).
- Crash and restart (`crash/`).
- Every HTTP status code the framework produces on its own.
- Both an HTTP-level and a service-level version of the same flow.
- Long scripted agent runs where a three-step script proves the same
  transition.
- Code-confinement *rules* — those are `security/`; here, wiring only.

## Budget

**~150 test functions, measured per file:** request flow 17, agent grounding 5,
agent happy path 4, agent resumption 32, agent termination 5, api error
mapping 4, chat origination 9, chat stream 5, chat tools 15, code flow 12,
code snapshot 10, criteria evaluation 2, feedback flow 4, gmail observation
flow 1, memory flow 15, reconciliation flow 9, tool flow 5, voice boundary 3,
worker agent dispatch 1. The snapshot set runs against real git, because git
is a deployment dependency of Phase 13.

Agent resumption raised 27 -> 32 (2026-09-23): the F1 evidence-path repair,
its envelope-sibling follow-up, the two F2 audit-only events, and their
secret-redaction case all belong to plan production and revision, which
`test_agent_resumption.py` already owns end to end; see its module
docstring.

Fake: the model (`harness/llm/fake.py`, scripted sequences), providers, the
network, and time. Everything else is real, including the database.
