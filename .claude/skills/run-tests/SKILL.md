---
name: run-tests
description: Run the Nous test suite at the right scope — which pytest binary to use, which test directories cover which behavior, day-to-day scoped runs versus the full release-ceremony run, lint and format gates, the optional live smoke, and the gate/golden report generators. Use whenever tests or lint are being run, chosen, written, or debugged: "run the tests", "does this still pass", "which tests cover X", "pytest fails to import", "full suite before the bump".
---

# Running the Nous tests

## Use the venv pytest

```sh
/root/nous/.venv/bin/pytest -q tests/store
```

The system `pytest` on `PATH` cannot import `sqlite_vec` and fails at
collection. Every command below assumes `.venv/bin/pytest` and `.venv/bin/ruff`
(ruff is not on `PATH` either). Run from `/root/nous` so `pyproject.toml`'s
pytest settings apply.

The suite is fully offline: deterministic fake LLM (`harness/llm/fake.py`, via
the `fake_llm` fixture), a temp database per test, no real endpoints. It never
needs the llama.cpp servers. `asyncio_mode = "auto"`, so async tests need no
decorator, and `-p no:langsmith` plus explicit `LANGSMITH_TRACING=false` /
`LANGCHAIN_TRACING_V2=false` in `tests/conftest.py` keep LangGraph's transitive
langsmith from turning tests into telemetry — do not remove either.

**Before writing a test, read the `CLAUDE.md` in the directory it belongs in.**
Each one lists that area's invariants, what not to test there, and its budget.
`tests/CLAUDE.md` carries the leanness doctrine and the mocking rules.

## Scope by change type

This is the recorded policy (DECISIONS.md 2026-07-21), not a preference.

**Ordinary feature, fix, or refactor** — only the tests exercising the affected
behavior, plus lint on touched files:

```sh
.venv/bin/pytest -q tests/store/test_tasks.py
.venv/bin/pytest -q -k "confirmation or idempotency"
.venv/bin/ruff check .
```

Always include any regression test guarding the path you are editing. A test
born from a real production failure is presumed valuable — consolidate it into
a stronger contract test if needed, but do not delete one because its original
defect is fixed.

**Release ceremonies** — milestone acceptance, phase-gate regeneration, and
version bumps. Non-negotiable, all three:

```sh
.venv/bin/pytest -q            # ~430 passed, 6 deselected, ~13 s
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Write the acceptance tests before the code; a milestone is done only when its
acceptance tests pass.

## Where the coverage lives

Directories are named for behavior, not build order. Map behavior → directory,
then run that directory.

| Area | Directory |
| --- | --- |
| Context assembly, router, registry policy, secrets, receipts, model boundary | `tests/unit/` |
| Real SQLite: sessions, tasks, memory, jobs, migrations, property tests | `tests/store/` |
| Real ASGI + real DB: request flow, agent loop, memory flow, tool flow | `tests/integration/` |
| Crash matrix, idempotency, write recovery, worker races | `tests/crash/` |
| Schedules: firing decision, catch-up, clock movement, DST | `tests/scheduler/` |
| Injection, SSRF, capability escalation, hostile MCP, ingestion, import confinement | `tests/security/` |
| Rubric evaluator, golden retrieval set | `tests/evals/` |
| Firecrawl / Exa / status bridges against a fake provider | `tests/contract/` |
| Backup and restore drill | `tests/recovery/` |
| Audit completeness and credential-leak sweeps | `tests/observability/` |
| Commissioning ceremonies against real endpoints | `tests/live/` |

Shared fixtures live in `tests/conftest.py` (`database`, `settings`,
`agent_settings`, `fake_llm`, `trace_id`). Helpers that fake something we do
not own live in `tests/support/` — `clock.py`, `crash.py`, `rubric.py`. Data
fixtures stay at `tests/fixtures/` because the gate generators are invoked
against those paths.

Contract families that must stay in the full offline suite unless a recorded
decision changes the underlying guarantee: transaction atomicity and crash
seams, confirmation binding and safe defaults, credential containment and
redaction and egress control, memory provenance and trust ordering, operator
authorization and audit atomicity, and the Phase 2/3 scenario matrices.

## Live ceremonies (optional, needs real endpoints)

```sh
.venv/bin/pytest -q -m live
```

Everything under `tests/live/` is auto-marked `live` by
`pytest_collection_modifyitems` and deselected from every default run. They hit
the configured llama.cpp endpoints, so they only pass while
`llama-gen.service` and `llama-embed.service` are up, and they skip cleanly
when an endpoint or credential is absent. Never add a live dependency to an
unmarked test.

## Property-based and slow tests

`hypothesis` tests over the task state machine are marked `slow`:

```sh
.venv/bin/pytest -q -m "not slow"    # fastest inner loop
```

They are part of the default run; the marker exists so a tight edit loop can
skip them.

## Coverage

Opt-in, so the default run stays fast. Branch coverage matters most on
authorization, confirmation, secret handling, egress, tool schema enforcement,
and receipt reconciliation:

```sh
.venv/bin/pytest -q --cov --cov-report=term-missing
```

## Report generators

Not part of `pytest`; run them at phase gates. Reports land in `docs/gates/`.

```sh
.venv/bin/python -m harness.eval.agent_gates measurements.jsonl --output data/phase3_agent_report.json
.venv/bin/python -m harness.eval.external_gates tests/fixtures/phase4_scenarios.jsonl --database harness.db --output PHASE4_GATES.md --json-report data/phase4_external_report.json
.venv/bin/python -m harness.eval.mcp_gates      tests/fixtures/phase5_scenarios.jsonl --database harness.db --output PHASE5_GATES.md --json-report data/phase5_mcp_report.json
.venv/bin/python -m harness.eval.schedule_gates tests/fixtures/phase6_scenarios.jsonl --output PHASE6_GATES.md --json-report data/phase6_schedule_report.json
.venv/bin/python -m harness.eval.ingest_gates   tests/fixtures/phase7_scenarios.jsonl --database harness.db --output PHASE7_GATES.md --json-report data/phase7_ingest_report.json
.venv/bin/python -m harness.eval.lifecycle_gates tests/fixtures/phase8_scenarios.jsonl --database harness.db
```

Golden retrieval evaluation (50 facts; the generated DB and report are local
artifacts, do not commit them):

```sh
.venv/bin/python -m tests.evals.retrieval.runner --report golden-report.json --database golden.db --dimension 8
```

`tests/evals/retrieval/test_golden_set.py` runs the same set inside the offline
suite as a regression gate at recall 1.0.

## Reading failures

- **Import or collection error** — almost always the wrong pytest binary.
- **A test wanting a real endpoint** — it is miswritten. Default-suite tests
  use the fake LLM and a temp DB.
- **Slow suite** — measure fixture and teardown mechanics before deleting
  coverage. The two historical costs were `ThreadingHTTPServer.shutdown()`
  polling (fixed with `poll_interval=0.01`) and re-running every migration per
  test (fixed by the session schema template in `tests/conftest.py`). The
  template still falls through to the real migration runner when a test stages
  its own migrations or re-initializes a populated database, so the migration,
  rollback, and idempotence tests remain end to end.
- **Budget overage** — a directory's `CLAUDE.md` states a test-function
  envelope. Exceeding it needs a sentence in the module docstring naming the
  invariant that required it.
