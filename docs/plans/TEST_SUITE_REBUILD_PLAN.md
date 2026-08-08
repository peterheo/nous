# Test Suite Rebuild Plan

**Date:** 2026-07-27
**Status:** EXECUTED 2026-07-28. Suite green at 430 nodes / 6 live deselected;
Ruff check and format clean. Records: `docs/project/TEST_SUITE_MAINTENANCE.md`,
`docs/project/PROGRESS.md`, `docs/project/DECISIONS.md`.

This is a plan, not a spec. It carries no MUST/MUST NOT authority, amends no
stop line, and every item below is subject to the hard rules in `CLAUDE.md`.
It reorganizes and rewrites tests; it changes no harness behavior. The one
harness edit it proposes (four stale CLI default paths in `harness/eval/`) is
a path correction, not a behavior change.

**Origin:** the operator deleted the entire `tests/` tree on 2026-07-27 and
asked for a rebuild governed by `tdd.md`.

## 0. Context

`tests/` is empty. The previous suite — 122 files, ~23,000 lines, 835 offline
tests — was deleted from the working tree. It remains recoverable from git
HEAD and is used as a read-only reference so no invariant or
production-born regression case is lost.

A first rebuild attempt was discarded because it reproduced the old suite's
core problem: it optimized for thoroughness per module rather than per
invariant, reaching 429 tests while covering only two directories, 78 of them
against a single regex module.

`tdd.md` is the governing guideline, but it is a 1,356-line essay. Nobody
re-reads an essay before adding a test, so in practice it governs nothing.
This plan distributes it into per-directory `CLAUDE.md` files, which Claude
Code loads automatically when work touches that directory, and adds the one
thing the essay lacks: an explicit leanness doctrine with per-area budgets,
so "robust" does not silently become "exhaustive".

**Outcome:** a documented, self-enforcing test structure, and a suite built
against it that proves every invariant at roughly a third of the old suite's
mass.

## 1. Constraints that shape every item

- **Dependency allowlist.** `hypothesis` and `pytest-cov` were added
  dev-only under the DECISIONS.md entry of 2026-07-27. Nothing else is
  proposed. `requirements.lock` is exported `--no-dev` and stays unchanged,
  so the container image gains nothing.
- **No safety or recovery contract is dropped.** Every contract family named
  in the run-tests skill stays in the offline suite: transaction atomicity
  and crash seams, confirmation binding and safe defaults, credential
  containment and redaction and egress control, memory provenance and trust
  ordering, operator authorization and audit atomicity, and the Phase 2/3
  scenario matrices.
- **No phase gate is weakened and no build spec is amended.**
- The milestone-numbered layout `tests/m1`–`m35` is retired as an organizing
  principle. Behavior, not build order, names the file a test lives in. That
  is a presentation change only.

## 2. Decisions taken before execution

| Decision | Resolution |
|---|---|
| Rebuild style | Hybrid: written fresh into the new layout, with the deleted suite read as reference |
| `hypothesis`, `pytest-cov` | Keep; already recorded in DECISIONS.md |
| `tdd.md` after distribution | Delete. The per-directory files become the only copy |
| §16, §21, §22 (no home in §30) | Add `scheduler/`, `recovery/`, `observability/` |
| §20 worker/concurrency | Folds into `crash/` — it is failure and interruption behavior, and splitting it from crash recovery would put two halves of one story in two places. Stated explicitly in both files |
| LLM eval scale (§23) | Harness, rubric format, and evaluator plus seed cases; not the full 240 |

## 3. Part 1 — The guidance files

Twelve files, each 60–120 lines, written in the register of the root
`CLAUDE.md`: what governs work here, not a tutorial.

Every subdirectory file carries the same four headings, so they stay
scannable and comparable:

1. **Invariants** — what must never become false here, as a numbered list.
   This is the file's spine; a test that maps to no invariant is suspect.
2. **What to test** — the specific cases, drawn from the guideline section.
3. **What not to test** — the explicit stop list. This section does the
   leanness work, and is the one the old suite lacked.
4. **Budget** — a test-function envelope, and the mocking rules for the layer.

