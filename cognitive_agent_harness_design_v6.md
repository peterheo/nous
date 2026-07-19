# Cognitive Agent Harness Design Document v6

**Status: rationale and background only.** The `BUILD_SPEC*.md` files are
normative and win every conflict; this document explains why the system is
shaped the way it is. v6 supersedes v5 as the current rationale document;
`cognitive_agent_harness_design_v5.md` is retained unchanged as the
predictive record the build was measured against.

## Executive Summary

This document describes the architecture of a local-first, long-running
personal assistant with durable memory, operating on consumer hardware
(one 24 GB GPU), built by a single developer with minimal dependencies.

The central principle is unchanged since v4: **the LLM is not the system.**
The model proposes decisions and produces language; deterministic
infrastructure owns state, authorization, execution, persistence, and
recovery.

v5 was written before implementation; v6 is written after Phases 1–7
shipped and is therefore a different kind of document: **as-built
rationale.** Where v5 predicted, v6 reports measurements; where the build
diverged from v5, v6 says so plainly and cites the record.

### v5 → v6 changes

- **Three capability layers exist beyond v5's frontier**, each adopted by a
  recorded owner decision rather than a metric trigger, with that
  distinction itself recorded: a general MCP client with operator-ratified
  servers (Phase 5), operator-scheduled task origination (Phase 6), and
  passive ingestion with memory provenance (Phase 7). Sections 8.7, 9.3,
  and 5.9 describe them.
- **Governance is now documented as an architectural component.** v5
  treated evaluation gates as process; the build demonstrated that the
  authority-ordered specs, exhaustively-named stop-line amendments, the
  Phase 4 §7 sophistication ledger, dormant landings, and per-milestone
  build_history records are load-bearing — they are how a system this
  capable stayed auditable. Section 16 records the amendment history.
- **Measured results replace targets** where they exist (Section 1.3).
  Every v5 quality target was met with margin.
- **As-built deviations from v5, stated honestly** (Section 17): secrets
  are file-backed on the Linux deployment rather than OS-keychain; the
  harness ships as a Docker container; no web UI exists (a CLI task shell
  instead, by stop line); and sandboxing for spawned MCP servers is spawn
  hygiene only — below v5's "rlimits + namespaces" bar, tracked in the
  risk register with a named amendment path.
- **v5's deferrals held.** Across six phase-gate ledger reviews, zero §7
  items activated: no reranker, no knowledge graph, no OpenTelemetry, no
  second resident model, no procedural memory. The measured-sophistication
  discipline survived contact with a fast build.

---

# 1. Goals and Scope

## 1.1 Primary Goals

Ordered; when goals conflict, earlier wins. Unchanged from v5, with one
addition (8):

1. Preserve user and project context accurately across sessions lasting
   weeks or months, without indiscriminate accumulation.
2. Keep interactive latency acceptable on a single consumer GPU.
3. Fail visibly and recover predictably; never lose committed state.
4. Keep all data local by default; secrets never enter model context.
5. Execute tools safely through explicit schemas and policy.
6. Support resumable multi-step tasks (agent mode) once the assistant core
   is measured as reliable.
7. Make every stage observable, testable, and replaceable.
8. Widen capability only through recorded ratification — operator surfaces
   plus audit events — never through context content or silent defaults.

## 1.2 Primary Workload

The shipped system is a **personal assistant with memory** that has grown
three earned extensions:

- Multi-session conversational continuity and recall of stated
  preferences, facts, decisions, and commitments.
- Bounded multi-step tasks with confirmation-gated side effects
  (reminders, web search/fetch, MCP tools).
- Operator-scheduled read-and-report tasks (digests, standing checks) —
  dormant until enabled per deployment.
- Passive ingestion from operator-ratified external sources into
  provenance-tagged memory — dormant until enabled per deployment.

## 1.3 Quality Targets — and measurements

Targets were service objectives; the deployed system was measured against
them at its phase gates (records: `PHASE2_GATES.md`–`PHASE7_GATES.md`).

