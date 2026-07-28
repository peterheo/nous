# CLAUDE.md — Local Assistant Harness (Nous)

## What this is
A local-first personal assistant with durable memory: single user, single
SQLite database, one llama.cpp-served model. Work proceeds in spec-governed
phases with numbered milestones (M1, M2, …). This file records only what
governs work now; history, dates, and rationale live in
`docs/project/DECISIONS.md`, `docs/project/PROGRESS.md`, and `build_history/`.

## Authority order
1. `docs/specs/BUILD_SPEC.md` (Phases 1–2) and `BUILD_SPEC_PHASE3.md` …
   `BUILD_SPEC_PHASE12.md`, each normative for its own phase's scope only.
   MUST/MUST NOT are binding. Each spec's §0 entry gate governs whether its
   code may be written, and a later spec overrides earlier text only through
   the stop-line amendments its §0.2 names exhaustively — every bullet not
   named there remains in force. Phases 7, 8, and 12 amend zero stop lines.
2. `docs/design/cognitive_agent_harness_design_v7.md` — rationale only.
3. This file — working conventions.

## Current status
- **Built and verified:** Phases 1–8 (M1–M33), Phase 9 M34–M35, artifact
  memory, Stage D (verified answer claims), and LangGraph Stages 1–4 as the
  durable, interruptible agent-iteration orchestration runtime.
- **Live** (changes touch real behavior): passive ingestion
  (`[ingest].enabled`, two allowlist-scoped MCP sources — widening an
  allowlist is an operator-recorded act); artifact memory
  (`[artifact_memory].enabled`); scheduled origination (`[schedules].enabled`).
- **Dormant — do not enable without the recorded preconditions:**
  - `[lifecycle].enabled = false`. Entry was by operator waiver; re-measuring
    the waived evidence and confirming every placeholder threshold in
    DECISIONS.md is a hard precondition of enabling.
  - `[grants].enabled = false`, zero grant rows.
  - `answer_distillation_enabled = false`, shadow true. Enabling is two steps:
    switch on with shadow left true, review `answer_claim_shadow` events, then
    set shadow false. No shortcut.
- **Gated — MUST NOT be built** (check the phase spec's §0 before any work
  that touches these):
  - Phase 4 Part II: each item needs its §7 metric trigger, attribution test,
    and recorded spec amendment first.
  - Phase 9 M36–M37: gated on ≥30 clean unattended schedule fires with zero
    attributed incidents, ≥14 days of M35 corrections data (no earlier than
    2026-08-08), and the §6.1 shape-mismatch question in RISKS.md resolved in
    DECISIONS.md.
  - Phases 10–12 (M38–M48): specs only, no code until each phase's §0 entry
    gate passes (or a recorded waiver) and its governance milestone
    (M38/M42/M46) re-ratifies its thresholds against real evidence. Phase 10
    also requires Phase 9 built, green, and production-proven.
  - Plan Stages C and E of the tool/answer-memory plan. Plans carry no
    normative authority; extending a shipped plan feature needs a DECISIONS.md
    entry (as Stage D got).

## Repository layout
- `docs/specs/` — normative build specs (`drafts/` is unratified).
- `docs/design/` — rationale only, never normative.
- `docs/gates/` — generated phase-posture reports.
- `docs/plans/` — implementation plans for non-phase work. Not specs: no
  MUST/MUST NOT authority, no stop-line amendments.
- `docs/operations/` — operations plans.
- `docs/project/` — living records: `RISKS.md`, `DECISIONS.md`, `PROGRESS.md`,
  plus `VERSIONING.md` and `SESSION_POLICY.md`.
- `build_history/` — per-phase planning/implementation/verification records.

## Workflow
- Milestones proceed strictly in order within a phase; a milestone is done only
  when its acceptance tests pass. Write the acceptance tests before the code.
- Test scope by change type (DECISIONS.md 2026-07-21): ordinary work runs only
  the tests exercising the affected behavior plus `ruff check .` on touched
  files, always including any regression test guarding the path being edited.
  Full offline `pytest -q` + `ruff check .` + `ruff format --check .` is
  required at release ceremonies — milestone acceptance, phase-gate
  regeneration, version updates — and is non-negotiable there. The `run-tests`
  skill has the commands and per-directory coverage map.
- After each milestone: full suite green, update `PROGRESS.md` (one
  paragraph), record any spec deviation in `DECISIONS.md`, and leave a record
  under `build_history/phase<n>/`. Live verifications get their own file under
  `verification/`.
- At each phase gate, review every row in `docs/project/RISKS.md` alongside the
  Phase 4 §7 sophistication ledger.
- Commit per milestone with message `M<n>: <summary>`.
- Version bumps: see `docs/project/VERSIONING.md`.

