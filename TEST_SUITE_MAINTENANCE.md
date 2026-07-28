# Test Suite Maintenance

**Status: rebuilt 2026-07-28** on the structure in `tests/CLAUDE.md` and the
eleven per-directory `CLAUDE.md` files. Plan and rationale:
`docs/plans/TEST_SUITE_REBUILD_PLAN.md`. Governance: `docs/project/DECISIONS.md`,
entry of 2026-07-27.

## Current shape

| | Now | Previous suite |
|---|---:|---:|
| Test functions | 275 | — |
| Collected nodes | 457 (+6 live, deselected) | 835 |
| Test files | 35 | 122 |
| Wall time | ~15 s | ~11.3 s |

Roughly half the previous suite's nodes, with the same invariant coverage as
its stated goal. The previous suite optimized for thoroughness per module;
this one optimizes for one test per invariant, using equivalence classes
rather than enumeration. `tests/CLAUDE.md` states the doctrine and the mocking
rules; each directory's `CLAUDE.md` states its invariants, its stop list, and
its budget.

## Budgets

Budgets count test *functions*; parametrized cases are data. A budget is a
ceiling with a reason attached — exceeding one needs a sentence in the module
docstring naming the invariant that required it.

| Directory | Budget | Actual |
|---|---:|---:|
| `unit/` | ~45 | 48 †§ |
| `store/` | ~55 | 59 † |
| `integration/` | ~43 | 39 § |
| `crash/` | ~25 | 22 |
| `scheduler/` | ~20 | 21 |
| `security/` | ~35 | 38 ‡ |
| `evals/` | ~10 | 12 |
| `contract/` | ~15 | 11 |
| `recovery/` | ~8 | 8 |
| `observability/` | ~12 | 12 |
| `live/` | ~6 | 5 |
| **Total** | **~275** | **275** |

† `unit/` and `store/` retain three lean M35 tests restored after the rebuild
was found to have omitted the entire Phase 9 correction/trust-ledger contract;
`integration/` carries the fourth within budget. The module docstrings name
the authority and durable-state invariants that require the overages.

§ The 2026-07-28 receipt-envelope change raised `integration/`'s budget by the
nine tests of `test_reconciliation_flow.py` and put `unit/test_receipts.py`
one over its three. Receipt reconciliation is one of the six paths
`tests/CLAUDE.md` says justifies near-exhaustive coverage and it had **no**
coverage — no offline test executed an external tool at all — which is how a
guidance string came to teach an evidence path the rewrap made unresolvable.
Both module docstrings name the invariant that required the overage.

‡ `security/` is over budget by the tailnet ratification path, justified in
the `tests/security/test_ssrf.py` module docstring: it is an authorization
decision on the egress boundary, one of the six paths `tests/CLAUDE.md` says
justifies near-exhaustive negative coverage.

Recount after any substantial addition:

```sh
for d in unit store integration crash scheduler security evals contract recovery observability live; do
  n=$(find tests/$d -name 'test_*.py' -exec grep -h "^def test_\|^async def test_" {} + | wc -l)
  echo "$d $n"
done
```

## Runtime mechanics worth preserving

Two fixture costs dominated the previous suite. Both fixes are carried forward
and both are load-bearing:

| Cause | Cost then | Fix |
|---|---:|---|
| `ThreadingHTTPServer.shutdown()` blocking on `serve_forever`'s default 0.5 s poll interval, in the bridge tests | 10.7 s of 28 s | `poll_interval=0.01` (`tests/contract/`) |
| `db.initialize()` replaying every migration to build a byte-identical empty database, hundreds of times | 6.3 s of 28 s | session schema template (`tests/conftest.py`) |

The schema template falls through to the real migration runner whenever a test
stages its own migration set or statement parser, or re-initializes a database
that already has content — so `tests/store/test_migrations.py` and
`tests/recovery/` still exercise the runner end to end.

**The lesson generalizes: measure fixture and teardown mechanics before
deleting coverage.** In the previous suite, removing every redundant node
identified in the 2026-07-20 audit would have saved about one second of a
28-second run.

## Recorded gaps asserted by tests

Open findings pinned by a passing test, so they cannot change unnoticed. Each
names what would close it.

The CGNAT/tailnet egress gap recorded here on 2026-07-28 was **closed** the
same day (DECISIONS.md): the tailnet is denied by default and
`[egress].tailnet_hosts` ratifies the one reminders host. Its tests moved from
asserting the gap to asserting the rule.

- **Hex tokens in URL paths** (`tests/unit/test_secrets.py`) — hex's
  16-character alphabet caps folded entropy at exactly 4.0 against a strict
  4.0 floor. The gateway's per-result redaction guards this in practice.
- **Home-relative paths in the router** (`tests/unit/test_router.py`) —
  `~/anything` is never recognized as a path, so no read tool is offered.
  Fails safe.
- **`ok` versus `okay` in the extraction prefilter**
  (`tests/unit/test_router.py`) — `ok` reaches extraction. Costs one wasted
  job, never a wrong memory.

## Where the secret guard actually sits

Recorded because assuming the wrong layer is the easy mistake
(`tests/observability/test_audit_completeness.py`):

- Request bodies on the **configuration** surfaces — schedules, MCP servers,
  ingest sources — are screened by `secret_rejector`.
- **External content** is screened by `ingest.containment`.
- `/chat` and `/task` are deliberately **not** screened: they carry the user's
  own prose, and refusing a message because it resembles a key would make the
  assistant unusable.
- `memories.write_candidate` does **not** screen. It is the low-level writer
  and its callers are trusted. A new writer must bring its own guard.
- **Reconciliation evidence** is screened by `observation.normalize` inside
  `verify_action`, since 2026-07-28. Before that it was the one durable tool
  observation that reached the receipt unscrubbed and uncapped — the verify
  handler's output does not pass through `ToolGateway.execute`, so it did not
  inherit that gate. The verdict is still read from the raw answer, so a
  redaction can never change what was observed.
- Phase-gate whole-store scanning understands nested JSON and public URL
  structure. It scans decoded path/query/fragment components rather than
  treating a compact JSON document or an entire numeric-query URL as one
  entropy token; credentials inside either structure still fail.

## Phase 9 coverage restored

The initial rebuild accidentally removed every `tests/m35/` acceptance test.
The omission was found by the 2026-07-28 M36 readiness review and is closed
with four focused tests spread by invariant:

- `unit/`: closed, total, type-strict argument shapes;
- `store/`: append-only corrections plus audit, reset math, exact-pair and
  clean-confirmed evidence only, no trust transfer;
- `integration/`: operator-only, value-opaque eligibility and corrections,
  with eligibility creating no grant.

These are now part of the “must not be deleted” contract families below.

## What must not be deleted

Contract families that stay in the offline suite unless a recorded decision
changes the underlying guarantee: transaction atomicity and crash seams,
confirmation binding and safe defaults, credential containment and redaction
and egress control, memory provenance and trust ordering, operator
authorization and audit atomicity, and the Phase 2/3 scenario matrices.

A test born from a real production failure is presumed valuable. Consolidate
it into a stronger contract test if it has become redundant; do not delete it
because its original defect is fixed.

## Adding a test

1. Read the `CLAUDE.md` in the directory it belongs in.
2. Name the invariant it protects. If none of the listed invariants fit,
   either it belongs elsewhere or the invariant list is incomplete — resolve
   which before writing it.
3. Check that file's stop list first.
4. If it pushes the directory over budget, say in the module docstring which
   invariant required it.
