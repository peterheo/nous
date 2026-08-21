# CLAUDE.md — Nous (local assistant harness)

Single user, single SQLite database, one llama.cpp-served model, durable memory.
Work proceeds in spec-governed phases with numbered milestones (M1, M2, …).
History, dates, and rationale live in `docs/project/DECISIONS.md`,
`docs/project/PROGRESS.md`, and `build_history/`.

## Authority order

1. `docs/specs/BUILD_SPEC.md` (Phases 1–2) and `BUILD_SPEC_PHASE3.md` …
   `BUILD_SPEC_PHASE13.md`, each normative for its own phase's scope only.
   MUST/MUST NOT are binding. Each spec's §0 entry gate governs whether its code
   may be written, and a later spec overrides earlier text only through the
   stop-line amendments its §0.2 names exhaustively — every bullet not named
   there remains in force. `BUILD_SPEC_PHASE13.md` §0.2 names four bullets
   across three specs — Phase 4 §9 and Phase 5 §0.2's restatement of it, Phase
   12 §0.1 and §9 — and no others; it is the only spec that amends another
   spec's *amendment*, which it must, because amending Phase 4 §9 alone would
   leave Phase 5's restatement standing. `BUILD_SPEC_MOBILE.md` sits at this level too but is
   not a phase: it is normative for mobile-interface scope only and governs two
   codebases — MB1–MB2 here, MB3–MB9 in `nous-mobile`. Its §0.2 amends seven
   of its *own* §9 lines (four 2026-08-09, one 2026-08-15, one 2026-08-16, one
   2026-08-18) and no other spec's, ever.
2. `docs/design/cognitive_agent_harness_design_v7.md` — rationale only.
3. This file and the skills beside it — working conventions.

Governance changes are the operator's call. State a spec conflict once, then
execute the decision through the M17 amendment pattern.

## Where things are

```
harness/
  api/          FastAPI app and routers; services.py = the runtime graph
  agent/        bounded durable task loop — loop.py (entry) → graph.py
                (LangGraph orchestration) → execution.py (the work per node)
  store/        ALL SQLite. One module per table family. migrations/*.sql
  tools/        registry (specs + schema validation) → gateway (the execution
                boundary) → egress (deny-by-default HTTPS) / builtin / write
  memory/       extraction, retrieval (FTS+vector RRF), secrets, sensitivity,
                lifecycle, contradiction, answers, artifacts, consolidate
  llm/          client.py (the only model boundary) + fake.py (every test)
  mcp/          the only package that may import the MCP SDK
  jobs/         idle-gated background worker; handlers.py maps kind → coroutine
  context/      assemble.py — the cache-aware block order and budget
  router/       pure rules, never calls a model
  grants/       Phase 9 argument shapes, granting, trust ledger
  (code)        Phase 13 lives in existing packages: store/code_projects.py,
                tools/code.py (edit_file), tools/sandbox.py (the ONLY module
                that spawns a model-authored command), tools/vcs.py
                (harness-initiated git, fixed argv), agent/snapshot.py, the
                root selection in tools/gateway.py, cli/code.py
  initiative/   Phase 11 message classes and composition (dormant)
  ingest/       passive ingestion pipeline + deterministic containment
  schedule/     cron subset parser + firing decision
  eval/         golden set, latency replay, corpus/review/relevance operator
                tools; the retired phase-gate generators are in git history
  cli/          one module per operator surface; chat.py is the REPL
```

`docs/specs/drafts/` is unratified. `docs/plans/` holds implementation plans for
non-phase work and is **not** normative — no MUST/MUST NOT authority, no
stop-line amendments.

## The two flows

**Chat turn** (`api/routers/chat.py`, synchronous):
`decide()` (pure rules) → optional retrieval (2 s deadline over
embed+FTS+KNN+fusion only; the relevance judge runs *outside* it, fail-open) →
`assemble_messages` in the fixed block order → one structured control call →
up to `[chat].max_tool_rounds` tool rounds through the gateway → one plain
final call → atomic turn commit → extraction job enqueued. A `start_task`
decision originates a task and, when `[chat].inline_task_wait_s` is set, waits
for it — releasing the idle gate, since `/chat` holds it and the worker needs
it — then feeds the settled row back as an untrusted observation for one more
round. It never drives the agent iterations itself.

