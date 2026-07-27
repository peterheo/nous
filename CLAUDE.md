# CLAUDE.md — Local Assistant Harness (Nous)

## What this is
A local-first personal assistant with durable memory: single user, single
SQLite database, one llama.cpp-served model. Work proceeds in spec-governed
phases with numbered milestones (M1, M2, …). History, dates, and rationale
live in `docs/project/DECISIONS.md`, `docs/project/PROGRESS.md`, and
`build_history/` — this file records only what governs work now.

## Current status
- **Built and verified:** Phases 1–8 (M1–M33), Phase 9 M34–M35, artifact
  memory, Stage D (verified answer claims), and LangGraph Stages 1–2 as the
  durable, interruptible agent-iteration orchestration runtime. LangGraph
  migration Phases 3–4 are also built: approval interrupts and bounded parallel
  loading of the three existing context inputs, with one model-bearing branch.
- **Live (changes touch real behavior, not a dormant path):**
  - Passive ingestion — `[ingest].enabled = true`, two operator-registered
    MCP sources (`exa-documents`, `calendar-events`), each scoped by an exact
    per-tool allowlist. Widening an allowlist is an operator-recorded act.
  - Artifact memory — `[artifact_memory].enabled = true`. Deterministic
    projection of calendar-action receipts into episodic memory; no model
    call on that path.
  - Scheduled origination — `[schedules].enabled = true`.
- **Dormant (do not enable without the recorded preconditions):**
  - Phase 8 lifecycle — `[lifecycle].enabled = false`. Entry was by operator
    waiver, so re-measuring the waived evidence and confirming every
    placeholder threshold in DECISIONS.md is a hard precondition of enabling.
  - Phase 9 grants — `[grants].enabled = false`, zero grant rows.
  - Stage D answer distillation — `answer_distillation_enabled = false`,
    shadow true. Enabling is two steps: switch on with shadow left true,
    review `answer_claim_shadow` events, then set shadow false. No shortcut.
- **Gated — MUST NOT be built:**
  - Phase 4 Part II: each item needs its §7 metric trigger, attribution
    test, and recorded spec amendment first.
  - Phase 9 M36–M37: gated until scheduled origination shows ≥30 clean
    unattended fires with zero attributed incidents, ≥14 days of M35
    corrections data exist (no earlier than 2026-08-08), and the §6.1
    shape-mismatch question in RISKS.md is resolved in DECISIONS.md. Until
    M36 ships, Phase 9's two §0.2 amendments are inoperative: external
    mutations keep `confirmation_policy: "always"` and scheduled
    confirmation-gated actions park.
  - Phases 10–12 (M38–M48 reserved): ratified as specs only. No code until
    each phase's §0 entry gate passes (or a recorded operator waiver) and
    its governance milestone (M38/M42/M46) re-ratifies its thresholds
    against real evidence — the document ratification did not discharge
    those milestones. Phase 10 additionally requires Phase 9 built, green,
    and production-proven.
  - Plan Stages C and E of the tool/answer-memory plan are unbuilt; plans
    carry no normative authority, and extending a shipped plan feature needs
    a DECISIONS.md entry (as Stage D got).

## Repository layout
- `docs/specs/` — normative build specs; `docs/specs/drafts/` holds the
  unratified mobile draft.
- `docs/design/` — rationale docs (`cognitive_agent_harness_design_v*`,
  `DESIGN_*` notes). Rationale only, never normative.
- `docs/gates/` — generated phase-posture reports (`PHASE*_GATES.md`).
- `docs/operations/` — operations plans.
- `docs/plans/` — implementation plans for non-phase work. Plans are not
  specs: no MUST/MUST NOT authority, no stop-line amendments.
- `docs/project/` — living records: `RISKS.md`, `DECISIONS.md`, `PROGRESS.md`.
- `build_history/` — per-phase planning/implementation/verification records.

