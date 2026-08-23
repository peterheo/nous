# CLAUDE.md — Nous

Single user, single SQLite DB, one vLLM-served model, durable memory. Spec-governed phases with numbered milestones. History in `docs/project/{DECISIONS,PROGRESS}.md` and `build_history/`.

## Authority order

1. `docs/specs/BUILD_SPEC.md` (Phases 1–2), `BUILD_SPEC_PHASE3.md`…`BUILD_SPEC_PHASE13.md`, `BUILD_SPEC_MOBILE.md` — MUST/MUST NOT binding. §0 gates, §0.2 amendments, §9 stop lines. A later spec overrides earlier text only through its §0.2, and only for the bullets §0.2 names exhaustively.
2. `docs/design/cognitive_agent_harness_design_v7.md` — rationale only.
3. This file and skills — working conventions.

Governance changes are the operator's call. State a spec conflict once, then execute the decision through the M17 amendment pattern.

## Layout

```
harness/
  api/          FastAPI; services.py = runtime graph
  agent/        task loop: loop.py → graph.py (LangGraph) → execution.py;
                recover.py = startup reconciliation
  store/        ALL SQLite access. One module per table family. migrations/*.sql
  tools/        registry → gateway (execution boundary) → egress (deny-by-default)
  memory/       extraction, retrieval (FTS+vector RRF), secrets, sensitivity,
                lifecycle, contradiction, answers, artifacts, consolidate
  llm/          client.py (only model boundary) + fake.py (tests)
  mcp/          only package importing MCP SDK
  jobs/         idle-gated background worker; handlers.py maps kind → coroutine
  context/      assemble.py — cache-aware block order and budget
  chat/         turn pipeline: prompts.py, control.py, turn.py, stream.py
  router/       pure rules, no model calls
  grants/       trust ledger (Phase 9)
  (code)        Phase 13: store/code_projects.py, tools/{code,sandbox,vcs}.py,
                agent/snapshot.py, cli/code.py
  initiative/   Phase 11 (dormant)
  ingest/       passive ingestion + containment
  schedule/     cron parser + firing
  eval/         golden set, latency replay
  cli/          operator surfaces; chat.py = REPL
```

`docs/specs/drafts/` is unratified. `docs/plans/` is not normative.

## Two flows

**Chat turn** (`harness/chat/turn.py`, served by `api/routers/chat.py`): `decide()` → retrieval (2 s deadline over embed+FTS+KNN+fusion only; the relevance judge runs *outside* it, fail-open) → `assemble_messages` → structured control call → tool rounds via gateway → final call → atomic turn commit → extraction enqueued. `start_task` originates tasks; the inline wait releases the idle gate and feeds the settled row back as an untrusted observation.

**Agent iteration** (`agent/loop.py`): `run_iteration` → LangGraph → `execution.py`: budget check, criterion eval, decision against `DECISION_SCHEMA`, gateway dispatch, receipt envelope, reschedule. Transitions via `store/tasks.py:LEGAL_TRANSITIONS`; terminal: `completed/failed/cancelled/expired`.

## Invariants

| Invariant | Enforced in |
|---|---|
| Three transaction contracts (turn commit, supersession, deletion) | `store/sessions.py`, `store/memories.py` |
| Legal task transitions only | `store/tasks.py:LEGAL_TRANSITIONS` |
| Tool auth, confirmation, idempotency, receipts | `tools/gateway.py` (`_admit`, `execute`, `verify_action`) |
| Deny-by-default egress + DNS pinning | `tools/egress.py` |
| No secret logged or stored | `memory/secrets.py`, `tools/observation.py` |
| Structured output only | `llm/client.py:chat_structured`, `agent/schema.py` |
| Artifact-memory allowlist (two places MUST agree) | `tools/registry.py` + `mcp/manager.py` |
| Answer claims verify values, not citations | `memory/answers.py` |
| External memory can't reach core | `ingest/containment.py`, `0006_ingest.sql` CHECK |
| Companion tokens → classed routes only | `api/dependencies.py:COMPANION_ROUTES` |
| Feedback ≠ trust evidence until escalated | `store/feedback.py`, `store/grants.py` |
| Reply visible only after durable | `api/routers/chat.py`, `store/sessions.py:commit_turn` |
| Import confinement | `tests/security/test_import_confinement.py` |
| Tool paths inside root, no protected mutation | `tools/paths.py:resolve_workspace_path` |
| Project roots are operator-registered, land disabled | `store/code_projects.py` |
| Sandbox: model commands run sandboxed or not at all | `tools/sandbox.py` |
| Project task branches before first mutation | `agent/snapshot.py`, `graph._project_preconditions` |
| Nothing auto-reverts, merges, pushes, deploys | `tools/vcs.py` |

## Hard rules

