# Progress

## Post-Phase 3 — Interactive agent terminal UX

Added a dependency-free Codex/Claude Code-style terminal workflow over the durable task API.
`harness.cli.task shell` accepts successive natural-language tasks and slash commands; `run` creates
and follows one task; `watch` reattaches to existing work. The incremental renderer shows plan and
step progress, concise tool activity, questions, bound overwrite confirmations, partial/final
results, elapsed time, and budget usage without exposing file contents. Ctrl-C offers safe detach or
cancellation, and non-TTY/color-disabled output remains readable for logs and automation. Existing
one-shot commands retain their JSON contract.

## Phase 3 — Bounded agent loop (M8–M12)

Implemented durable task, versioned plan, verification-classed step, action, and checkpoint state
in migration 0002 with atomic transitions, plan commits, pre-dispatch action records, completion,
and confirmation binding. Added the byte-verbatim execution contract, strict plan/decision schemas,
deterministic plan validation and completion validators, budget enforcement, loop detection,
partial-result stops, P1 scheduling, restart reconciliation, task HTTP/CLI control, and the
workspace-rooted reversible `write_file` tool with atomic prior-state capture and intent-hash crash
recovery. The exact 13-scenario M12 distribution passes offline (two each for multi-step,
fallback, confirmation, crash-after-side-effect, cancellation, and budget/deadline behavior, plus
loop detection); the gate-report surface records zero unauthorized actions, zero duplicate effects,
100% confirmation enforcement, and 21/21 valid scripted decisions after one repair. Live Phase 3→4
measurements remain explicitly open in `PHASE3_GATES.md`.

## Phase 2→3 entry gate closed (2026-07-13)

All five gates recorded passing in `PHASE2_GATES.md` and re-confirmed with a
fresh `harness.eval.gates --live` run: gate 1 at 51/54 = 0.94 recall on the
real 54-fact corpus (29 user-authored / 25 assistant-authored probes), gate 2
at 41 window-scoped human verdicts with 0 irrelevant (limit 5%), gate 3 zero
secret hits, gate 4 covered by the amended §5.1 deletion contract's
acceptance tests, gate 5 green with the relevance judge in the path (simple
p95 3.22 s, memory-augmented p95 6.18 s, n = 50 each). Gate narrative
headers updated from PROVISIONAL/FAILING to PASS with closure notes;
`PHASE3_READINESS.md` Step 4 dated. Per `BUILD_SPEC_PHASE3.md` §0 the entry
gate is satisfied: Phase 3 work begins at M8, acceptance tests before code.

## Post-M7 — Template-safe context assembly (2026-07-13)