## Hard rules
- Dependency allowlist: fastapi uvicorn httpx pydantic sqlite-vec pytest
  pytest-asyncio ruff, plus `hypothesis` and `pytest-cov` (dev-only, tests
  only), `mcp` (importable only under `harness/mcp/`), and `langgraph` with
  `langchain_core` (importable only under `harness/agent/`). Nothing else
  without a DECISIONS.md entry.
- LangGraph pins `langsmith`, which imports `requests` — a second HTTP stack
  that bypasses `harness/tools/egress` and so inherits neither the host
  allowlist nor DNS pinning. In force: `LANGSMITH_TRACING=false` and
  `LANGCHAIN_TRACING_V2=false` set explicitly in the container env and in
  `conftest.py` (never left to defaults), the offline test asserting no egress
  outside the configured llama.cpp endpoints, exact pins in `requirements.lock`,
  and the `tests/security/test_import_confinement.py` AST scan confining
  `langgraph`/`langchain_core` to
  `harness/agent/`. `LLMProvider` stays the model interface: no
  `BaseChatModel`, no langchain provider package.
- All SQLite access goes through `harness/store/`. No raw SQL elsewhere.
- The three transaction contracts in BUILD_SPEC §5.1 (turn commit,
  supersession, deletion) are inviolable — never split them.
- Never log or store secret values; the secrets detector rejects inputs and
  memory writes and redacts tool observations in place (re-scan backstop,
  >10-redaction density cutoff); events record only the pattern name.
- Structured LLM output only via `response_format json_schema`; never parse
  JSON out of free text.
- Respect every spec's §9 stop lines and never build ahead of a spec or its
  entry gate. Ingestion occurs only inside dispatched task actions, external
  content is inert data, and external memory has no automatic path over human
  facts or into core.
- Artifact-memory distillation stays deterministic and closed. Its eligible set
  is a hardcoded allowlist in two places that MUST agree: the
  `{None, "calendar_event"}` check in `harness/tools/registry.py` and the
  tool-name tag in `harness/mcp/manager.py`. `[artifact_memory]` config narrows
  that set, never widens it. New artifact types or an LLM-backed projector need
  a DECISIONS.md entry first; no tool may opt itself into memory through its
  own output.
- Answer claims verify values, not citations. The model never supplies prose
  that reaches memory: the proposal schema has no free-text field, stored
  values are rendered by `harness/memory/answers.py` from the verified receipt
  field, and only numbers, booleans, and timestamps are citable. Do not add a
  string kind, a prose field, or a span-only check. There is no non-injectable
  fallback: the `memories` CHECK in `0006_ingest.sql` requires
  `injection_allowed = 1` on every non-external row.
- Phase 8: no automatic memory deletion for any lifecycle reason, no
  model-initiated contradiction resolution, no partition context from model
  output or retrieved content, digests are pull-only, no ranking change while
  `[lifecycle].enabled = false`.
- Phase 9 (in force now that M35 exists): eligibility never creates, widens, or
  reinstates a grant; no trust transfer across tools, shapes, or servers; no
  grant/ledger state in model context, tool descriptions, or observations; no
  wildcard, regex, or open-ended shapes; no shape or budget edit-in-place. The
  ledger is computed from receipts and corrections at read time and is never
  self-reported by the model.
- Phases 9–12 §0.2 amendments are inoperative text until each phase's machinery
  is built and operator-ratified: external mutations keep
  `confirmation_policy: "always"`, scheduled confirmation-gated actions park,
  push notices carry template name and status only, and tasks originate only
  from explicit requests or ratified schedules.
- Tests use `llm/fake.py` and a temp DB. Never call real endpoints in the
  default suite.

## Commands and environment
The `run-tests` skill covers pytest/ruff (use `.venv/bin/pytest`, not the
system one); the `operate-nous` skill covers the live deployment, operator
CLIs, logs, and health. Beyond those:
- Run: `uvicorn harness.api.app:app --port 8321`
- Chat REPL: `python -m harness.cli.chat` (operator surface only)
- Logs: stderr only, level from `NOUS_LOG_LEVEL` (default WARNING). The events
  table stays the durable audit record.
- Image deps: the Dockerfile installs `requirements.lock` (hash-pinned) then
  `pip install --no-deps -e .`. Regenerate with
  `uv export --no-dev --no-emit-project -o requirements.lock` whenever
  `uv.lock` changes, and commit both together.
- Model servers are external processes on peter-sys (generation :11235,
  embedding :8888); the harness must start and pass all offline tests without
  them.

## Model and effort
Full table in `docs/project/SESSION_POLICY.md`. Short form: these are Claude
Code session settings, not harness settings. Default Opus 5 at `high`; step
effort down (`medium` for ordinary fixes, Sonnet 5 for docs and read-only
orientation) rather than stepping the model down. Use `xhigh` for
durable-contract paths (§5.1 contracts, `harness/store/`, the LangGraph
runtime, secrets/egress, grants, schedules), spec reconciliation, and
cross-layer debugging. Never let a cheap pass own verification for a milestone,
a stop-line judgment, or a durable-contract change.