## Authority order
1. `docs/specs/BUILD_SPEC.md` (Phases 1–2) and `BUILD_SPEC_PHASE3.md` …
   `BUILD_SPEC_PHASE12.md`, each normative for its own phase's scope only.
   MUST/MUST NOT are binding. Each spec's §0 entry gate governs whether its
   code may be written, and a later spec overrides earlier text only through
   the stop-line amendments its §0.2 names exhaustively — every bullet not
   named there remains in force. Phases 7, 8, and 12 amend zero stop lines.
2. `docs/design/cognitive_agent_harness_design_v7.md` — rationale and
   background only (v6 and v5 are retained historical snapshots).
3. This file — working conventions.

## Workflow
- Milestones proceed strictly in order within a phase; a milestone is done
  only when its acceptance tests pass. Write the acceptance tests before the
  code.
- Test scope by change type (DECISIONS.md 2026-07-21):
  - Ordinary feature/fix/refactor: run only the tests exercising the
    affected behavior plus `ruff check .` on touched files. Always include
    any regression test that guards the path you are editing.
  - Full offline `pytest -q` + `ruff check .` + `ruff format --check .` is
    required only at release ceremonies: milestone acceptance, phase-gate
    regeneration, and version updates. These are non-negotiable.
- After each milestone: full suite green, update `PROGRESS.md` (one
  paragraph), record any spec deviation in `DECISIONS.md`, and leave a
  record under `build_history/phase<n>/` (`planning/`, `implementation/`,
  `verification/` as applicable). Live verifications get their own file
  under `verification/`.
- At each phase gate, review every row in `docs/project/RISKS.md` alongside
  the Phase 4 §7 sophistication ledger.
- Commit per milestone with message `M<n>: <summary>`.

## Model and effort
These are Claude Code session settings, not harness settings — the model Nous
itself runs is the llama.cpp endpoint under Environment notes and is unaffected
by anything here. Pick model and effort once per session with `/model`;
switching models mid-session invalidates the prompt cache, so finish the current
coherent stage and start a fresh session rather than switching partway. Use the
lowest effort that reliably satisfies the task, and raise it for interacting
invariants, durable contracts, or hard verification — not for file count or
diff size.

Default is Opus 5 at `high` — one step below Claude Code's `xhigh` default,
deliberately. Opus 5's `low`/`medium` are unusually strong and are the primary
cost lever here: prefer stepping effort down over stepping the model down,
since a model swap costs the cache and often a second pass. Fast mode (`/fast`)
is Opus 5 at roughly double the token cost for latency only — leave it off
unless a human is waiting. Haiku 4.5 takes no effort setting.

| Project task | Model | Effort |
| --- | --- | --- |
| Milestone implementation — acceptance tests first, then the code | Opus 5 | `high` |
| Anything on a durable-contract path: the three §5.1 transaction contracts, `harness/store/`, the LangGraph agent runtime, secrets/egress, grants, schedules | Opus 5 | `xhigh` |
| Spec reconciliation: §0 entry gates, §9 stop lines, §0.2 amendments, DECISIONS.md entries, phase-gate reports | Opus 5 | `xhigh` |
| Cross-layer or intermittent debugging: task death, worker crashes, live-verification failures | Opus 5 | `xhigh` |
| Ordinary fix or refactor plus its scoped tests; focused review of a bounded diff | Opus 5 | `medium` |
| Records and docs: PROGRESS.md paragraphs, `build_history/` records, RISKS.md rows | Sonnet 5 | `medium` |
| Read-only orientation: locating code, test inventory, dependency mapping | Sonnet 5 | `low`–`medium` |
| Mechanical work: `ruff format`, lockfile regeneration, exact renames, log extraction | Haiku 4.5 | n/a |

- Start at `high` when classification is uncertain; escalate to `xhigh` only on
  a matching row or after a focused pass leaves constraints unresolved. `max`
  only by explicit request, for one hard problem after `xhigh` fell short.
- Never let Haiku or a cheap pass own verification for a milestone, a stop-line
  judgment, or a durable-contract change. Whoever owns the change owns its
  verification — a cheaper model is not a saving if its output needs a second
  Opus pass.
- Subagents inherit the parent's model unless the `model` parameter overrides
  it. Run read-only exploration on Sonnet 5, keep spawn counts at one, and hand
  each a self-contained packet (paths, invariants, commands, acceptance
  criteria) rather than session history.
