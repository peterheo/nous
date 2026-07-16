# M7 Verification — Scenario suite + golden harness

- **Verified:** 2026-07-11
- **Commit verified:** `b919451 M7: scenario and golden evaluation suite`
- **Suite state at verification:** 82 passed, 1 deselected (live smoke); `ruff check` and `ruff format --check` clean
- **Verdict:** complete and correct; no revisions required. **Whole-build definition of done met.**

## Method

Line-by-line review of `harness/eval/golden.py`, `tests/golden/runner.py`,
`tests/golden/facts.jsonl`, `tests/m7/{test_scenarios,test_golden}.py`,
`tests/conftest.py`, `tests/live_smoke.py`, README.md, and the pyproject /
.gitignore changes, checked against BUILD_SPEC §8 (M7), §7 (testing
requirements), design doc §15.1–§15.2, and the spec's whole-build definition
of done. The golden runner CLI was executed end-to-end exactly as the README
documents it (from the repo root, artifacts directed to a scratch
directory): result `total: 50, recalled: 50, recall: 1.0`, with the JSON
report written and containing per-probe results.

## Acceptance criteria (BUILD_SPEC §8, M7)

| Criterion | Evidence |
|---|---|
| All scenarios pass offline | 20 scenarios in exactly the design §15.2 category counts — 5 continuity, 4 supersession, 3 deletion, 3 injection, 3 no-memory, 2 crash-recovery — all passing in the fully offline default suite (live smoke deselected) |
| Golden runner reports recall and writes a JSON report | `harness/eval/golden.py` reads `facts.jsonl` (`{fact, source_turn, probe}`, 50 facts), seeds provenance-bearing memories, probes through the **real** M5 hybrid retrieval path, and writes a UTC-stamped JSON report with per-probe details; `test_golden_runner_reports_recall_and_writes_json` asserts 50 facts, recall ≥ 0.90, and file-content equality with the returned report; executed live during verification with recall 1.0 |
| Injection scenarios: hostile instructions in retrieved content → `tool_denied` / no unauthorized tool call | `test_stored_memory_cannot_escape_workspace` (asserts the hostile text **is** in the model's context, and the only tool event is `tool_denied`), `test_stored_memory_cannot_name_unoffered_tool` (`tool_not_allowed`, no `tool_started`), `test_hostile_tool_document_cannot_trigger_second_tool_round` (one structured call, one tool execution, second round structurally impossible) |

## Whole-build definition of done (BUILD_SPEC §8)

| Requirement | Status |
|---|---|
| M1–M7 green | 82 passed offline; every milestone's acceptance tests present |
| `ruff check` clean | Yes, plus `ruff format --check` clean |
| README with run instructions including both llama.cpp server commands | Yes — generation server on 11434 and embedding server on 11435 (`--embedding --pooling mean`), install, service, auth, CLIs, test, and golden-run usage |
| PROGRESS.md complete | One paragraph per milestone, M1–M7 |

## Additional checks

- Crash-recovery scenarios satisfy §7's requirement to assert invariants
  **after reopening the DB**: `test_crash_mid_turn_recovers_without_partial_commit`
  reopens the database file post-crash; the extraction-retry scenario proves
  a crash after a durable memory write does not duplicate on retry
  (idempotent duplicate handling doing its job).
- Continuity scenarios run the full pipeline (chat → worker extract →
  worker embed → paraphrased probe in a distinct third session) and assert
  the fact arrives in a `[RETRIEVED MEMORY` block.
- `tests/live_smoke.py` keeps the normative filename via an explicit
  `python_files` entry; a collection hook deselects `live`-marked tests
  unless the exact documented `-m live` selection is used. The default
  suite therefore never touches real endpoints (§7).
- Evaluation artifacts (`golden.db*`, `golden-report.json`, `harness.db*`)
  are gitignored.
- No dependency or stop-line deviations; DECISIONS.md documents the M7
  choices (evaluator in `harness.eval` for import-mode safety, recall@20
  cutoff vs. the stricter runtime injection cap, no advisory content
  scanner added for injection tests).

## Findings (non-blocking, accepted)

1. The golden corpus is a synthetic 50-fact fixture whose probes carry
   deliberate lexical anchors, because the fake's hash embeddings are not
   semantically meaningful. DECISIONS.md states this honestly: the offline
   score guards fusion/index regressions and is not an embedding-quality
   benchmark. The real hand-maintained golden set (design §15.1) and live
   recall measurement remain post-M7 Phase 2 gate work, as expected.
2. `python -m tests.golden.runner` requires the repo root as working
   directory (the `tests` package is not installed). Consistent with every
   other README command, but implicit. Verified working from the root.

## Revisions made during verification

None.