| Mode | Target p95 | Measured p95 (Phase 3 refresh) |
|---|---:|---:|
| Simple assistant | ≤ 12 s | 3.22 s |
| Memory-augmented | ≤ 30 s | 6.18 s |
| Agent step | ≤ 60 s | within gate |

Memory quality, targets vs. measured: golden recall ≥ 90% → **94%**
(51/54 live; 8/8 top-1 on the adversarial subset after the embedder
work); injected-memory irrelevance ≤ 5% → **0/41** at the last gate-2
sample; credential strings in any store → **zero** across every leak scan;
deletion propagation → verified within one consolidation cycle, with
tombstones blocking re-extraction and (since Phase 7) re-ingestion.

## 1.4 Non-Goals

Unchanged from v5: multi-user operation; unbounded autonomy; silent
destructive actions; factuality from self-reflection; storing every turn;
fixing model quality with harness complexity. Additions from the build:
browser automation and arbitrary code execution (stop-lined, retained
through every amendment); payment, financial, and account-creation actions
(stop-lined regardless of transport or confirmation).

---

# 2. Design Principles

Principles 2.1–2.10 are retained from v5 verbatim in force: the model
proposes / infrastructure decides; durable state is authoritative;
synchronous correctness before asynchronous enrichment; memory is curated,
not accumulated; deterministic checks before semantic review; explicit
budgets bound autonomy; untrusted content remains data; the current
request has highest context priority; assistant-first, agent-earned; one
resident model.

The build added three principles that v5 practiced without naming:

## 2.11 Capability arrives by ratification

Every widening of what the system may do — a tool, an MCP server, a
schedule template, an ingestion source — is an operator act through an
authenticated management surface, committing atomically with its audit
event. No context content (memory, tool output, model text, server-
authored descriptions) can name a host, command, server, schedule, or
policy into effect. The closed set moved up levels as the system grew —
from tools (Phase 4) to servers (Phase 5) to templates and sources
(Phases 6–7) — but there is always a closed set, and a human ratifies
every entry with a recorded purpose.

## 2.12 Dormant landings

New capability ships disabled: `[mcp]`, `[schedules]`, and `[ingest]` all
landed with `enabled = false` and zero shipped rows. Turning a capability
on is an operator decision separate from merging its code, so the codebase
can be current while the deployment's exposure is chosen deliberately.

## 2.13 Trust is earned in calendar time

Confirmation-gate relaxations, standing confirmations for unattended
actions, and keep/drop decisions on trialed providers are gated on
observed live behavior (e.g., ≥ 30 clean unattended fires; 20-sample
confirmation-enforcement records), not on passing tests. Some evidence
only accrues by living with the system; the governance model schedules
that explicitly rather than pretending effort can substitute.

---

# 3. High-Level Architecture

```text
User (CLI / task shell / tailnet clients; push via reminder relay)
      │
      ▼
┌──────────────────────────────────────────────────────────┐
│ Request Gateway (FastAPI, localhost bind, bearer if LAN) │
│ + operator management surfaces: MCP servers, templates/  │
│   schedules, ingest sources (authenticated, audited,     │
│   reject tool-execution context)                         │
└────────────────────────────┬─────────────────────────────┘
                             ▼
┌──────────────────────────────────────────────────────────┐
│ Durable State (single SQLite DB, WAL)                    │
│ sessions/turns/events · tasks/plans/actions/checkpoints  │
│ memories + FTS5 + sqlite-vec · external_calls/receipts   │
│ mcp_servers/policies/snapshots · templates/schedules     │
│ ingest_sources/items · review queue                      │
└────────────────────────────┬─────────────────────────────┘
                             ▼
   Router (rules-first) → Hybrid retrieval (FTS5+vec, RRF,
   trust/validity filters, provenance labels) → KV-cache-
   aware context assembly → llama.cpp (schema-constrained)
                             ▼
        ┌────────────────────┴──────────────────┐
        ▼                                       ▼
  Direct answer                    Tool Gateway (sole executor)
                                   schema · allowlist · policy
                                   confirmation binding (args+
                                   disclosure hashes) · creds by
                                   reference · egress (exact-host,
                                   SSRF-guarded) · receipt classes
                                   · caps · secret redaction
                                        │
                    ┌───────────────────┼──────────────────┐
                    ▼                   ▼                  ▼
              builtin tools      ratified external    mcp.<server>.<tool>
              (workspace)        (web_search/fetch,   (dynamic partition;
                                 create_reminder)      operator-attached
                                                       HTTP/stdio servers)
                             ▼
   Validation → Synchronous commit → Response
                             ▼
   Worker loop (single asyncio process)
   P1: agent steps + due-schedule fires (Phase 6)
   P2: extraction · embeddings · summaries · consolidation
       · ingestion runs inside dispatched task actions (Phase 7)
```