- The workflow's test gates are real acceptance criteria, not self-verification
  prompting: run them, and do not add extra double-checking passes on top.

## Commands
- Test (day-to-day): `pytest -q path/to/test_file.py` or `pytest -q -k <expr>`
- Test (full offline suite, release ceremonies): `pytest -q` — never requires
  a running model. Test-suite audit notes: `TEST_SUITE_MAINTENANCE.md`.
- Live smoke (optional, needs servers): `pytest -q -m live`
- Lint: `ruff check .` and `ruff format .`
- Run: `uvicorn harness.api.app:app --port 8321`
- Chat REPL: `python -m harness.cli.chat` (`--partition personal|work`;
  operator surface only)
- Memory CLI: `python -m harness.cli.memory --help`
- Lifecycle CLI: `python -m harness.cli.lifecycle --help`
- Grants CLI: `python -m harness.cli.grants --help` — read-and-record only;
  grant creation is M36 and gated.
- Jobs CLI: `python -m harness.cli.jobs --help` — store-only and
  operator-only; requeue has no HTTP surface by design.
- Deployment health: `sh deploy/check-nous.sh`; `GET /health` reports worker
  liveness, crash count, and queue depth.
- Logs: stderr only, level from `NOUS_LOG_LEVEL` (default WARNING). The
  events table stays the durable audit record.
- Image dependencies: the Dockerfile installs `requirements.lock`
  (hash-pinned) then `pip install --no-deps -e .`. Regenerate with
  `uv export --no-dev --no-emit-project -o requirements.lock` whenever
  `uv.lock` changes, and commit both together.

## Versioning
A version update bumps `version` in `pyproject.toml`, committed and tagged
`vX.Y.Z`, and requires the full offline suite green plus regeneration of
every phase-gate posture report before the tag lands. Pre-1.0 semver:
- **PATCH**: fixes, refactors, doc/test-only changes; no external-behavior or
  durable-contract change. Most commits are patch-level and don't bump.
- **MINOR**: a new backward-compatible capability reaches "done" — a phase
  completes its gate, a new tool ships, or a dormant feature is enabled
  (remaining dormant switches: `[lifecycle]`, `[grants]`).
- **MAJOR**: a breaking change to a durable contract — SQLite schema, the
  three inviolable transaction contracts, the HTTP API, or a stop-line
  amendment changing external-action posture.

Accumulate work on a branch and cut the bump at a coherent release boundary.

## Hard rules
- Dependency allowlist: fastapi uvicorn httpx pydantic sqlite-vec pytest
  pytest-asyncio ruff, plus `mcp` (importable only under `harness/mcp/`) and
  `langgraph` (importable only under `harness/agent/`, with `langchain_core`;
  ratified and Stages 1–2 built 2026-07-26). Nothing else without a DECISIONS.md
  entry.
  `langgraph` is not one package — it pins 23 transitive distributions,
  including `langsmith`, whose default destination is
  `api.smith.langchain.com` and which imports `requests`, a second HTTP stack
  that does not route through `harness/tools/egress` and so inherits neither
  the host allowlist nor DNS pinning. So the dependency MUST NOT land before
  these do, in the same commit: `LANGSMITH_TRACING=false` and
  `LANGCHAIN_TRACING_V2=false` set explicitly in the container env and in
  `conftest.py` (never left to defaults), an offline test asserting no egress
  outside the configured llama.cpp endpoints, exact pins in
  `requirements.lock`, and the `tests/m18` AST import-scan generalized to
  confine `langgraph`/`langchain_core` to `harness/agent/`. `LLMProvider`
  stays the model interface: no `BaseChatModel`, no langchain provider package.
- All SQLite access goes through `harness/store/`. No raw SQL elsewhere.
- The three transaction contracts in BUILD_SPEC §5.1 (turn commit,
  supersession, deletion) are inviolable — never split them.
- Never log or store secret values; the secrets detector rejects inputs and
  memory writes and redacts tool observations in place (re-scan backstop,
  >10-redaction density cutoff); events record only the pattern name.
