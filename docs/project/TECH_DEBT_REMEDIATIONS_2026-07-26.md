# Technical-debt remediations — 2026-07-26

## Status

Proposed follow-up work. None of the remediations in this document are
implemented merely by recording them here.

The correctness, bounded-resource, persistence, and low-risk duplication
findings from the two 2026-07-26 code reviews were completed in commit
`cc19383`. This document records the maintainability work intentionally left
after that repair.

## Goals

- Reduce the regression surface of application composition and dispatch code.
- Make agent-runtime ownership explicit.
- Consolidate genuinely shared bridge infrastructure without weakening
  provider-specific security validation.
- Remove small redundancies when nearby code is already being changed.
- Add a practical complexity guard after the largest roots are decomposed.

These are behavior-preserving refactors. They do not authorize new features,
phase-gated behavior, stop-line changes, schema changes, or changes to the
three transaction contracts in the build specification.

## Priority 1 — decompose concentrated composition roots

### HTTP application

`harness/api/app.py:create_app()` owns dependency construction, application
lifecycle, health reporting, and nearly every HTTP route.

Remediation:

- Introduce focused `APIRouter` modules for chat, tasks, memories, MCP,
  schedules, ingestion, and operator-only functions.
- Put shared runtime dependencies in a small typed services container.
- Keep authentication, tool-context exclusion, feature gates, and secret
  rejection explicit at each affected router boundary.
- Preserve the current public paths, status codes, response models, lifecycle
  order, and audit events.

Acceptance:

- Existing API tests pass without changing their externally observable
  expectations.
- Route registration and dependency construction are independently testable.
- `create_app()` becomes composition code rather than the implementation of
  route behavior.

### Background worker

`harness/jobs/worker.py:Worker` has a wide constructor and `run_once()` owns
schedule firing, agent execution, maintenance scheduling, and dispatch for
multiple enrichment job kinds.

Remediation:

- Replace the job-kind branch chain with a handler map.
- Pass handlers a typed dependency bundle rather than expanding the worker
  constructor further.
- Keep priority, idle gating, claim/complete/fail behavior, cancellation
  handling, and liveness reporting unchanged.

Acceptance:

- Each supported job kind has a focused handler test.
- Unknown or disabled job kinds retain their current behavior.
- Worker resiliency, scheduling, and maintenance-throttling tests remain green.

### Tool gateway

`harness/tools/gateway.py:ToolGateway.execute()` combines admission, execution,
redaction, observation normalization, receipt generation, and external-tool
handling.

Remediation:

- Extract focused internal components for admission, local/external dispatch,
  and observation normalization.
- Preserve the exact safety-gate order and fail-closed behavior.
- Keep `ToolGateway` as the stable public boundary.

Acceptance:

- Existing gateway, egress, MCP, confirmation, secret-redaction, and receipt
  tests remain green.
- No extracted component can bypass the registry allowlist, path policy,
  egress policy, confirmation policy, or observation redaction.

## Priority 2 — clarify agent-runtime ownership

`harness/agent/graph.py` imports several private execution helpers from
`harness/agent/loop.py`, while `loop.py` is also the public iteration facade.
`run_iteration()` constructs checkpoint-saver instances separately from the
one owned by the cached graph, and the graph cache retains up to 32
database-keyed graphs.

Remediation:

- Move graph-independent action, budget, criteria, write-precondition, and
  decision-repair primitives into `harness/agent/execution.py`.
- Keep `loop.py` as the public `run_iteration()` / `run_and_reschedule()`
  facade.
- Introduce one runtime object that owns the compiled graph and its
  `NousSQLiteSaver`.
- Replace or explicitly clear the database-keyed graph cache so closed test
  databases are not retained.
- Remove the self-satisfying task-version assertion or replace it with a check
  against independently loaded state.

Acceptance:

- Interrupt/resume, cancellation, pending-action recovery, checkpoint
  compatibility, and terminal cleanup tests remain green.
- `graph.py` no longer imports private names from `loop.py`.
- One database runtime uses one saver/serializer instance.
- No confirmed action can resume without its matching durable interrupt.

## Priority 3 — finish bridge consolidation

Exa and Firecrawl share the JSON-RPC stdio runtime but still duplicate origin
validation, no-redirect HTTP setup, canonical encoding, credential redaction,
bounded response reading, and argument validation. Google Calendar retains a
separate JSON-RPC loop because the current shared runtime assumes every tool is
read-only.

Remediation:

- Extend `servers/stdio_mcp.py` tool metadata to carry accurate read-only,
  destructive, and open-world annotations.
- Migrate `servers/gcal_bridge.py` to the shared stdio runtime only after it can
  describe write tools accurately.
- Extract a dependency-free HTTP bridge utility for strict base-origin
  validation, redirect refusal, bounded response reads, and safe error
  normalization.
- Keep provider authentication headers, OAuth refresh, request schemas,
  response normalization, URL policies, and credential redaction in the
  provider adapters where their semantics differ.

Acceptance:

- Exa, Firecrawl, and Google Calendar bridge integration tests remain green.
- Tool annotations remain accurate for both reads and writes.
- Redirects remain refused, response limits remain enforced, and no
  credential value can reach stdout or an MCP error.
- Standalone bridges remain stdlib-only and do not import the application
  package.

## Opportunistic cleanup

These items are safe to address with the nearest related refactor; they do not
justify a wide change by themselves:

- replace the three MCP/schedule/ingestion operator and secret-rejection
  triplets in `harness/api/app.py` with parameterized factories;
- share deadline-expiry handling between `harness/agent/loop.py` and
  `harness/agent/recover.py`;
- centralize checkpoint schema-mismatch message construction;
- avoid recomputing the incomplete-step list in `refuse_finish`;
- remove the one-line `_receipt()` wrapper in `harness/agent/loop.py`; and
- remove the unused `session` parameter from `harness/router/rules.py:decide()`
  unless a concrete routing rule requires it.

Each cleanup must preserve existing audit events, error details that form a
tested contract, and fail-closed behavior.

## Complexity guard

An advisory `ruff check --select C901` scan reports 33 functions above the
default complexity threshold. Many are validation or policy functions whose
branching reflects real domain rules, so enabling a repository-wide threshold
immediately would create noise.

After the Priority 1 decomposition:

- record a reviewed baseline for the remaining intentional exceptions;
- enable `C901` selectively or with explicit per-file exceptions; and
- reject new complexity regressions rather than requiring unrelated functions
  to be rewritten in the same change.

## Explicit non-removals

The following may look old or dormant but are intentional and must not be
deleted as generic cleanup:

- numbered SQLite migrations;
- historical design snapshots and `build_history/` records;
- dormant lifecycle, grants, and answer-distillation paths governed by the
  phase specifications and feature gates;
- legacy fake-LLM behavior retained by compatibility tests;
- the task CLI and `harness/cli/agent_ui.py`, which are live operator
  surfaces; and
- deployment backup and restore-drill scripts.

Removing any of these requires separate evidence that its contract,
operational use, or governance requirement has ended.

## Suggested execution order

1. Split API routers and dependency construction.
2. Introduce worker handlers and a typed dependency bundle.
3. Split the gateway pipeline while preserving safety-gate order.
4. Establish explicit agent execution/runtime ownership.
5. Finish bridge consolidation.
6. Apply opportunistic cleanup and introduce the complexity baseline.

Run targeted tests after each refactor. Because these changes collectively
form a major architecture-maintenance stage, run the full offline suite,
configured Ruff checks, and formatting check before declaring the stage
complete.
