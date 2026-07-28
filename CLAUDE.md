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
- Before any new feature is enabled, answer four questions; precise answers
  usually make the required development and testing scope self-evident:
  1. What new thing can the system now do?
  2. What must never happen because of it?
  3. Which tests prove those boundaries?
  4. How will the system recover when it fails halfway through?
- After each milestone: update `PROGRESS.md` (one paragraph), record any spec
  deviation in `DECISIONS.md`, and leave a record under
  `build_history/phase<n>/`. Live verifications get their own file under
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
system one) and the per-directory coverage map; the `operate-nous` skill covers
the live deployment, operator CLIs, logs, and health. Beyond those:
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

## Responses and scope
Also session conventions, not harness behavior.
- Keep responses focused and brief. Spend most of the response on the main
  answer; keep disclaimers and caveats to a sentence.
- Explanations default to a high-level summary; go in depth only when asked.
- Deliver what was asked at the scope intended — no quiet narrowing, widening,
  or transforming. Make routine judgment calls; check in only when different
  readings of the request lead to materially different work.
- If the request seems mistaken or a better approach exists, say so in a
  sentence and continue with the task as asked.
- Finish the whole task, and stop short of actions clearly beyond it.
- Correct an earlier statement only when the error would change code,
  conclusions, or decisions; state it plainly and briefly, then continue. Fix
  inconsequential slips silently.