| File | Governs | `tdd.md` §§ | Budget |
|---|---|---|---:|
| `tests/CLAUDE.md` | Overview, doctrine, cross-cutting rules | 1–3, 24–31 | — |
| `tests/unit/CLAUDE.md` | Context assembly, router, registry policy, secrets, receipts, model boundary | 4 (unit), 6, 9, 10, 18 | ~45 |
| `tests/store/CLAUDE.md` | Real SQLite, the three §5.1 transaction contracts, property-based state machine | 5, 8 (persistence) | ~55 |
| `tests/integration/CLAUDE.md` | Real ASGI + real DB, agent loop as a state machine, memory and tool flows | 4 (integration), 7 (filters), 12 (integration), 14 | ~35 |
| `tests/crash/CLAUDE.md` | Crash matrix, idempotency, worker races | 15, 20 | ~25 |
| `tests/scheduler/CLAUDE.md` | Fake clock, exactly-once, bounded catch-up, DST | 16 | ~20 |
| `tests/security/CLAUDE.md` | Injection, SSRF, escalation, hostile MCP, ingestion | 6 (escalation), 13, 17, 19 | ~35 |
| `tests/evals/CLAUDE.md` | Rubrics, golden retrieval, deterministic-first evaluation | 7 (golden), 23 | ~10 |
| `tests/contract/CLAUDE.md` | Fake-provider contract tests for the bridges | 12 (contract) | ~15 |
| `tests/recovery/CLAUDE.md` | Backup, restore, migration against real data | 21 | ~8 |
| `tests/observability/CLAUDE.md` | Required audit events, and what must never be logged | 22 | ~12 |
| `tests/live/CLAUDE.md` | Commissioning ceremonies, never in the default run | 12 (live) | ~6 |

Budgets count test **functions**; parametrized cases are data, not tests.
Total envelope ≈266 functions. They are a ceiling with a reason attached,
not a quota: exceeding one requires a sentence in the module docstring naming
the invariant that needed it.

### 3.1 `tests/CLAUDE.md` — the overview

Carries what is not directory-specific:

- The layer diagram and the central principle (§1): TDD for deterministic
  infrastructure, evaluation for model behavior.
- Invariants first (§2), red → green → refactor (§3), definition of done
  (§31).
- **Mocking rules** (§29) as a project rule: real SQLite, router, context
  assembler, gateway, scheduler, worker. Fake only the LLM, the providers,
  the network, the clock, and the process boundary.
