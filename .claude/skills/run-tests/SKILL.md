---
name: run-tests
description: Run the Nous test suite at the right scope — which pytest binary to use, which test directories cover which behavior, day-to-day scoped runs versus the full release-ceremony run, lint and format gates, the optional live smoke, and the gate/golden report generators. Use whenever tests or lint are being run, chosen, written, or debugged: "run the tests", "does this still pass", "which tests cover X", "pytest fails to import", "full suite before the bump".
---

# Running the Nous tests

## Use the venv pytest

```sh
/root/nous/.venv/bin/pytest -q tests/m9
```

The system `pytest` on `PATH` cannot import `sqlite_vec` and fails at
collection. Every command below assumes `.venv/bin/pytest` and `.venv/bin/ruff`
(ruff is not on `PATH` either). Run from `/root/nous` so `pyproject.toml`'s
pytest settings apply.

The suite is fully offline: deterministic fake LLM (`harness/llm/fake.py`, via
fixtures), a temp database per test, no real endpoints. It never needs the
llama.cpp servers. `asyncio_mode = "auto"`, so async tests need no decorator,
and `-p no:langsmith` plus explicit `LANGSMITH_TRACING=false` /
`LANGCHAIN_TRACING_V2=false` in `tests/conftest.py` keep LangGraph's transitive
langsmith from turning tests into telemetry — do not remove either.

## Scope by change type

This is the recorded policy (DECISIONS.md 2026-07-21), not a preference.

**Ordinary feature, fix, or refactor** — only the tests exercising the affected
behavior, plus lint on touched files:

```sh
.venv/bin/pytest -q tests/m9/test_agent_loop.py
.venv/bin/pytest -q -k "denial or revision"
.venv/bin/ruff check .
```

Always include any regression test guarding the path you are editing.
Regression tests born from a real production failure are presumed valuable —
consolidate them into a stronger contract test if needed, but do not delete one
because its original defect is fixed.

**Release ceremonies** — milestone acceptance, phase-gate regeneration, and
version bumps. Non-negotiable, all three:

```sh
.venv/bin/pytest -q            # ~797 passed, 2 deselected, ~25 s
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Write the acceptance tests before the code; a milestone is done only when its
acceptance tests pass.

## Where the coverage lives

`tests/m<n>/` follows the milestone that built it, so map behavior → milestone,
then run that directory.

| Area | Tests |
| --- | --- |
| Store, transactions, migrations | `m1` |
| Chat, context/router/tools | `m2`, `m3` |
| Memory extraction, retrieval, embeddings | `m4`, `m5` |
| Deletion, supersession, summaries, core memory | `m6` |
| Memory scenarios + golden set (BUILD_SPEC M7: 20 scenarios) | `m7` |
| Tasks, recovery, write recovery | `m8`, `m10`, `m11` |
| Agent loop, LangGraph runtime and stages | `m9` |
| Agent scenarios and gates (12 scenarios + loop detection) | `m12` |
| External tools, credentials, redaction, egress | `m13`, `m14`, `m15`, `m16` |
| MCP client, management, gateway, hardening | `m18`–`m21` |
| Schedules: management, firing, posture | `m23`–`m25` |
| Ingestion: sources, pipeline, review | `m27`–`m29` |
| Artifact memory | `m30` |
| Phase 8 lifecycle, digests, partitions | `m31`–`m33` |
| Phase 9 grants: corrections, ledger, shapes | `m35` |
| Answer claims (Stage D) | `tests/answers/` |
| MCP bridge servers (firecrawl/exa, gcal, nous-status) | `tests/servers/` |
| Cross-cutting regressions: health, jobs CLI, gateway pipeline, egress pinning, recovery guidance | `tests/maintenance/` |
| CLI presentation and shell behavior | `tests/test_agent_ui.py`, `tests/test_shell_polish.py` |

Contract families that must stay in the full offline suite unless a recorded
decision changes the underlying guarantee: transaction atomicity and crash
seams, confirmation binding and safe defaults, credential containment and
redaction and egress control, memory provenance and trust ordering, operator
authorization and audit atomicity, and the explicit Phase 2/3 scenario
matrices. `TEST_SUITE_MAINTENANCE.md` has the audit and the consolidation
candidates.

## Live smoke (optional, needs the servers)

```sh
.venv/bin/pytest -q -m live
```

Two tests, deselected from every default run by
`pytest_collection_modifyitems`. They hit the configured llama.cpp endpoints,
so they only pass while `llama-gen.service` and `llama-embed.service` are up.
Never add a live dependency to an unmarked test.

## Report generators

Not part of `pytest`; run them at phase gates. Reports land in `docs/gates/`.

```sh
.venv/bin/python -m harness.eval.agent_gates measurements.jsonl --output data/phase3_agent_report.json
.venv/bin/python -m harness.eval.external_gates tests/fixtures/phase4_scenarios.jsonl --database harness.db --output PHASE4_GATES.md --json-report data/phase4_external_report.json
.venv/bin/python -m harness.eval.mcp_gates      tests/fixtures/phase5_scenarios.jsonl --database harness.db --output PHASE5_GATES.md --json-report data/phase5_mcp_report.json
.venv/bin/python -m harness.eval.schedule_gates tests/fixtures/phase6_scenarios.jsonl --output PHASE6_GATES.md --json-report data/phase6_schedule_report.json
.venv/bin/python -m harness.eval.ingest_gates   tests/fixtures/phase7_scenarios.jsonl --database harness.db --output PHASE7_GATES.md --json-report data/phase7_ingest_report.json
.venv/bin/python -m harness.eval.lifecycle_gates tests/fixtures/phase8_scenarios.jsonl --database harness.db   # defaults to docs/gates/PHASE8_GATES.md
```

Golden retrieval evaluation (50 facts; the generated DB and report are local
artifacts, do not commit them):

```sh
.venv/bin/python -m tests.golden.runner --facts tests/golden/facts.jsonl --report golden-report.json --database golden.db
```

## Reading failures

- **Import or collection error** — almost always the wrong pytest binary.
- **Slow suite** — measure fixture and teardown mechanics before deleting
  coverage. The two historical costs were `ThreadingHTTPServer.shutdown()`
  polling and re-running every migration per test; both are fixed
  (`poll_interval=0.01`, and the session schema template in
  `tests/conftest.py`). The template still falls through to the real migration
  runner when a test stages its own migrations or re-initializes a populated
  database, so the migration, rollback, and idempotence tests remain end to
  end.
- **A test wanting a real endpoint** — it is miswritten. Default-suite tests
  use the fake LLM and a temp DB.