**Agent iteration** (`agent/loop.py`, background worker):
`run_iteration` → checkpointed LangGraph (`agent/graph.py`) → per-node work in
`agent/execution.py`: budget check, criterion evaluation, decision production
against `DECISION_SCHEMA`, write preconditions, gateway dispatch, receipt
envelope, ingestion of the completed action, reschedule. Task status moves only
through `store/tasks.py:LEGAL_TRANSITIONS`; terminal statuses are
`completed/failed/cancelled/expired`.

Startup reconciliation for non-terminal tasks lives in `agent/recover.py`.

## Answering questions about this codebase

Analysis carries the same evidence burden as repair. A claim about runtime
behavior is a diagnosis, and an undefended one is a guess with confidence
attached.

- **Never assert from the module map alone.** If the deciding code hasn't been
  read *in this session*, read it before stating what it does — but don't
  re-read what is already in context to perform diligence.
- **Read the code that decides, not the code that mentions.** Grep locates
  candidates; it never establishes behavior. Module docstrings are load-bearing
  here and generally accurate, so the first paragraph of a module beats grepping
  it — but that is where a hypothesis starts, not where an answer ends.
- **Keep read and inferred in different voices.** "I read
  `tools/gateway.py:_admit`" and "I haven't opened it, inferring from the
  invariant table" are different claims and must not sound alike. Cite
  `file.py:line` for anything asserted about behavior.
- **Two sites before answering, for anything cross-layer.** Any invariant with
  more than one enforcement site (see *Traps*), either of the two flows, or a
  stop-line judgment: find the second site first. A single-site answer to a
  two-site question is wrong even when the first site is read correctly.
- **When the read budget isn't there, say what would settle it** rather than
  picking the likely branch. A slow answer is cheaper than a retraction.

## Invariants and the code that owns them

| Invariant | Enforced in |
|---|---|
| Three transaction contracts (turn commit, supersession, deletion) — never split | `store/sessions.py`, `store/memories.py` |
| Legal task transitions only | `store/tasks.py:LEGAL_TRANSITIONS` |
| Tool authorization, confirmation, idempotency, receipts | `tools/gateway.py` (`_admit`, `execute`, `verify_action`) |
| Deny-by-default egress + DNS pinning | `tools/egress.py` |
| No secret ever logged or stored | `memory/secrets.py`, `tools/observation.py` |
| Structured output only, never JSON out of prose | `llm/client.py:chat_structured`, `agent/schema.py` |
| Artifact-memory allowlist (two places that MUST agree) | `tools/registry.py` `{None, "calendar_event"}` + `mcp/manager.py` tool-name tag |
| Answer claims verify values, not citations | `memory/answers.py` |
| External memory can't reach core or override human facts | `ingest/containment.py`, `memories` CHECK in `0006_ingest.sql` |
| Companion tokens reach only classed routes, deny-by-default | `api/dependencies.py:COMPANION_ROUTES` |
| Feedback is a fix list, never trust evidence, until escalated | `store/feedback.py`, `store/grants.py:record_correction_in_transaction` |
| A reply is visible to a client only after it is durable | `api/routers/chat.py`, `store/sessions.py:commit_turn` |
| Import confinement (langgraph/langchain_core → `harness/agent/` only; mcp → `harness/mcp/` only) | `tests/security/test_import_confinement.py` |
| A tool path stays inside its root, and never mutates a protected one | `tools/gateway.py:resolve_workspace_path` (one site; validation and execution take the same root) |
| A project root is operator-registered, lands disabled, and the protected floor cannot be lowered | `store/code_projects.py` |
| A model-authored command runs only inside the sandbox, with no network, or not at all | `tools/sandbox.py` (`available` gates registration; there is no fallback) |
| A project task branches before its first mutation, or fails | `agent/snapshot.py:ensure_snapshot`, `graph._project_preconditions` |
| Nothing auto-reverts, merges, pushes, or deploys | `tools/vcs.py` has no such function; `reset_hard` is operator-invoked |

## Hard rules

- **Dependency allowlist**: fastapi uvicorn httpx pydantic sqlite-vec pytest
  pytest-asyncio ruff, plus `hypothesis` and `pytest-cov` (dev-only, tests
  only), `mcp` (importable only under `harness/mcp/`), and `langgraph` with
  `langchain_core` (importable only under `harness/agent/`). Nothing else
  without a DECISIONS.md entry.
