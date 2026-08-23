# CLAUDE.md — the Nous test suite

TDD for deterministic infrastructure; evaluation-driven testing for model
behavior. Each subdirectory's `CLAUDE.md` carries its invariants, stop list,
and budget — read it before adding a test there.

## The layers

```text
live ceremonies      few, real endpoints, never in the default run
end-to-end           few
integration          real ASGI + real SQLite
contract/invariant   the guarantees, stated once
unit                 many, fast, deterministic
                   + LLM behavioral evals (rubrics, not assertions)
```

Upper layers exist only for interactions mocks cannot prove. A test that maps
to no invariant in its directory's `CLAUDE.md` is suspect: either it tests
mechanics, or the invariant list is incomplete — resolve which before
committing.

## Leanness

- **One test per invariant, not one per branch.**
- **Equivalence classes over enumeration.** Three representative SSRF
  addresses, not fifteen spellings of `127.0.0.1`; name the class in a comment.
- **Parametrize data, never behaviors.** Unrelated scenarios in one
  parametrize are several tests wearing a trench coat.
- **Assert the guarantee, not the mechanics.** `task.status == "completed"`,
  never `connection.execute.call_count == 3`.
- **Do not restate a lower layer's coverage at a higher one.** `integration/`
  proves the gateway is *wired in*, not that it works.
- **The negative-path ratio is scoped.** §11's 1 happy : 5–10 denial applies to
  authorization, confirmation, secret handling, egress, tool schema
  enforcement, and receipt reconciliation only.
- **Delete a test when a stronger one subsumes it** — but a test born from a
  real production failure is consolidated, never dropped.
- **Budgets are ceilings with reasons.** Exceeding one needs a sentence in the
  module docstring naming the invariant that required it. Budgets count test
  *functions*; parametrized cases are data.

## Mocking

> **Mock things you do not own. Do not mock your own architecture.**

| Real, always | Faked |
|---|---|
| SQLite (temp file, real migrations) | The LLM (`harness/llm/fake.py`) |
| The store, router, context assembler | Google, Exa, Firecrawl |
| The policy engine and tool gateway | The network |
| The scheduler and the worker | Time |
| | The OS process boundary, when necessary |

## Cross-cutting rules

- **Audit assertions live where the event is caused.** `tests/observability/`
  owns completeness only, never a mirror copy.
- **No test in the default run touches a real endpoint.** `tests/live/` is
  auto-marked and deselected.
- **Every test gets a temp database and the fake LLM.** Fixtures in
  `tests/conftest.py`; helpers in `tests/support/` (not collected).
- **Crash injection uses the store's own hooks** (`after_change`,
  `after_turn_inserts`, `after_old_update`), never a patched SQLite.
- **A prompt or context change is not done until probed live**
  (`tests/live/test_chat_probes.py`). The fake LLM returns what it was
  scripted to return, so offline tests prove wiring and never wording.

## Rigor targets

Line coverage is hygiene; invariant coverage is the goal. 100% *branch*
coverage is justified for six paths only: authorization, confirmation, secret
handling, egress, tool schema enforcement, receipt reconciliation. Coverage is
opt-in (`--cov`).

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
| `unit/` | Context assembly, router, registry policy, secrets, receipts, model boundary | ~120 |
| `store/` | Real SQLite, the three §5.1 transaction contracts, property-based state machine | ~120 |
| `integration/` | Real ASGI + real DB, agent loop as a state machine, memory and tool flows | ~150 |
| `crash/` | Crash matrix, idempotency, worker races | ~25 |
| `scheduler/` | Fake clock, exactly-once firing, bounded catch-up | ~25 |
| `security/` | Injection, SSRF, escalation, hostile MCP, ingestion | 121 |
| `evals/` | Rubrics, the 15 agentic dimensions, golden retrieval, deterministic-first evaluation | ~18 |
| `contract/` | Fake-provider contract tests for the bridges | ~30 |
| `recovery/` | Backup, restore, migration against real data | ~10 |
| `observability/` | Required audit events, and what must never be logged | ~10 |
| `live/` | Commissioning ceremonies, never in the default run | ~10 |
| `m47/` | Phase 12 M47 acceptance: watches, crossings, drafting, posture report | 17 |
| `m48/` | Phase 12 M48 adversarial: the five §8 attack families and the gate measurements | 9 |

`m47/` and `m48/` are named by `BUILD_SPEC_PHASE12.md` §3 and cited as gate
evidence by `PHASE12_GATES.md`; their names are spec-governed and are not
renamed to match the concern-based naming of every other directory here. Both
directories already have exhaustive module docstrings, so no per-directory
`CLAUDE.md` is required.

## Definition of done

```text
specification → invariant identified → failing behavioral test →
implementation → unit/integration green → failure and adversarial tests →
crash-recovery test if stateful → security test if authority changes →
evaluation case if model behavior changes → live verification if external
reality is involved OR the assembled prompt changed → documented evidence
```

Scope by change type, binaries, the coverage map, and how to read a failure:
the `run-tests` skill.
