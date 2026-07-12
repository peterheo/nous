# CLAUDE.md — Local Assistant Harness

## What this project is
A local-first personal assistant with durable memory. Single user, single
SQLite database, one llama.cpp-served model. Phases 1–2 are built and
verified (M1–M7). Phase 3 (bounded agent loop) is specified in
`BUILD_SPEC_PHASE3.md` but MUST NOT be implemented until its §0 entry gate
(the Phase 2→3 gates in `PHASE2_GATES.md`) passes.

## Authority order
1. `BUILD_SPEC.md` — normative for Phases 1–2. MUST/MUST NOT are binding.
2. `BUILD_SPEC_PHASE3.md` — normative for Phase 3 work only; its entry
   gate governs whether any Phase 3 code may be written.
3. `BUILD_SPEC_PHASE4.md` — normative for Phase 4 work only; double-gated:
   its §0 entry gate governs Part I, and each Part II item additionally
   requires its §7 metric trigger recorded before any code.
4. `cognitive_agent_harness_design_v5.md` — rationale and background only.
5. This file — working conventions.

## Workflow
- Follow BUILD_SPEC milestones M1→M7 strictly in order. A milestone is done
  only when its acceptance tests pass. Phase 3 milestones M8→M12 follow the
  same discipline, but only after the BUILD_SPEC_PHASE3 §0 entry gate passes.
- Before writing code for a milestone, write its acceptance tests first.
- After each milestone: run `pytest -q` and `ruff check .`, update
  `PROGRESS.md` (one paragraph), record any spec deviation in `DECISIONS.md`.
- Commit per milestone with message `M<n>: <summary>`.

## Commands
- Test: `pytest -q` (offline; never requires a running model)
- Live smoke (optional, needs servers): `pytest -q -m live`
- Lint: `ruff check .` and `ruff format .`
- Run: `uvicorn harness.api.app:app --port 8321`
- Chat REPL: `python -m harness.cli.chat`
- Memory CLI: `python -m harness.cli.memory --help`

## Hard rules
- Dependency allowlist: fastapi uvicorn httpx pydantic sqlite-vec pytest
  pytest-asyncio ruff. Nothing else without a DECISIONS.md entry.
- All SQLite access goes through `harness/store/`. No raw SQL elsewhere.
- The three transaction contracts in BUILD_SPEC §5.1 (turn commit,
  supersession, deletion) are inviolable — never split them.
- Never log or store secret values; the secrets detector rejects, and events
  record only the pattern name.
- Structured LLM output only via `response_format json_schema`; never parse
  JSON out of free text.
- Respect the stop lines in BUILD_SPEC §9, BUILD_SPEC_PHASE3 §9, and
  BUILD_SPEC_PHASE4 §9. Do not build ahead of the spec; Phase 3 items stay
  forbidden until its entry gate passes, Phase 4 Part I until its gate
  passes, and Phase 4 Part II items until their metric triggers are
  recorded per its §7.1 protocol.
- Tests use `llm/fake.py` and a temp DB. Never call real endpoints in the
  default suite.

## Environment notes
- Generation server (llama.cpp, OpenAI-compatible): http://127.0.0.1:11434
- Embedding server (llama.cpp --embedding, CPU GGUF): http://127.0.0.1:11435
- Both are external processes; the harness must start and pass all offline
  tests without them.