- **LangGraph's langsmith tail**: it imports `requests`, a second HTTP stack
  bypassing `harness/tools/egress` and so inheriting neither the host allowlist
  nor DNS pinning. In force: `LANGSMITH_TRACING=false` and
  `LANGCHAIN_TRACING_V2=false` set explicitly in the container env and in
  `conftest.py` (never left to defaults), the offline no-egress test, exact pins
  in `requirements.lock`, and the AST scan. `LLMProvider` stays the model
  interface — no `BaseChatModel`, no langchain provider package.
- **All SQLite access goes through `harness/store/`.** No raw SQL elsewhere, and
  never split one of the three §5.1 transaction contracts.
- Never log or store secret values; the detector rejects inputs and memory
  writes and redacts tool observations in place (re-scan backstop,
  >10-redaction density cutoff); events record only the pattern name.
- Structured LLM output only via `response_format json_schema`; never parse JSON
  out of free text.
- Artifact-memory distillation stays deterministic and closed. `[artifact_memory]`
  config narrows the eligible set, never widens it. New artifact types or an
  LLM-backed projector need a DECISIONS.md entry first; no tool may opt itself
  into memory through its own output.
- The model never supplies prose that reaches memory: the proposal schema has no
  free-text field, stored values are rendered by `memory/answers.py` from the
  verified receipt field, and only numbers, booleans, and timestamps are
  citable. No string kind, no prose field, no span-only check. There is no
  non-injectable fallback: the `memories` CHECK in `0006_ingest.sql` requires
  `injection_allowed = 1` on every non-external row.
- Respect every spec's §9 stop lines; never build ahead of a spec or its entry
  gate. Ingestion occurs only inside dispatched task actions, external content
  is inert data, and external memory has no automatic path over human facts or
  into core.

## Phase posture

| Phase | Status | Stop lines |
|---|---|---|
| 8 lifecycle | built; **enabled 2026-08-17** (`[lifecycle].enabled = true`), waiver re-validation discharged in DECISIONS.md — `volatile_horizon_days` replaced 30 → 7, three thresholds retained provisional | spec §9 |
| 9 grants | live; gate waived 2026-08-05 | spec §9 |
| 10 | unbuilt — amendments inoperative | do not build |
| 11 initiative | live 2026-08-07, one class ratified; relay delivery with content ratified 2026-08-09 (§0.2), adapter rebuild pending | spec §9 |
| 12 reflective governance | building; gate waived 2026-08-21 — items 2 (≥30-day clerical burden, clock started the same day) and 3 (no §7 trigger has ever fired) unmet. Amends **zero** stop lines (§0.2 is empty); lands dormant (`[reflection].enabled = false`, zero watch rows); threshold re-ratification owed before enablement | spec §9 |
| Mobile MB1–MB4 | built 2026-08-08; MB5 voice + hardening implemented, physical ceremonies pending | `BUILD_SPEC_MOBILE.md` §5.1, §9 |
| Mobile MB6 | built 2026-08-09 — no pairing (build-time credential), conversation sessions, interface rebuild; ceremonies pending | `BUILD_SPEC_MOBILE.md` §0.2, §6.5a, §9 |
| Mobile MB7 | built 2026-08-09 — app creates tasks (`POST /task`, already companion-classed); no harness change, §0.2 untouched | `BUILD_SPEC_MOBILE.md` §5.1, §9 |
| Voice I/O | harness + mobile implementation in working trees; app offline green, harness contract/live gates pending | `BUILD_SPEC_MOBILE.md` §5.4, §9 |
| Mobile MB8 | built 2026-08-15 — harness + CLI live-verified; app half offline green, device spike owed | `BUILD_SPEC_MOBILE.md` §9, `BUILD_SPEC.md` §6.1 |
| Mobile MB9 | built 2026-08-15, app-side only — the in-flight conversation moves above the navigator so a tab switch or auto-lock no longer discards it. In memory only; a cold launch is still a new session. No route, no harness change, §0.2 untouched | `BUILD_SPEC_MOBILE.md` §6.2, §9 |
| Companion scope | widened 2026-08-18 — memory, ingestion, grants, and lifecycle/initiative review are companion-classed, reads and writes. The seventh §0.2 amendment; `POST /grants/corrections` and the initiative *class* routes stay operator-only, as do `/mcp/*`, `/code/*`, `/schedule*`, `/template*`. Harness only — no app screens yet | `BUILD_SPEC_MOBILE.md` §5.1, §0.2 |
| Fix list | built 2026-08-16 — `/wrong` and the app file feedback; escalation into Phase 9 evidence stays operator-only. `POST /feedback` is the sixth §0.2 amendment | `BUILD_SPEC_MOBILE.md` §5.1, §0.2 |
| 13 engineering | ratified 2026-08-16, M49–M53 built and deployed 2026-08-17. M54's offline half landed 2026-08-18 (escalation extension, `PHASE13_GATES.md`: OFFLINE PASS). **Switched on 2026-08-18** (`[code].enabled = true`, `/health` reports `code.sandbox: true`) with **zero project rows** — registering a root and enabling it are two further operator acts, and the §8.1 live ceremony is what closes the phase | `BUILD_SPEC_PHASE13.md` §9 |

