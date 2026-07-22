# Test Suite Maintenance

**Status: audit and proposal only.** This document records the test-suite
shape as of 2026-07-20 and proposes a safe consolidation strategy. It does
not remove coverage, change the meaning of `pytest -q`, amend a build spec,
or authorize weakening a phase gate.

## Current shape

The offline suite collects **436 test nodes from 350 test functions**. The
remaining 86 nodes are parameterized cases, not separately maintained test
implementations. Collection takes less than one second in the current
environment.

Approximate nonblank, noncomment Python lines:

| Area | Files | Lines |
|---|---:|---:|
| `harness/` | 80 | 15,003 |
| `servers/` | 4 | 1,381 |
| `tests/` | 53 | 10,874 |

The maintenance footprint is therefore material, but the collected count
alone overstates it. Folding parameterized data into loops merely lowers the
reported number while preserving almost all runtime and assertions, and it
makes failures harder to identify. Test-node count is not the optimization
target.

The current Python 3.14 development environment also exhibits failure or
teardown hangs in a small number of async/recovery paths. The full suite
collects correctly, but deleting unrelated tests will not repair those
stalls. Runtime diagnosis and test consolidation are separate workstreams.
The last recorded Python 3.12 project verification remains 436 passed with
two live tests deselected.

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

### 2. Secret-detector false-positive corpus

`tests/m4/test_memory_extraction.py` contains a large parameterized set of
ordinary public URLs. Keep every distinct detector branch and every
production regression, but reduce synthetic examples that occupy the same
equivalence class. Secret fixture coverage itself remains exhaustive across
the supported pattern families.

Expected reduction: roughly 6–10 nodes.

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
   duration only after the suite terminates reliably.
2. Add explicit timing data and identify the slowest 10 tests. Optimize
   fixtures and process cleanup before deleting coverage.
3. Consolidate CLI presentation and URL equivalence classes first; they are
   the lowest-risk reductions.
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