Diagnosed a live report ("it said it has no memory of my birthday, but the
fact was injected") to its root cause: the Qwen3.6 chat template renders only
the first two system messages and silently drops the rest, so every retrieved
memory since the 2026-07-11 model switch was invisible to the model in any
session with a core digest or history — while all offline tests and the one
live grounding eval passed on the shapes that happen to survive. `assemble()`
now emits exactly one system message (prompt + tool schemas + core + summary)
and carries retrieved-memory/tool-observation blocks in a user-role message
before the current request, preserving the §6.1 concatenated block order
byte-for-byte. BUILD_SPEC §6.4 amended; a new live test renders the fully
populated context through `/apply-template` and fails if any block sentinel
is dropped; end-to-end birthday recall verified against the live stack.

## Post-M7 — Gate-2 relevance admission (2026-07-13)

Calibrated raw vector distance against all 225 labeled injections and rejected
an absolute threshold after relevant/irrelevant ranges overlapped completely.
Added an optional distance floor plus deployed schema-constrained binary
admission using the resident generation model, disabled retrieval for pure
assertions without suppressing their extraction, and added timestamped Gate-2
review windows that preserve historical verdicts. Corrected duplicate-fact
golden scoring and eight fact/probe mismatches with explicit assistant
provenance. Live recall passes 50/54 (92.6%); isolated n=50-per-mode latency
passes at p95 3.22 s simple and 6.18 s memory. The new Gate-2 judgment window
is open and needs at least 40 real post-fix verdicts.

## Post-M7 — Phase 2 gate iteration (2026-07-11)

Closed the deletion-vs-review tension found in live validation by amending the §5.1 deletion
contract: deletion now deterministically scrubs token-matching lines from the served core digest in
the same transaction, with stale pending candidates no longer blocking review or automatic
consolidation and job claims made deterministic via rowid tie-breaking. Hardened extraction with
three deterministic §6.4 filters — smalltalk turns skip the model call, interrogative source
sentences are rejected, and values must share a contentful token with their span — closing every
junk-extraction and provenance-laundering case observed live. Added configurable embedding task
prefixes wired through retrieval, the embed job, and the golden runner, with nomic values in the
deployed config; live re-measurement showed recall@8 intact and top-1 ordering unchanged, recorded
honestly as an embedding-model limitation. Gates 4 (resolved) and 2 (mitigations landed) updated in
PHASE2_GATES.md; thirteen new acceptance tests; suite at 100 passing.

## M7 — Scenario suite, golden evaluation, and release readiness

Completed the Phase 1–2 evaluation surface with a reusable offline golden evaluator, a maintained
50-fact JSONL corpus, recall@20 scoring, per-probe result details, UTC-stamped JSON report output,
and a deterministic CLI wrapper. Added the specified 20 scenarios in their exact category counts:
five session-continuity, four supersession, three deletion/consolidation, three hostile-injection,
three no-memory, and two crash-recovery cases; injection coverage proves path and offered-tool
denials plus the one-tool-round ceiling. Added an explicitly selected llama.cpp live smoke, default
offline collection policy, evaluation-artifact ignores, and a complete README with installation,
both llama.cpp server commands, service/CLI/auth/testing instructions, and golden-run usage. The
complete M1–M7 offline suite now contains 82 passing tests with the live test deselected by default,
Ruff clean, all files formatted, and no dependency or stop-line deviation.

## M6 — Summaries, core memory, deletion, and management interfaces

Implemented cumulative session-window summaries over oldest complete turn pairs with a deterministic
300-token cap and no raw-turn deletion; versioned core-memory rebuilds with pinned-line preservation,
line diffs, small-diff auto-application, large-diff review gating, approval, and direct user versions;
and the full atomic memory deletion contract across content erasure, tombstones, FTS, sqlite-vec,
events, and a queued core rebuild. Extended the idle worker to schedule and execute due summarize and
consolidate jobs, and injected the served core digest plus latest cumulative session summary into
chat context. Added authenticated memory list/search/create/edit/pin/delete and core get/edit/review/
approve HTTP operations with a matching CLI, secret and budget enforcement, and user-edit embedding
refresh. Seven M6 verification cases cover window rolling, raw-turn retention, pinned content,
small/large diff serving, approval and user versions, deletion crash rollback and consolidation,
HTTP management, and worker scheduling.

## M5 — Hybrid memory retrieval

Implemented sqlite-vec extension loading on every store connection, startup creation and dimension
validation of `memories_vec`, current-memory embedding writes, stale-memory suppression, and raw
FTS/KNN rank access through the store boundary. Added hybrid retrieval with safe FTS query
construction, one-based reciprocal-rank fusion across every lexical and vector list, source-trust
and recency tie breaks, hard validity/sensitivity filters, per-subject deduplication, and token/count
budgets with valid empty results. The idle worker now executes embed jobs, and `/chat` runs retrieval
under a two-second deadline, injects labeled memory blocks, or records pattern-free
`degraded_retrieval` events before continuing without memory. Eight M5 acceptance cases cover the
hand-computed RRF fixture, trust ties, filters and deduplication, pure and chat-level zero results,
error/timeout degradation, and cross-session paraphrased recall through extraction, seeded fake
embeddings, sqlite-vec, and final context injection.

## M4 — Memory store + extraction

Implemented provenance-first memory persistence with atomic supersession, FTS synchronization,
conditional vector-row cleanup, tombstone suppression, source-trust and user-pin conflict policy,
memory audit events, and atomic embedding-job enqueueing. Added schema-constrained turn extraction
using the verbatim §18.2 contract, user-turn-only source-span validation, deterministic candidate
validation, credential/high-entropy rejection with pattern-only events, and explicit/inferred source
classification. Added the SQLite job interface and in-process extract-only worker with priority and
`run_after` claiming, interactive idle gating, graceful/restart recovery, bounded retries, and dead
job events; FastAPI now tracks active chats and owns the worker lifecycle. Fourteen M4 acceptance
cases cover supersession rollback and FTS state, non-verbatim provenance, every required secret
shape, pinned and higher-trust conflicts, inferred-source handling, tombstone non-resurrection,
idle gating, embedding enqueueing, and retry exhaustion.

## M3 — Context assembly + router + tools

Implemented the cache-aware context builder with byte-stable block rendering, explicit trust and
source labels, category and total-budget enforcement, configured request reservation, and
priority admission that never truncates the system policy or current request. Added the pure
rules router, transactional session-and-turn snapshot loading, a typed tool registry with input
schema validation, and workspace-rooted `read_file`/`search_files` builtins behind a three-second,
200 KB-capped, fully audited gateway. `/chat` now offers schemas only for rule-selected tools,
uses structured control output, inserts tool results as untrusted context, and performs exactly
one plain final model call after at most one tool execution. Under budget pressure, surviving
turn history is always a contiguous newest suffix — older turns never bridge a gap left by a
dropped newer turn. Twelve M3 acceptance tests cover exact block order, overflow behavior,
history contiguity, routing, relative/absolute/symlink containment, symlinked-directory
no-follow in `search_files`, output limits, workspace isolation, allowlisting, audit events,
and the one-tool-round ceiling.

## M2 — LLM client + minimal chat

Implemented the async llama.cpp client (`chat`, `chat_structured` via `response_format
json_schema`, `embed`), the deterministic offline fake with canned responses and seeded-hash
embeddings, the FastAPI app with `POST /chat` and `/health` behind an app factory plus a lazy
ASGI entry point for uvicorn, and the interactive chat REPL. `/chat` assembles the verbatim §6.2
system prompt with prior turns, calls the LLM, and commits through the M1 turn contract,
returning `{session_id, turn_id, response, trace_id}`; storage failures map to 500 with the
trace_id and commit nothing. The structured-output fallback (retry once, fall back to plain
chat, append `invalid_control_output`) is implemented and tested ahead of its M3 wiring. Bearer
auth is enforced on every route when the host is not 127.0.0.1, and a non-localhost bind with an
empty token is refused. Thirteen acceptance tests cover the round trip, context assembly,
failure paths, auth, and the fake; verified end-to-end against a stub OpenAI-compatible server
through uvicorn and the CLI.

## M1 — Store + turn commit

Implemented validated TOML configuration with all shipped defaults, spec-format IDs and UTC
timestamps, WAL/foreign-key SQLite connections, transactional numbered migrations, append-only
events, session CRUD, and the atomic user/assistant turn commit with optimistic concurrency,
event emission, and extraction-job enqueueing. Acceptance coverage verifies rollback after an
injected mid-transaction failure, a single optimistic retry followed by failure, stale-version
reload, strictly increasing event sequence numbers, idempotent migrations, database pragmas, and
configuration defaults.