Before writing or enabling anything in a phase's scope, load the
`phase-posture` skill and that spec's §9.

## Before enabling any new feature

Answer four questions — precise answers usually make the required development
and testing scope self-evident:
1. What new thing can the system now do?
2. What must never happen because of it?
3. Which tests prove those boundaries?
4. How will the system recover when it fails halfway through?

Adding a migration, a tool, a job kind, or a config section: the `extend-nous`
skill has each registration point and what it rejects.

## Debugging and repair

- **Diagnose to the fault, not the symptom** — name the wrong mechanism and the
  evidence (a failing test, an `events` row, a log line) before proposing
  anything. A repair proposed from a guess is a guess with code attached.
- **Every repair stops for a remove / repair / augment decision** before code is
  written: say which fits and why, and ask. A wrong comparison operator is not
  exempt. One decision covers a set of identical faults, never merely similar
  ones.
- **Prefer removal when the mechanism should not exist** — code serving an
  abandoned approach, a second path beside an existing one, a workaround for a
  since-fixed bug, a guard whose condition can never fire. Deleting these beats
  correcting them; a fix layered on such a mechanism hides the fault and
  enlarges what must stay correct.
- **Never add a code path to keep a broken one alive.** No flag, fallback,
  special case, or parallel implementation without that explicit yes — every
  added branch is a branch the specs, the tests, and the invariant table must
  keep covering.
- **Red before green for fixes too.** A repair that can't be made to fail on
  demand hasn't been located yet.
- **Say what was removed** — in the `PROGRESS.md` paragraph, and in
  `DECISIONS.md` if it touched spec-governed behavior.

## Traps worth remembering

- The two artifact-memory allowlists drift silently — change both.
- A retrieval deadline that swallows a generation call reads to the user as
  "memory only works when I complain". Keep judges out of the deterministic
  deadline.
- Recovery messages and denials must name the legal alternative. A refusal that
  only said "call the tool" has already caused a real external write.
- A truncation or coverage flag that can never fire turns "I saw part of the
  window" into a confident wrong answer. Prove the flag can fire.
- A refusal that promises a criterion-only revision keeps its receipts needs
  code enforcing it — `completed_steps: []` once landed beside five real
  calendar writes.
- Session continuity is opt-in. A shell that mints a new session per launch
  starves `[PRIOR TASK CONTEXT]` and looks exactly like a loop defect.
- A chat turn offers the eight local builtins in `router/rules.py:CHAT_TOOLS`
  on any non-smalltalk turn, and nothing external ever: the turn has no action
  row, and `gateway._admit` admits an external call only against a dispatched
  task action. "Nous can't search" is that boundary, not a broken
  `web_search` — external tools live in the task loop, which chat now starts
  for itself via `start_task`.
- **Prompt capabilities compose; do not select between them.** A turn can have
  local tools *and* task origination at once. The `if/elif` that picked one
  clause of three silently dropped the task instruction the day tools became
  universal, and production went straight back to "check a weather app" — the
  one sentence `NO_TOOLS_CLAUSE` was written to prevent. Add a capability,
  add a clause.