- **Deps**: fastapi uvicorn httpx pydantic sqlite-vec pytest pytest-asyncio ruff hypothesis pytest-cov; `mcp` only in `harness/mcp/`; `langgraph`/`langchain_core` only in `harness/agent/`. Nothing else without DECISIONS.md entry.
- **LangGraph langsmith**: `LANGSMITH_TRACING=false` and `LANGCHAIN_TRACING_V2=false` enforced (container env *and* `conftest.py`). No `BaseChatModel`. `LLMProvider` is the model interface.
- **All SQLite through `harness/store/`**, and never split one of the three §5.1 transaction contracts.
- **Secrets**: never log/store; detector rejects inputs, redacts observations, density cutoff.
- **Structured LLM output only** via `response_format json_schema`; never parse JSON out of prose.
- **Artifact-memory**: deterministic, closed. `[artifact_memory]` config narrows, never widens. New types need DECISIONS.md.
- **No model prose reaching memory**: proposal schema has no free-text field; values from verified receipts only.
- **Respect §9 stop lines**; never build ahead of a spec or gate.

## Answering questions about this codebase

- **Never assert from the module map alone.** Read the code that decides, not the code that mentions; cite `file.py:line` for anything asserted about behavior.
- **Keep read and inferred in different voices.**
- **Two sites before answering, for anything cross-layer** — any invariant with more than one enforcement site, either flow, or a stop-line judgment.
- **The `events` table answers "is this working"; the source tree does not.**

## Debugging and repair

- **Diagnose to the fault, not the symptom** — name the wrong mechanism and the evidence (a failing test, an `events` row, a log line) first.
- **Every repair stops for a remove / repair / augment decision before code is written.** Say which fits and why, and ask. One decision covers a set of identical faults, never merely similar ones.
- **Prefer removal when the mechanism should not exist.**
- **Never add a code path to keep a broken one alive** — no flag, fallback, special case, or parallel implementation without an explicit yes.
- **Red before green for fixes too.** Say what was removed, in `PROGRESS.md` and in `DECISIONS.md` if it touched spec-governed behavior.

## Readability

Leave code more readable than you found it. Human engineers must be able to read, understand, and modify this codebase without verbal explanation.

- **Names carry the meaning.** Module, function, and variable names must be self-explanatory. If a reader needs a comment to know what something does, rename it.
- **Functions fit in your head.** A function that does two things is two functions. Split along natural type boundaries (protocol dispatch, shared post-processing) rather than arbitrary line counts.
- **Group and document implicit state.** TypedDicts, large config objects, and shared state types must group their fields by source/owner with comment headers. A reader should know which component writes a field without reading every caller.
- **Factor near-duplicates.** Two functions with 90% identical bodies become one shared helper with the difference parameterized. The wrapper names the difference; the helper names the shared contract.
- **Type the boundaries.** Every public function has full type annotations on arguments and return. `Any` is acceptable for genuinely polymorphic data, not as a shortcut for "I didn't check."
- **Comments explain why, not what.** Cite the incident, the constraint, or the ruling out. Do not narrate the code. If there is no why, there is no comment.
- **Imports show the layering.** A reader should be able to infer the dependency direction from the import block. Circular imports are a design problem, not an import-order problem.

## Behavior worth knowing before diagnosing

- A chat turn offers the eight local builtins in `router/rules.py:CHAT_TOOLS` and nothing external, ever; `gateway._admit` admits an external call only against a dispatched task action. External tools live in the task loop, which chat starts via `start_task`.
- **Prompt capabilities compose; do not select between them.** Add a capability, add a clause — an `if/elif` over clauses silently drops one.
- One tool call per decision, asked again after each result; `CONTROL_SCHEMA` allows one `tool_id`.
- **Enumerate the stop set, never the go set** — a status nobody thought of must default to waiting.
- **Ask what a limit counts: state or history.** A concurrency bound filters `TERMINAL_STATUSES`.
- `tools/egress.py` constrains our HTTP client, not the machine; the container runs `network_mode: host`, so a spawned process is outside every one of our boundaries but the sandbox.
- **A prompt change is not done until probed live** (`pytest -m live tests/live/test_chat_probes.py`), against a context carrying core memory *and* retrieval.

## Before enabling a feature

Answer four questions: what new thing can the system do; what must never happen because of it; which tests prove those boundaries; how it recovers when it fails halfway. Adding a migration, tool, job kind, or config section: the `extend-nous` skill has each registration point.

## Phase posture

| Phase | Status |
|---|---|
| 8 lifecycle | enabled 2026-08-17 |
| 9 grants | live, gate waived 2026-08-05 |
| 10 | unbuilt — do not build |
| 11 initiative | live 2026-08-07 |
| 12 reflective | building, gate waived 2026-08-21, lands dormant |
| 13 engineering | on 2026-08-18, zero project rows |
| Mobile MB1–9 | built; ceremonies pending |

Load `phase-posture` skill and that spec's §9 before writing in a phase's scope.

## Tests

Use `run-tests` skill. Read `CLAUDE.md` in test directories before adding tests. Write acceptance tests before code.

## Milestones

Strict order within phase. After each: paragraph in `PROGRESS.md`, deviations in `DECISIONS.md`, record in `build_history/phase<n>/`. Commit as `M<n>: <summary>`. Review `RISKS.md` at each phase gate. Versioning: `docs/project/VERSIONING.md`; session model/effort: `docs/project/SESSION_POLICY.md`.

## Environment

- `uvicorn harness.api.app:app --port 8321`
- REPL: `python -m harness.cli.chat`
- Logs are stderr only; the `events` table is the durable audit record.
- Harness must start and pass all offline tests without model servers.
- Deployment/operations: `operate-nous` skill.