- **The leanness doctrine** — the new material:
  - One test per invariant, not one per branch.
  - Equivalence classes over enumeration. Three representative SSRF
    addresses beat fifteen spellings of `127.0.0.1`.
  - Parametrize *data*, never behaviors. A parametrized list of denial
    reasons is one test; a parametrized list of unrelated scenarios is
    several tests wearing a trench coat.
  - Assert the guarantee, not the mechanics — `task.status`, never
    `connection.execute.call_count`.
  - Do not restate a lower layer's coverage at a higher one. The gateway
    matrix is proven once, in `unit/`; `integration/` proves it is wired in,
    not that it works.
  - The negative-path ratio (§11's 1 happy : 5–10 denial) applies to
    security-critical capabilities only — authorization, confirmation,
    secrets, egress, tool schema enforcement, receipt reconciliation.
    Applying it everywhere is how a suite reaches 800 tests.
  - Delete a test when a stronger one subsumes it. Keep any test born from a
    real production failure; consolidate rather than drop it.
- **Cross-cutting rules**: audit assertions live in the test that causes the
  event, not in a mirror suite; no test in the default run touches a real
  endpoint; every test gets a temp DB and the fake LLM.
- Rigor targets (§28) expressed as invariant coverage, with 100% branch
  coverage justified only for the six named security-critical paths.
- What runs when (§24–27), and the commands — `.venv/bin/pytest` and
  `.venv/bin/ruff`, because the system `pytest` cannot import `sqlite_vec`.
- The directory map above.

## 4. Part 2 — The suite

Built against the Part 1 files, directory by directory, each green before the
next begins.

### 4.1 Shared scaffolding, first

- **`tests/conftest.py`** — collection policy (auto-mark everything under
  `tests/live/`, deselect unless `-m live`); the explicit
  `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` kill switches; the
  session-scoped schema-template fixture; and the shared `database`,
  `settings`, `fake_llm`, and `trace_id` fixtures.

  The schema template is the recorded fix that took the old suite from 28 s
  to 11 s. It falls through to the real migration runner whenever a test
  stages its own migration set or statement parser, or re-initializes a
  populated database — so the migration, rollback, and idempotence tests in
  `store/` still exercise the runner end to end.

- **`tests/support/`** — helpers, not collected. `clock.py` (a fake clock
  that can also move backwards, because that is a real scheduler hazard),
  `crash.py` (a `Crash` exception plus `InjectionHook`s that raise inside the
  store's own `after_change` seams), `providers.py` (fake Exa, Firecrawl,
  Calendar), `rubric.py` (the eval evaluator).

- **Data fixtures**, restored from git HEAD: `tests/fixtures/*.jsonl` and
  `test_cases.json` stay at that path unchanged, because
  `harness/eval/*_gates.py` is invoked against them by path.
  `tests/golden/facts.jsonl` moves to `tests/evals/retrieval/facts.jsonl` and
  `tests/golden/runner.py` to `tests/evals/retrieval/runner.py`.

### 4.2 Reuse rather than rebuild

- `harness/llm/fake.py` is the deterministic model. It already supports
  scripted sequences, scripted failures, and loud exhaustion on an
  unexpected extra call. No new fake model.
- The store's existing `after_change` / `after_turn_inserts` /
  `after_old_update` hooks are the crash seams. No monkeypatching of SQLite.
- `harness/eval/` already holds the gate generators and `relevance.py`.
  `tests/evals/` drives them rather than reimplementing scoring.

## 5. Part 3 — Supporting changes

- **`harness/eval/{gates,latency,relevance,corpus}.py`** — four `default=`
  values point at `tests/golden/facts_user.jsonl`, a path that does not exist
  even in git HEAD, so these defaults are already broken. Repoint to
  `tests/evals/retrieval/facts.jsonl`.
- **`servers/nous_status.py`** — docstring reference to
  `tests/servers/test_nous_status.py` → `tests/contract/`.
- **`.claude/skills/run-tests/SKILL.md`** — the "where the coverage lives"
  table maps behavior → `tests/m<n>/`. Rewrite for the new layout, including
  the gate-generator and golden-runner invocations.
- **`docs/project/TEST_SUITE_MAINTENANCE.md`** — rewrite for the new structure, retaining
  the measured-runtime findings and the two historical cost fixes
  (`ThreadingHTTPServer` poll interval; the schema template).
- **Root `CLAUDE.md`** Commands section, and **`README.md`** — update test
  paths.
- **`docs/project/DECISIONS.md`** — revise the entry of 2026-07-27 so it
  describes this structure: guidance-first, the three added directories, the
  budgets, and what the leanness doctrine does and does not permit.
- **Delete `tdd.md`.**
- **Leave alone**: `build_history/`, `docs/gates/`, `docs/phase3/`, and the
  dated review documents. They are point-in-time records; rewriting them to
  match a later layout would falsify them.

## 6. Verification

1. Per directory during the build: `.venv/bin/pytest -q tests/<dir>`.
2. Release ceremony, all three, per the recorded policy (DECISIONS.md
   2026-07-21): `.venv/bin/pytest -q`, `.venv/bin/ruff check .`,
   `.venv/bin/ruff format --check .`.
3. A plain `pytest` collects nothing under `tests/live/` — assert the
   deselection count rather than eyeballing it.
4. Budget check: count test functions per directory against the §3 table and
   report actual numbers, flagging any overage and its stated reason.
5. Confirm the uncommitted LangGraph `call_tools` fan-out work in the working
   tree is covered. It currently has no acceptance evidence at all, because
   the tests that verified it were among those deleted.
6. `.venv/bin/python -m harness.eval.gates --help` and the golden runner
   resolve their new default paths.
7. Report the offline suite's node count and wall time against the old
   suite's 835 nodes / 11.3 s.