- Structured LLM output only via `response_format json_schema`; never parse
  JSON out of free text.
- Respect every spec's §9 stop lines and never build ahead of a spec or its
  entry gate (see Current status for what is gated). Ingestion occurs only
  inside dispatched task actions, external content is inert data, and
  external memory has no automatic path over human facts or into core.
- Artifact-memory distillation stays deterministic and closed. Its eligible
  set is a hardcoded allowlist in two places that MUST agree: the
  `{None, "calendar_event"}` check in `harness/tools/registry.py` and the
  tool-name tag in `harness/mcp/manager.py`. `[artifact_memory]` config
  narrows that set, never widens it. New artifact types or an LLM-backed
  projector need a DECISIONS.md entry first; no tool may opt itself into
  memory through its own output.
- Answer claims verify values, not citations. The model never supplies prose
  that reaches memory: the proposal schema has no free-text field, stored
  values are rendered by `harness/memory/answers.py` from the verified
  receipt field, and only numbers, booleans, and timestamps are citable. Do
  not add a string kind, a prose field, or a span-only check. There is no
  non-injectable fallback: the `memories` CHECK in `0006_ingest.sql`
  requires `injection_allowed = 1` on every non-external row.
- Phase 8: no automatic memory deletion for any lifecycle reason, no
  model-initiated contradiction resolution, no partition context from model
  output or retrieved content, digests are pull-only, no ranking change
  while `[lifecycle].enabled = false`.
- Phase 9 (in force now that M35 exists): eligibility never creates, widens,
  or reinstates a grant; no trust transfer across tools, shapes, or servers;
  no grant/ledger state in model context, tool descriptions, or
  observations; no wildcard, regex, or open-ended shapes; no shape or budget
  edit-in-place. The ledger is computed from receipts and corrections at
  read time and is never self-reported by the model.
- Phases 9–12 §0.2 amendments are inoperative text until each phase's
  machinery is built and operator-ratified: external mutations keep
  `confirmation_policy: "always"`, scheduled confirmation-gated actions
  park, push notices carry template name and status only, and tasks
  originate only from explicit requests or ratified schedules.
- Tests use `llm/fake.py` and a temp DB. Never call real endpoints in the
  default suite.

## Environment notes
- Generation server (llama.cpp, OpenAI-compatible): http://peter-sys:11235
  (systemd unit `llama-gen.service`)
- Embedding server (llama.cpp --embedding, CPU GGUF): http://peter-sys:8888
  (systemd unit `llama-embed.service`)
- Both are external processes; the harness must start and pass all offline
  tests without them. The production harness runs in the `nous` Docker
  container (compose project in this directory); rebuilding the image is
  part of deploying any harness or `servers/` change.

## For Claude
Follow these guidelines when you are working:

- Keep responses focused, brief, and concise. Keep disclaimers and caveats short, and spend most of the response on the main answer. When asked to explain something, give a high-level summary unless an in-depth explanation is specifically requested.
- Before your first tool call, say in one sentence what you're about to do. While working, give a brief update only when you find something important or change direction. When you finish, lead with the outcome: your first sentence should answer "what happened" or "what did you find," with supporting detail after it for readers who want it.
- Match the length of written documents to what the task needs: cover the substance, but do not pad with filler sections, redundant summaries, or boilerplate.
- Deliver what was asked, at the scope intended. Make routine judgment calls yourself, and check in only when different readings of the request would lead to materially different work. If the request seems mistaken or a better approach exists, say so in a sentence and continue with the task as asked rather than quietly narrowing, widening, or transforming it. Finish the whole task, and stop short of actions that are clearly beyond what was asked.
- Delegate to a subagent only for large tasks that are genuinely independent and parallelizable, such as a wide multi-file investigation. Do not delegate work you can finish yourself in a handful of tool calls, and do not use subagents to verify or double-check your own work. If one subagent can complete the task, use one rather than several, and keep spawn counts low.
- Only correct an earlier statement when the error would change the user's code, conclusions, or decisions. State corrections plainly and briefly, then continue the task. For slips that change nothing for the user, make the fix and move on without noting it.
