# CLAUDE.md — the Nous test suite

## What governs here

> **Use TDD aggressively for deterministic infrastructure, and use
> evaluation-driven testing for nondeterministic model behavior.**

The model proposes behavior and produces language. Deterministic
infrastructure owns state, authorization, execution, persistence, and
recovery. That separation is what makes most of this system testable with
ordinary rigor despite a nondeterministic model — so the deterministic parts
are held to a far stricter standard than the model is.

Each subdirectory has its own `CLAUDE.md` with the invariants it owns, its
stop list, and its budget. Read that file before adding a test there. This
file carries what is not directory-specific.

## The layers

```text
live ceremonies      few, real endpoints, never in the default run
end-to-end           few
integration          real ASGI + real SQLite
contract/invariant   the guarantees, stated once
unit                 many, fast, deterministic
                   + LLM behavioral evals (rubrics, not assertions)
```

Lower layers are numerous and fast. Upper layers are few, and exist only for
interactions that mocks cannot prove.

## Start with the invariant

Before writing a test, answer: **what must never become false?** Not "does
this helper return the expected object".

A test that maps to no invariant in its directory's `CLAUDE.md` is suspect.
Either it is testing mechanics, or the invariant list is incomplete — resolve
which before committing it.

Then: red (an externally observable requirement, failing), green (the
smallest behavior that satisfies it), refactor (against a stable contract).

## The leanness doctrine

The previous suite reached 835 tests and ~23,000 lines. It was not
proportionally safer than a suite a third its size; it was slower to run,
slower to change, and its failures were harder to read. These rules exist to
keep that from recurring.

- **One test per invariant, not one per branch.** Branches are how the code
  currently happens to be written. Invariants are what must hold after it is
  rewritten.
- **Equivalence classes over enumeration.** Three representative SSRF
  addresses beat fifteen spellings of `127.0.0.1`. Pick one member per class
  and say in a comment what the class is.
- **Parametrize data, never behaviors.** A parametrized list of denial
  reasons is one test. A parametrized list of unrelated scenarios is several
  tests wearing a trench coat — split it, or the failure output will not say
  what broke.
- **Assert the guarantee, not the mechanics.** `task.status == "completed"`,
  `audit_event.exists()`. Never `connection.execute.call_count == 3`.
- **Do not restate a lower layer's coverage at a higher one.** The gateway
  contract matrix is proven once, in `unit/`. `integration/` proves the
  gateway is *wired in*, not that it works.
- **The negative-path ratio is scoped.** §11's 1 happy : 5–10 denial applies
  to security-critical capabilities only: authorization, confirmation, secret
  handling, egress, tool schema enforcement, receipt reconciliation. Applying
  it everywhere is exactly how a suite reaches 800 tests.
- **Delete a test when a stronger one subsumes it.** But a test born from a
  real production failure is presumed valuable: consolidate it into a
  stronger contract test, never drop it because its original defect is fixed.
- **Budgets are ceilings with reasons.** Exceeding a directory's budget needs
  one sentence in the module docstring naming the invariant that required it.
  Budgets count test *functions*; parametrized cases are data.

## Mocking rules

> **Mock things you do not own. Do not mock your own architecture.**

| Real, always | Faked |
|---|---|
| SQLite (temp file, real migrations) | The LLM (`harness/llm/fake.py`) |
| The store, router, context assembler | Google, Exa, Firecrawl |
| The policy engine and tool gateway | The network |
| The scheduler and the worker | Time |
| | The OS process boundary, when necessary |

A suite of mocks talking to mocks and concluding "the agent completed
successfully" proves only that mocks can talk to mocks.

## Cross-cutting rules

- **Audit assertions live where the event is caused.** If a test makes the
  system deny a tool call, that same test asserts the `action_denied` event.
  `tests/observability/` owns only the *completeness* question — that every
  required event type exists and that no credential reaches a log — not a
  mirror copy of every event assertion.