Origination is threefold and closed: `POST /task` (operator/API),
operator-ratified schedules firing ratified templates, and nothing else —
tasks cannot create tasks, and no event triggers exist.

---

# 4. Durable State

A single SQLite database in WAL mode remains the authoritative store —
one file to back up, one transaction domain, no service processes. All
access goes through `harness/store/`; raw SQL exists nowhere else.

Session state, task state, the append-only event log, and checkpointing
are as v5 §4 described and as built in Phases 1–3. The build added, each
with the same mutation-plus-audit-event single-transaction contract:

- `external_calls` and receipts (Phase 4) — every external action bound to
  a disclosure record before network execution.
- `mcp_servers`, per-tool policies, and tool snapshots (Phase 5) —
  attachment is ratification; snapshot hashes detect drift.
- `task_templates` and `schedules` with `tasks.origin` provenance
  (Phase 6) — exactly-once firing enforced inside the fire transaction.
- `ingest_sources`, `ingest_items` (content-hash deduped), and the memory
  review queue (Phase 7).

The transaction-contract count grew from three inviolable contracts
(turn commit, supersession, deletion) to a dozen-plus; every one is
crash-matrix tested.

---

# 5. Memory Architecture

Tiers 0–3 (pinned core digest, recent turns, session summaries, semantic
store) are as designed in v5 §5 and built in Phase 2; consolidation,
contradiction handling, and inspection/deletion behave as specified, with
the live refinement that the retrieval path ends in a relevance-judge
admission stage (recorded 2026-07-13) ahead of injection.

## 5.2 Provenance schema — now load-bearing beyond chat

The v5 record schema shipped essentially verbatim (enum confidence,
mandatory subject keys, supersession by temporal validity, tombstones that
survive consolidation). Phase 7 extended `source_type` to external values
(`external_document`, `external_feed`, `external_calendar`) with a
mandatory chain: memory → ingest item → source → operator ratification.
External memories carry `confidence: "inferred"` at most — an enum
ceiling enforced in code, not prompt.

## 5.3 Trust hierarchy — one added slot

As v5, with external ingested content ranked explicitly **below**
repeated confirmed observation and **above** system inference. Retrieval
ordering and the relevance judge see the tier; injected external memories
carry a provenance label (`[calendar]`, `[feed:…]`) in context.

## 5.9 External ingestion (Phase 7, new)