- **A model that cannot express what it wants writes it as prose.** Offered
  eight tools and asked for two at once, it emitted ```` ```tool_use ````
  blocks in its *reply text*: `CONTROL_SCHEMA` allows one `tool_id` per
  decision and gave it no way to say "both". The turn commits, nothing runs,
  and the audit shows only `turn_committed`. The fix was naming the mechanism
  and the failure mode together plus the sequencing rule — one call per
  decision, asked again after each result — not widening the schema.
- Before agreeing an external provider is at fault, measure our own layer — the
  secret detector once scored ordinary markdown links as credentials.
- **A repair that teaches one reader a distinction must find every reader.**
  2026-07-29 split the entropy families and taught `secrets.redact` and
  `observation._scrub`; `secrets.check` was left collapsing both into
  `high_entropy`, and `drop_redacted_results` was the one caller deciding
  drop-or-keep from `check`. So the family already declared harmless still cost
  a whole result — and for a provider returning *one* result, the whole call,
  then the evidence path its criterion cited, then the task. Ask which callers
  consume the vocabulary you just widened, especially any that make a
  destructive decision from a narrower one.
- **A failure reason the caller cannot act on buys nothing.** The gateway
  flattened every builtin error to `execution_error`, so ten reasons written to
  name the broken argument never arrived; `read_file` went 0 for 3 and once
  spent every round of a turn re-guessing. The flattening was still doing real
  work — exception text carries paths and provider bodies — so the fix is a
  closed vocabulary, not the message: name the fault, never with arbitrary
  text.
- **Count what a turn costs, not what it calls.** `get_current_time` returns
  what the prompt already states, so removing it from `CHAT_TOOLS` measured as
  a clean win — against `tool_started` counts, which went to zero. They went to
  zero because the model started answering "what time is it?" by *originating a
  durable task*: 13.7–16.7 s against 4.0–5.5 s, plus a worker slot and one of
  the session's originations. Removed and restored the same day. A tool whose
  result is already in the prompt is not thereby free to remove — price what
  replaces it, in tool calls *and* originations *and* wall clock.
- **Measure the baseline; do not assume it.** The same removal was first read
  as a regression, then as a win, then correctly as a regression, because the
  before-case kept being assumed instead of run. When a comparison matters,
  hold the database snapshot fixed and toggle one variable — a control run with
  the old schema restored is what proved the schema was not involved.
- **The chat turn repeats identical tool calls and nobody knows why yet.**
  Decisions decode greedily, so "the prompt did not move" was the obvious
  explanation — and it is *falsified*. Two fixes built on it both failed live:
  recording the turn's own call into context, and moving the observation after
  the current request so the result is freshest, measured even with an explicit
  "never repeat a call whose result is already above" in the window. Three
  byte-identical `read_file` decisions either way. Both were reverted. What
  holds is the guard: refuse to dispatch a repeated `(tool_id, arguments)` and
  hand back what it already has — which saves the tool call, never the
  generation call. The one unexplained clue is size: a short observation is
  followed by `respond`, a long one by a repeat. Start there, with a
  measurement, not a third hypothesis.
- **The events table answers "is this working" and the source tree does not.**
  Five tool-layer faults sat behind green tests, each proving the mechanism it
  had rather than the outcome it produced. `secret_detected` was 48% of all
  tool failures and nothing offline could have said so.
- **A prompt change is not done until it is probed live** (`pytest -m live
  tests/live/test_chat_probes.py`). Three shipped in one day with the suite
  green — the fake LLM answers what it was scripted to answer, so offline
  tests prove wiring and never wording.
- Probe a prompt change against a context carrying core memory *and* retrieval.
  A bare probe is easier than production and will approve wording that fails
  live: the no-tools clause passed one and still answered "check a weather app
  on your iPhone" — core memory talking.
- **A clause stating what the model cannot do expires the moment the turn can
  do it.** `AUTO_TASK_CLAUSE` opened "you cannot search, fetch, or act on the
  outside world inside this turn"; once the turn began waiting for the task,
  production reported the forecast its own task had just fetched, prefaced
  with "I cannot check live weather data directly." The system prompt is
  assembled before the turn knows what it will become — so a capability clause
  must describe both halves, including what to do when the observation
  arrives. It cannot be fixed from inside the observation: that block is
  untrusted and carries no authority by design.
- **Enumerate the stop set, never the go set.** The inline task wait listed the
  statuses to keep waiting through and omitted `waiting_for_tool` — the status
  a task holds for the length of *every* external call — so it broke mid-search
  and answered "still running" sixteen seconds before the answer landed. Say
  `TERMINAL_STATUSES` plus the two that need the human; then a status nobody
  thought of defaults to waiting, which degrades to a fallback rather than to a
  confident wrong answer.
- **A signal that costs something to send stops being sent.** Phase 9's
  `corrections` was already "mark this wrong" and could not become the fix
  list: recording one suspends any standing grant the action ran under and
  resets its evidence window, so a note about clumsy wording would have
  revoked authority earned over a fortnight. Feedback is therefore its own
  table, free to file, and escalation into the ledger is a separate operator
  act. Before reusing a record for a second purpose, ask what the first
  purpose *does* when a row lands — a table whose writes have consequences is
  not a place to take notes.
- **`tools/egress.py` constrains our HTTP client, not the machine.** A
  subprocess is not an HTTP client of ours, so the allowlist and DNS pinning
  simply do not apply to one — and the container runs `network_mode: host`, so
  a process that gets to spawn freely has the tailnet, the LAN, and the
  internet. `servers/docling_stdio.py` was written for exactly this and can
  monkeypatch `socket.connect` because it owns the Python process it launches;
  an arbitrary command needs an OS boundary instead. Phase 13's answer is
  `--unshare-all`, chosen so the egress stop line stays *unamended* rather than
  narrowed. When anything new spawns a process, ask which of our boundaries it
  is outside — usually all of them.
- **A containment you have not run is a design, not a boundary.** `bwrap` under
  Docker failed three times in a row, each with a different message needing a
  different flag: `seccomp=unconfined` for "No permissions to create new
  namespace", `apparmor=unconfined` for "Failed to make / slave",
  `systempaths=unconfined` for "Can't mount proc on /newroot/proc". Stopping at
  any one reads as "the sandbox is impossible". Two more only a probe finds:
  `--unshare-all` is load-bearing beyond the network because it implies
  `--unshare-user`, without which no namespace can be created unprivileged; and
  on a merged-`/usr` image `--ro-bind /bin /bin` shadows the symlink and
  `/bin/sh` vanishes, which reads as a permissions fault and is not one. Probe
  the containment before writing the spec that depends on it.
- **A bound that counts history starves whatever lives longest.** The chat
  origination cap compared `[chat].auto_task_max_per_session` against every
  task a session had ever created, terminal rows included, so three *settled*
  tasks blocked a conversation for the rest of its life. It surfaced on the
  phone and nowhere else: a §6.5a conversation session re-pins one
  `session_id` and runs hands-free until the human taps out, while a REPL
  churns sessions often enough to hide it. Eight live sessions were sitting at
  the cap with nothing running. Ask what a limit is counting — state or
  history. A concurrency bound filters `TERMINAL_STATUSES`; one that does not
  is a lifetime quota wearing a concurrency limit's name, and the interface
  holding sessions open longest is where it will be found first.

## Tests

Use the `run-tests` skill for binaries, scope, and the coverage map. Read the
`CLAUDE.md` in a test directory before adding a test there — each lists that
area's invariants, its stop list, and its budget; `tests/CLAUDE.md` carries the
leanness doctrine and the mocking rules. Write acceptance tests before the code;
a milestone is done only when they pass.

## Milestone bookkeeping

Milestones proceed strictly in order within a phase. After each one: one
paragraph in `PROGRESS.md` (newest first), any spec deviation in
`DECISIONS.md`, a record under `build_history/phase<n>/` (live verifications get
their own file under `verification/`). Commit per milestone as
`M<n>: <summary>`. At each phase gate, review every `RISKS.md` row alongside the
Phase 4 §7 sophistication ledger. Version bumps: `docs/project/VERSIONING.md`.

Model and effort for a Claude Code session: `docs/project/SESSION_POLICY.md`.
Pick once per session — switching mid-session invalidates the prompt cache.

## Environment

- Run: `uvicorn harness.api.app:app --port 8321`; chat REPL
  `python -m harness.cli.chat` (operator surface only).
- Logs are stderr only; the `events` table is the durable audit record.
- The model servers are external processes, and their llama-server flags are
  deployment, not spec-governed. **The harness must start and pass every
  offline test without them.**

Deployment, ports, container, logs, health, backups, the operator CLIs, and
dependency-lock regeneration: the `operate-nous` skill.
