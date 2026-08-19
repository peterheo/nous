# CLAUDE.md — `tests/integration/`

Real ASGI application, real temporary SQLite, real router, real context
assembler, real gateway, real worker. Only the model and the network are
faked.

This layer proves components are **wired together correctly**. It does not
re-prove what `unit/` and `store/` already established. If a test here would
pass with the gateway stubbed out, it belongs in `unit/`.

## Invariants

1. **A valid request creates exactly one task.** An invalid request, an
   authentication failure, or a rejected body creates no persistent state at
   all — not a partial row, not an orphan event.
2. **The same idempotency key does not duplicate work.**
3. **Task origination is a closed surface.** No other subsystem — not model
   output, not a tool observation, not retrieved memory, not an MCP
   description — can originate a task.
4. **The agent loop is a state machine with bounded termination.** Every
   budget — steps, tool calls, wall clock, consecutive failures, plan
   revisions — terminates the task in a legal state with a recorded reason.
5. **The loop never invents a tool result.** An unknown tool, a denied call,
   or a malformed decision produces a recorded denial and a strike, not a
   fabricated observation.
6. **A memory correction flows end to end**: statement → extraction → the
   old fact superseded → retrieval returns only the new one. And what the
   operator said cannot be displaced by what Nous merely read: trust
   multiplies the fused score rather than breaking ties under it, so an
   ingested row outranks a human one only by matching both arms, and
   `max_injected_external` bounds crowd-out without ever leaving a slot empty
   that a deferred row could fill.
7. **An admitted parallel tool batch preserves declared order in its
   receipts**, spends one agent step plus the actual tool calls, and denies
   the whole batch if any member is ineligible.
8. **Phase 9 evidence is operator-only and grants nothing by itself.** A tool
   execution context cannot read the ledger or record a correction; an
   eligibility response carries hashes and counts, never argument values, and
   creates no standing-grant row.
9. **A verified external mutation's receipt separates what the tool returned
   from what the verifier observed.** `output` holds the tool's own payload at
   the depth the planner is taught, whatever the tool's confirmation policy;
   `reconciliation` holds the evidence, scrubbed and capped like any other
   observation because it is equally durable. A verdict that could not observe
   the effect withholds the payload, an unresolved verification writes no
   receipt at all, and receipts written before 2026-07-28 still project into
   memory.

10. **Retrieved memory is recomputed whenever it could have changed, and not
    otherwise.** A task's goal is immutable, so its retrieval is reused across
    iterations; any change to the memory rows — a write, supersession,
    tombstone, expiry, pin, or partition edit — forces a fresh one, and a
    degraded retrieval is never reused. Reuse is invisible in what reaches
    context and visible in the audit.
11. **Initiative management is operator-only and dormant means inert.** A
    tool-execution context cannot inspect or mutate classes, mute state, or
    inbox rows; class ratification grants no delivery while the feature switch
    is off.
12. **Bearer enforcement follows configuration, not the bind address, and
    `"auto"` changes nothing.** `require_bearer = "always"` requires a token
    on every route from every caller, including loopback — the bind address
    stopped describing reachability once a proxy could reach it. The shipped
    default leaves a localhost deploy byte-identical to what it was.
13. **A budget is spent on progress, not on repetition.** A plan revision that
    reproduces the plan it replaces — same steps, same tools, same completion
    criteria, same order — is refused at commit with a repair prompt naming
    what to change. `max_plan_revisions` counts repairs attempted, never plans
    re-committed unchanged, and refusing one still terminates the task with a
    recorded reason rather than crashing the iteration on top of it.
14. **Session discovery is read-only and losing a write race is clean.**
    `GET /sessions` returns the listing shape within one partition and caps
    its page; two clients writing one session produce one committed
    transcript and one 409, never a partial turn.
15. **The TTS boundary speaks what a reader sees.** `/voice/speak` hands the
    engine text with no formatting markers in it, refuses marker-only text
    before any engine is called, and still reads its character cap against the
    body the client sent — normalization shrinks text, so checking the cap
    afterwards would quietly admit a body over it. The normalizer itself is
    `unit/`'s invariant 15; what is proven here is that the route uses it.