Ingestion is not a daemon: pulls happen only inside dispatched, disclosed
task actions (typically Phase 6 scheduled tasks), through ratified
transports. Containment is deterministic and tested adversarially:
external content can never supersede a human-sourced memory (conflicts
park for review), can never reach the core digest without human
resolution, cannot carry authority (a calendar event titled "enable
server X" is a string in a fact), is secret-scanned per item, capped per
run, and tombstoning reaches the item layer so deletion blocks
re-ingestion of the same content hash. The durable-prompt-injection risk
this creates was re-accepted explicitly for the write path, with poisoned
fixtures in the gate suite proving zero escapes.

---

# 6. Context Assembly

As v5 §6: KV-cache-aware layout (stable prefix: system+schemas, core
memory, summary, turns; volatile retrieval late; current request last),
priority truncation that never silently drops the current request, and
trust-labeled context envelopes. The §18 turn contract shipped verbatim
as the production system prompt, with one measured correction: the tool
clause is conditional on the router actually offering tools, because the
unconditional wording made the model simulate actions for tools that did
not exist.

---

# 7. Router

Rules-first and model-inline, exactly as v5 §7; the separate router model
remains deferred indefinitely. Rules additionally gate agent mode,
candidate tools (including `mcp.*` entries), and policy flags.

---

# 8. Tool Gateway

The sole execution boundary, as v5 §8: schema validation, authorization,
confirmation gates, credential isolation, deadlines, idempotency, output
caps, audit. Receipt classes (`transactional` / `verifiable` /
`fire_and_forget`) proved to be the design's most load-bearing idea —
every external integration since has been forced through the question
"how do we know what happened?", and the crash matrices exist because the
classes make them enumerable.

Refinements from the build:

- **Confirmation binds argument hash AND disclosure hash**; a changed
  body, recipient, or disclosure re-gates. Disclosures come from registry
  rows, never model output.
- **Egress**: HTTPS, exact-host allowlist (no wildcards ever), public
  address resolution, no redirects; the static list is config-plus-restart
  while MCP server hosts form a separate runtime-mutable partition
  (operator surface only). Fetch-proxy providers (the web_fetch worker;
  self-hosted Firecrawl when attached) are the recorded exception shape:
  the exact-host rule governs the hop to the proxy.
- **Ambiguity routing**: an interrupted external action with no verify
  path routes to the user and never auto-retries; `fire_and_forget` has
  no production instance — only a test fixture proving the enforcement.

## 8.7 The MCP host (Phase 5, new)

Any MCP server can be attached — but attachment is the ratification act
(operator surface, recorded purpose, atomic audit), and discovered tools
register only into a reserved `mcp.<server>.<tool>` namespace with
deny-biased defaults (external, always-confirm, transactional-with-
ambiguity-routing) that server content can never relax. Definitions are
sanitized, capped, provenance-prefixed, and snapshot-hashed; drift
forfeits relaxed policy atomically and requires re-acknowledgement.
Transports: Streamable HTTP through the egress boundary, or stdio spawns
with hygiene (absolute argv, no shell, operator-only environment, capped
secret-scanned stderr, per-server working directory, process-tree kill)
— but no namespace sandbox yet; see §17. Server→client capabilities
(sampling, elicitation, roots) are refused. The preferred first-party
pattern is small in-repo stdlib servers (`servers/`) whose audit
guarantees are pinned by their own tests; the first production attach
(`nous-status`) is the exemplar, and its live ceremony is the recorded
playbook — including the three latent cross-task/serialization defects
it surfaced and their regression tests.

---

# 9. Agent Execution Loop

As v5 §9: the six-decision contract, verification-classed completion
criteria (asserted criteria never gate side effects), budgets, loop
detection, checkpoint/recovery. Live use added: date resolution, memory
retrieval within tasks, and the `finish.result` contract (the result must
*contain* the deliverable, not describe it).

## 9.3 Scheduled origination (Phase 6, new)

Tasks may additionally start from operator-ratified schedules firing
ratified templates — the single stop-line amendment of the phase, and the
only relaxation of "tasks start only from an explicit request" that
exists. Scheduling grants no new action authority: v1 is read-and-report;
anything confirmation-gated parks for a human, and the only legal path to
standing confirmations is a future amendment gated on ≥ 30 clean
unattended fires. Firing is exactly-once under crash injection; catch-up
after downtime is bounded and marker-idempotent; caps (12 fires/day
default) and overlap-skip are enforced and audited. Push notices carry
template name and status only — never result content.

---

# 10. Security and Prompt Injection

The two-layer posture of v5 §10 (advisory labels; deterministic
enforcement) is unchanged and was extended to the new surfaces:
server-authored MCP text is sanitized/capped/prefixed but treated as the
poisoning vector it is; the context-authority prohibition covers hosts,
commands, servers, schedules, templates, and sources; hostile-fixture
suites at every phase gate prove context content cannot mutate any of
them. The residual that cannot be engineered away is recorded honestly in
`RISKS.md`: behavioral drift behind an unchanged schema, bounded by
always-confirm defaults and operator vetting; and durable prompt
injection via ingestion, bounded by §5.9's containment.

Single-user posture as v5 §10.3, deployed: localhost bind inside a
host-networked container; tailnet exposure only via `tailscale serve` for
the reminder stack.

---

# 11. Privacy and Data Protection

As v5 §11 — local-first, secrets never in any sink, redaction at every
boundary — with one as-built deviation: on the Linux deployment secrets
are root-only files (0600, one per tool_id) mounted read-only into the
container, not an OS keychain (recorded decision; macOS keychain support
remains implemented). The secrets detector rejects credential-shaped
values at every operator surface and store write, records only pattern
names, and its calibration has its own repair history (URL-path entropy,
compact-JSON false positive) — each with regression tests.

---

# 12. Concurrency and Scheduling

As v5 §12: one resident model, P0/P1/P2 priority classes, P2 idle-gated,
running work never killed by arrivals, embeddings on CPU as the one
acceptable concurrent model. As built: the worker is a single asyncio
loop claiming one job at a time; P1 covers agent steps and due-schedule
scans. Worker concurrency (overlapping embeds; parallel tasks) is
designed but deliberately unbuilt — it waits on a queue-delay metric in
the §7-ledger style, because with one GPU, concurrent agent steps mostly
relocate the queue from the jobs table to the model server.

---

# 13. Failure Modes and Recovery

The v5 §13 table shipped and is crash-matrix tested. Rows added by the
build: MCP session crash → reconnect for future actions without replaying
the ambiguous call; MCP server removal mid-flight → fail closed, affected
tasks routed to the user; drift detected → policy reversion + re-ack
required; schedule fire interrupted → exactly-once via the fire
transaction; missed fires in downtime → bounded catch-up or audited skip;
ingestion crash mid-item → whole-item retry, no partial extraction.

---

# 14. Observability

As v5 §14: structured JSON logs with full ID propagation; OpenTelemetry
still correctly waiting on its incident trigger. The build's addition is
the **posture-report system**: every phase gate generates a standing
report (`PHASE2_GATES.md` … `PHASE7_GATES.md`) from regenerable commands
— unauthorized calls, duplicate sends, confirmation enforcement,
credential leaks, containment escapes — and each phase gate re-reviews
every risk row and the §7 ledger. Known gap, tracked: operational
telemetry (queue delay, TTFT) distinct from the audit trail.

---

# 15. Evaluation Framework

As v5 §15, executed: the golden set (grown past 50 facts, refreshed at
gates), the scenario suites (now ~400 offline tests across all phases),
and the go/no-go gates — all passed with margin (Section 1.3). The
build's methodological additions: **live verification records** for
everything the offline suite cannot see (real transports, real spawns,
real confirmation ceremonies — three latent production defects were found
exactly this way), and **build_history** as a first-class artifact: every
milestone leaves implementation and verification records; every repair
leaves a paired record; every live ceremony leaves evidence.

---

# 16. Implementation Phases — as executed

| Phase | Scope | Milestones | Outcome |
|---|---|---|---|
| 1–2 | Durable core; memory depth | M1–M7 | Gates passed 2026-07-11/13 |
| 3 | Bounded agent loop | M8–M12 | Gates passed 2026-07-16 |
| 4 Part I | External side effects by receipt class | M13–M16 | Posture green; reminders/search/fetch live |
| 4 Part II | Sophistication ledger (A–F) | — | Standing governance; zero activations to date |
| 5 | General MCP client | M17–M21 | Four named stop-line amendments; first live attach 2026-07-19 |
| 6 | Scheduled origination | M22–M25 | One named amendment; dormant |
| 7 | Passive ingestion + provenance | M26–M29 | Zero amendments; dormant |

Phases 5–7 were owner-authority adoptions, each recorded as exactly that
— deliberate governance decisions, not §7 activations — so that the
ledger's evidentiary discipline stays uncontaminated. The stop-line
amendment history is short enough to list exhaustively: hot-reload
relaxed only for the operator-mutated MCP host partition; config-plus-
restart relaxed only for that partition; arbitrary-code-execution
narrowed to operator-configured argv stdio spawns; the closed tool set
moved from tools to servers (all Phase 5); autonomous task creation
relaxed only for operator-ratified schedules (Phase 6). Everything else
v5 forbade remains forbidden.

Anticipated next (design intent, not commitment): Phase 8 — memory
lifecycle (temporal validity enforcement, staleness-aware ranking,
contradiction review digests, sensitivity partitions for work/personal
separation); the stdio sandbox amendment; the operations hardening plan
(`OPERATIONS_DURABILITY.md`, still draft: backups with restore drills,
deploy discipline, model-upgrade gating).

---

# 17. Technology Choices — as built

| Concern | v5 choice | As built |
|---|---|---|
| Language | Python 3.12+, stdlib-first | Held; allowlist: fastapi uvicorn httpx pydantic sqlite-vec (+ `mcp` SDK confined to `harness/mcp/` — the only allowlist amendment ever) |
| Durable state | Single SQLite, WAL | Held (one file, `/data`, Docker volume) |
| Retrieval | FTS5 + sqlite-vec, RRF | Held; relevance-judge admission added |
| Embeddings | Small CPU GGUF | Held (Qwen3-Embedding-0.6B, CPU) |
| Queue | SQLite job table + worker | Held; still single-loop by evidence |
| Serving | llama.cpp, schema-constrained | Held (Qwen3.6-27B on one GPU) |
| Secrets | OS keychain | **Deviated**: file-backed on Linux (recorded) |
| Sandboxing | rlimits + namespaces | **Shortfall**: workspace containment for builtin tools; spawn hygiene only for MCP stdio; namespace sandbox is the named open amendment |
| Packaging | (unspecified; "container later") | Docker container, host networking, config bind-mounted |
| Tracing | Structured JSON logs | Held; plus gate posture reports |
| UI | "CLI / local web UI" | CLI + interactive task shell; web UI stop-lined and never built |

---

# 18. Reference Control Prompts

The v5 §18 contracts shipped, with the assistant turn contract split into
conditional tool clauses (Section 6) and the execution contract extended
by the `finish.result` deliverable rule. The live texts are normative in
`BUILD_SPEC.md` §6.2 and the Phase 3 spec; this document no longer
duplicates them.

---

# 19. Readiness Checklist — answered

Every v5 §19 question now has an explicit, tested answer in the specs and
build_history; the checklist's role shifts from "ready to build?" to the
standing audit frame. Questions the build added to it:

- Which servers are attached, what purpose was recorded for each, and do
  their snapshot hashes match the last acknowledgement?
- Which schedules exist, what can each template do unattended, and when
  did a human last review the fire audit?
- Which ingestion sources exist, and what fraction of injected context is
  external-provenance?
- When was the last backup restored successfully, and on what date was
  the last restore drill? *(The one question currently without a good
  answer — the top open operational item.)*
- What changed in the risk register since the last phase gate?

---

# 20. Final Architecture Assessment

The v5 assessment claimed viability; v6 can claim something stronger:
the architecture was built to its word, measured above its targets, and —
the part v5 could only hope for — its governance mechanisms proved
load-bearing under speed. Twenty-nine milestones shipped in five weeks
with every deviation on paper, every dormant switch actually dormant, and
zero unlicensed capability. The critical path is unchanged from v5 §20;
what the build added around it is a second path that turned out to matter
as much:

```text
Capability request
→ owner decision (recorded, with the declined alternative)
→ spec amendment (stop lines named exhaustively)
→ dormant landing behind an operator surface
→ ratification act (purpose recorded, audit event)
→ live ceremony (verification record; defects become regressions)
→ standing posture report + risk-row review at every subsequent gate
```

The system's remaining distance from its own bar is short and named:
namespace sandboxing for spawned servers, the operations layer (backups
above all), operational telemetry, and the calendar-time trust items that
cannot be hurried. The steady state this architecture was always aiming
at — a quiet git log, an occasional evidence-gated amendment, an
assistant that simply knows its user — is now the next thing it does,
rather than a distant intent.
