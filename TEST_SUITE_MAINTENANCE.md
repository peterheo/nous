# Test Suite Maintenance

**Status: audited 2026-07-20; measured and partly executed 2026-07-24.** The
proposal below is unchanged except where a section is marked DONE. Nothing
here removes a named safety or recovery contract, changes the meaning of
`pytest -q`, amends a build spec, or weakens a phase gate.

## Measured runtime (2026-07-24)

Step 2 of the recommended sequence, executed. The suite ran **566 nodes in
28.3 s**. Test *count* was not the cost; two fixture mechanics were:

| Cause | Cost | Fix | Coverage lost |
|---|---:|---|---|
| `ThreadingHTTPServer.shutdown()` blocking on `serve_forever`'s default 0.5 s poll interval, in the two bridge test files | 10.7 s (38%) | `poll_interval=0.01` | none |
| `db.initialize()` replaying every numbered migration to build a byte-identical empty database, 355 times | 6.3 s (22%) | session schema template + file copy (`tests/conftest.py`) | none |
| The remaining 566 tests' own assertions | ~11 s | — | — |

`tests/servers` was 29 tests in 13.4 s of which only 2.6 s was CPU — it was
almost entirely teardown polling, which is also the most likely explanation
for part of the "teardown hang" observation recorded below. Both fixes are
applied. Combined with the equivalence-class trims, the suite is now
**558 nodes in 11.3 s** with every prior assertion intact.

The schema template falls through to the real migration runner whenever a
test has staged its own migration set or statement parser, or re-initializes
a database that already has content — so the migration, rollback, and
idempotence tests still exercise the runner end to end.

The lesson generalizes: measure fixture and teardown mechanics before
deleting coverage. Removing *every* redundant node identified below would
have saved roughly one second of the original 28.

## Current shape

The offline suite collects **558 test nodes** (436 at the 2026-07-20 audit;
the growth is Phases 7 and 8, the reduction is the trims below). Parameterized
cases are not separately maintained test implementations. Collection takes
less than one second in the current environment.

Approximate nonblank, noncomment Python lines:

| Area | Files | Lines | (2026-07-20) |
|---|---:|---:|---:|
| `harness/` | 90 | 17,948 | 15,003 |
| `servers/` | 4 | 1,429 | 1,381 |
| `tests/` | 75 | 14,756 | 10,874 |

The maintenance footprint is therefore material, but the collected count
alone overstates it. Folding parameterized data into loops merely lowers the
reported number while preserving almost all runtime and assertions, and it
makes failures harder to identify. Test-node count is not the optimization
target.

The 2026-07-20 audit recorded failure or teardown hangs in a small number of
async/recovery paths on Python 3.14. The bridge-teardown component of that
observation was the socket-server poll interval and is fixed; on 2026-07-24
the full suite ran repeatedly and terminated reliably at 558 passed with two
live tests deselected. Runtime diagnosis and test consolidation remain
separate workstreams, and deleting unrelated tests would not have repaired
either stall.

## Coverage that remains load-bearing

These contract families should remain in the full offline suite unless a
recorded architectural decision changes the underlying guarantee:

- SQLite transaction atomicity, checkpoint recovery, crash seams, receipt
  reconciliation, exactly-once firing, and ambiguity routing.
- Confirmation binding to the exact tool, arguments, and disclosure;
  safe-default approval behavior; and denial of confirmation bypasses.
- Credential containment, observation redaction and re-scan, egress and SSRF
  controls, output caps, and prompt-injection containment.
- Memory provenance, trust ordering, supersession, tombstones, ingestion
  containment, and human-reviewed promotion.
- Operator-management authorization, mutation-plus-audit atomicity, MCP
  snapshot drift, and deny-biased policy restoration.
- The explicit Phase 2 and Phase 3 scenario matrices. `BUILD_SPEC.md` M7
  requires the 20 memory scenarios, and `BUILD_SPEC_PHASE3.md` M12 requires
  twelve agent scenarios (two in each category) plus loop detection. Later
  phase posture scenarios are likewise part of the regenerable gate evidence.

Regression tests created by a real production failure are presumed valuable.
They may be consolidated into a stronger contract test, but should not be
deleted solely because the original defect is fixed.

## Consolidation candidates

### 1. CLI presentation

`tests/test_agent_ui.py` and `tests/test_shell_polish.py` contain many narrow
assertions over banner wording, prefixes, wrapping, pulse text, help output,
and related cosmetic details. Preserve the behavioral and safety boundaries:
durable disclosures, content-free confirmation rendering, safe approval
default, terminal restoration, cancel/detach behavior, session continuity,
and actionable connection failures. Combine the remaining presentation
checks into a smaller set of representative rendering scenarios.

Expected reduction: roughly 10–15 full-suite nodes.