## What to test

**Request flow** — one happy path proving a task, its event, and its queued
job all exist; then the state-free rejections: missing bearer token, invalid
token, oversized payload, unsupported content type, malformed id, unknown
task type. Assert *no rows written*, which is the actual invariant, rather
than only the status code.

**Agent flow** — the loop as a state machine, driven by scripted fake-model
decisions. The happy path (`CALL_TOOL → success → CALL_TOOL → success →
FINISH` gives a completed task, two actions, two observations, and the
dispatch and completion events persisted), then the ways it must stop: repeated identical action, max steps,
tool budget, wall-clock deadline, consecutive failures, malformed decision,
unknown tool, cancellation mid-wait.

**Memory flow** — the §8 worked example end to end, through the real
extraction path and the real retriever. Deterministic retrieval filters
belong here too, because they need a real database: expired excluded,
tombstoned excluded, superseded excluded, trust filtering applied,
provenance labels preserved, duplicates merged, no-match returns nothing.
Ranking *quality* is `evals/`, not here — but which tier may displace which
is admission, not quality, and belongs here.

**Tool flow** — that the gateway is invoked on the real path and its verdict
is honored, including the `call_tools` fan-out: real handler overlap, stable
declared-order receipts, pre-dispatch denial of an unsafe member.

## What not to test

- The gateway contract matrix. Proven once in `unit/`; here, prove it is
  wired in.
- Store transaction atomicity. That is `store/`.
- Crash and restart. That is `crash/`.
- Every HTTP status code the framework produces on its own.
- Both an HTTP-level and a service-level version of the same flow.
- Long scripted agent runs where a three-step script proves the same
  transition. Script length is not coverage.

## Budget

**~85 test functions.** Roughly: request flow 8, agent loop 14, memory flow 9,
tool flow 6, reconciliation flow 11, chat tools 15, code flow 12, code snapshot 10,
voice boundary 3. The voice-boundary set was added on 2026-08-18 with invariant
15, because `/voice/speak` had no offline test of any kind: the route could have
stopped normalizing, or started capping the wrong string, with the whole suite
green. The snapshot set was added on
2026-08-16 with Phase 13's M53 and runs against real git, because git is a
deployment dependency of the phase and faking it would prove only that the
fake agrees with the test. The code-flow
set was added on 2026-08-16 with Phase 13 and is wiring only: that the master
switch gates the surface and the registry, that registration reaches the store,
that a task bound to a project resolves against its root, and that registration
clears the per-edit park and nothing else. The confinement *rules* are proven in
`security/`, so a test here that would pass with the resolver stubbed out
belongs there instead. The chat-tool set was never
counted here and is now: it grew by four on 2026-08-16 for the bounded loop's
own failures rather than the gateway's — that a repeated `(tool_id, arguments)`
is not dispatched twice, that a denial names the tools that do exist, that
`CONTROL_SCHEMA` cannot express a `call_tool` without a `tool_id`, and that a
`call_tools` batch runs in declared order and is refused whole when any member
is ineligible. All four are loop wiring, which is what this directory is for;
the tools they drive are proven in `unit/`. The reconciliation set grew by three on 2026-08-08:
`verify_action` guards three preconditions before an external effect is treated
as verified — a verifiable spec, a durable disclosure, and confirmation — and
only its success path was executed, so deleting the confirmation check left the
whole suite green. Each refusal asserts that no `reconciliation_started` event
exists, because the guarantee is that nothing reached the provider. Memory flow
grew by two on 2026-08-01 for
invariant 10, which had no coverage because retrieval reuse did not exist. The
reconciliation set was added on 2026-07-28 with the
receipt-envelope change: `tests/CLAUDE.md` counts receipt reconciliation among
the paths that justify near-exhaustive coverage, and it had none, because no
offline test executed an external tool at all.

Fake: the model (`harness/llm/fake.py`, scripted sequences), providers, the
network, and time. Everything else is real, including the database.