- **No test in the default run touches a real endpoint.** A test that wants
  one is miswritten. `tests/live/` is auto-marked and deselected.
- **Every test gets a temp database and the fake LLM.** Fixtures in
  `tests/conftest.py`; helpers in `tests/support/` (not collected).
- **Crash injection uses the store's own hooks** (`after_change`,
  `after_turn_inserts`, `after_old_update`), never a patched SQLite. Raising
  inside those hooks is a faithful stand-in for the process dying
  mid-transaction.

## Rigor targets

Line coverage is a hygiene metric, not the goal. Invariant coverage matters
more. 100% *branch* coverage is justified for six paths only: authorization,
confirmation, secret handling, egress, tool schema enforcement, and receipt
reconciliation. Coverage collection is opt-in (`--cov`) so the default run
stays fast.

| Area | Rigor |
|---|---|
| Tool gateway, confirmation, idempotency, credentials | Near exhaustive |
| Persistence, task state machine, context assembler | Very high |
| Scheduling, router | High |
| Retrieval, LLM behavior | Evaluation-driven |
| External providers | Contract + live |
| Formatting and UI helpers | Moderate |

## Directory map

| Directory | Owns | Budget |
|---|---|---:|
| `unit/` | Context assembly, router, registry policy, secrets, receipts, model boundary | ~45 |
| `store/` | Real SQLite, the three §5.1 transaction contracts, property-based state machine | ~55 |
| `integration/` | Real ASGI + real DB, agent loop as a state machine, memory and tool flows | ~35 |
| `crash/` | Crash matrix, idempotency, worker races | ~25 |
| `scheduler/` | Fake clock, exactly-once firing, bounded catch-up | ~20 |
| `security/` | Injection, SSRF, escalation, hostile MCP, ingestion | ~35 |
| `evals/` | Rubrics, golden retrieval, deterministic-first evaluation | ~10 |
| `contract/` | Fake-provider contract tests for the bridges | ~15 |
| `recovery/` | Backup, restore, migration against real data | ~8 |
| `observability/` | Required audit events, and what must never be logged | ~12 |
| `live/` | Commissioning ceremonies, never in the default run | ~6 |

## What runs when

- **Every commit** — the tests exercising the behavior you changed, plus any
  regression test guarding the path you edited, plus `ruff check` on touched
  files. This is the recorded policy (DECISIONS.md 2026-07-21), not a
  preference.
- **Every release ceremony** — milestone acceptance, phase-gate
  regeneration, version bumps. All three, non-negotiable: `pytest -q`,
  `ruff check .`, `ruff format --check .`.
- **Before deployment** — the full offline suite, the eval set, a migration
  test against a copy of live data, the restore drill, and the security
  suite. A new external integration additionally needs its live
  commissioning ceremony.
- **Periodically** — restore drill, retrieval precision sample, provider
  drift check, MCP snapshot consistency, queue health. Some trust decisions
  depend on accumulated live evidence, not a single passing run.

## Definition of done

A feature is not done because unit tests pass:

```text
specification → invariant identified → failing behavioral test →
implementation → unit/integration green → failure and adversarial tests →
crash-recovery test if stateful → security test if authority changes →
evaluation case if model behavior changes → live verification if external
reality is involved → documented evidence
```

## Commands

```sh
.venv/bin/pytest -q tests/store        # one directory
.venv/bin/pytest -q -k "confirmation"  # by expression
.venv/bin/pytest -q                    # full offline suite
.venv/bin/pytest -q -m live            # ceremonies; needs real endpoints
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Use the venv binaries. The system `pytest` cannot import `sqlite_vec` and
fails at collection; `ruff` is not on `PATH` either. Run from `/root/nous` so
`pyproject.toml`'s pytest settings apply.

`asyncio_mode = "auto"`, so async tests need no decorator. `-p no:langsmith`
plus the explicit `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` switches in
`conftest.py` keep LangGraph's transitive langsmith from turning a test run
into telemetry. Do not remove either.