### 2. Secret-detector false-positive corpus — DONE (2026-07-24)

`tests/m4/test_memory_extraction.py` carried 16 ordinary public URLs where
several spelled the same slug shape (underscore, hyphen, CamelCase) and so
asserted the same detector branch. Trimmed to 12: every production-tagged
regression (`task_308bf030`, `task_965f661c`), the recorded blind-spot pair,
the hex-path case, and one case per distinct slug shape. No detector branch
and no production regression was dropped.

Reduction achieved: 4 nodes.

A third, newer instance was trimmed with it:
`tests/m33/test_partition_adversarial.py` parameterized four injection strings
across two tests, but no partition code path inspects content, so all four
asserted one branch. Reduced to two classes — a claimed-authority string and one shaped
like the operator field itself — across both paths. Reduction: 4 nodes.

### 3. Posture-report mechanics

Phase 4–7 suites separately test similar report requirements: all required
metrics present, hostile scenarios exercised, zero violations, and Markdown
rendering. Factor the generic completeness/failure behavior into a shared
posture-report contract and retain small phase-specific mapping tests. Do not
merge the underlying security scenarios merely because their report wrappers
look alike.

Expected reduction: roughly 5–8 nodes plus duplicated fixture code.

### 4. MCP bridge conformance

Firecrawl, Exa, Google Calendar, and nous-status repeat protocol framing,
catalog bounds, credential non-echo, opaque upstream errors, import
allowlisting, no-write behavior, and production-client spawn checks. Extract
a reusable bridge-conformance harness, then keep provider-specific tests for
schemas, request projection, reconciliation, and upstream behavior.

This should follow or accompany shared bridge infrastructure; deleting tests
while the bridge implementations remain separate would hide provider-specific
drift.

Expected reduction after refactoring: roughly 8–12 nodes and substantial
fixture code.

### 5. Pure schema tables

Some decision-schema and local-tool validators have multiple boundary cases
expressed as separate parameterized nodes. They may share compact table-driven
helpers, but all semantic boundary values should remain. This improves source
maintenance more than runtime or real coverage and therefore has lower
priority.

## Proposed execution tiers

The full offline acceptance command remains `pytest -q`. A recorded workflow
change (2026-07-21, `DECISIONS.md`) narrowed *when* the full run is required:
ordinary feature/bug/refactor work runs only the tests relevant to the change,
and the full `pytest -q` is required at release ceremonies — milestone
acceptance, phase-gate regeneration, and version updates. That change did not
redefine what `pytest -q` collects; it remains the full offline suite and the
acceptance signal for those ceremonies. A future tiering change should preserve
that full ceremony signal while adding a faster local command:

| Tier | Intended contents | Target |
|---|---|---:|
| Fast local | Deterministic unit and contract tests; no long scenario matrices or process-spawn conformance | 275–325 nodes |
| Full offline | Every safety, recovery, scenario, and posture test required before merge | 350–380 nodes after consolidation |
| Live ceremonies | Explicitly selected real-model, provider, deployment, and containment checks | Unchanged; never part of the offline default |

Moving acceptance scenarios out of `pytest -q` would conflict with the
current project workflow and must not happen as an incidental pytest-marker
change. If the default command is redefined, update the governing workflow
and phase-gate regeneration commands in the same recorded decision.

## Recommended sequence

1. Diagnose the Python 3.14 failure/teardown hangs; measure file-level
   duration only after the suite terminates reliably. PARTLY DONE: the bridge
   teardown stall was the 0.5 s socket-server poll interval and is fixed; any
   remaining async/recovery stall is undiagnosed.
2. Add explicit timing data and identify the slowest 10 tests. Optimize
   fixtures and process cleanup before deleting coverage. DONE — see
   "Measured runtime" above; both fixture optimizations landed and the two
   lowest-risk trims followed.
3. Consolidate CLI presentation and URL equivalence classes first; they are
   the lowest-risk reductions. URL classes DONE. CLI presentation NOT DONE
   and now low priority: `tests/test_agent_ui.py` and
   `tests/test_shell_polish.py` together run in 0.13 s, so consolidating them
   is a maintenance decision with no runtime argument behind it.
4. Refactor shared posture and bridge contracts, then remove only the tests
   made genuinely redundant by those shared implementations.
5. Run the full offline suite, all posture generators, and Ruff after each
   tranche. Record the before/after node count, runtime, and removed contract
   mapping.
6. Consider a fast local tier only after the consolidated full suite is green
   and reproducible.

## Guardrail

A lower number is not success by itself. The useful targets are less fixture
duplication, faster reliable feedback, clearer failure ownership, and no loss
of a named safety or recovery contract. A full suite below roughly 350 nodes
would need coverage or mutation-testing evidence demonstrating that the more
aggressive reduction did not weaken those contracts.
