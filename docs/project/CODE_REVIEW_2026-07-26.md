# Codebase review — 2026-07-26

Full-repo review for defects, inefficiencies, overengineering, and
incongruities, performed immediately after commit `9d849cb` ("LangGraph
integration"). Review emphasis: the new LangGraph runtime
(`harness/agent/graph.py`, `checkpoint.py`, `store/graph_checkpoints.py`),
then the store, gateway, worker, retrieval, and API layers.

**Verification at review time:** full offline suite green (709 passed,
2 deselected), `ruff check .` and `ruff format --check .` clean.

## Guard checks that passed

- The langsmith telemetry hazard is closed in all three required places:
  `LANGSMITH_TRACING`/`LANGCHAIN_TRACING_V2` set in the Dockerfile,
  docker-compose, and `tests/conftest.py`; a socket-refusal test covers a
  full graph iteration (`tests/m9/test_langgraph_runtime.py:112`); the
  `tests/m18` AST scan now confines `langgraph`/`langchain_core` to
  `harness/agent/`.
- The two-place artifact-distillation allowlist agrees:
  `{None, "calendar_event"}` check at `harness/tools/registry.py:133` vs the
  tool-name tag at `harness/mcp/manager.py:318`.
- LangGraph state-channel carryover between `ainvoke` calls on the same
  thread (a known footgun) is handled correctly: every consumer of
  `criteria`, `denial`, `fail_reason`, etc. is only reachable through a node
  that freshly wrote it in the current run.
- The interrupt/resume path re-validates durable confirmation on both sides
  (`dispatch_action` node and `run_iteration`), and node-level `interrupt()`
  re-execution on resume is idempotent via the actions idempotency-key
  replay.

## Defects and material inefficiencies (ranked)

### 1. `graph_checkpoints` grows without bound and outlives memory deletion

Nothing in production ever calls `delete_thread` — only the schema-mismatch
path (`harness/agent/checkpoint.py:117`) and one test. Every super-step of
every iteration serializes the entire `IterationState` — including
`messages` (the fully assembled prompt: tool schemas, core memory,
retrieved memories, observations) — into `graph_checkpoints` +
`graph_checkpoint_writes`. Rows survive task completion forever (the
`ON DELETE CASCADE` fires only if a `tasks` row is deleted, which never
happens).

Consequences:
- Multi-MB of blob per task accreting in the single SQLite file
  (~a dozen full-state snapshots per iteration).
- Governance-relevant: when a memory is deleted/tombstoned under the §5.1
  deletion contract, serialized copies inside `retrieved_memories` /
  `messages` in old checkpoint blobs persist indefinitely. The checkpoint
  store is a new durable surface outside every memory-lifecycle control.

Suggested fix: delete the thread's graph checkpoints at (or right after)
terminal transitions — `complete_task`, `fail_task`, cancel, expire. A
completed bounded iteration is reconstructible from durable task rows,
which is exactly the rationale `aprepare_thread` already states.

### 2. Reconciliation polls externally every 2 s with no backoff

`run_and_reschedule` (`harness/agent/loop.py:515`) re-enqueues at `+2s`
whenever a task is `waiting_for_external_condition`; each firing runs a
real external verify call via `verify_external_action`. A provider stuck at
"pending" gets ~900 calls over a 1800 s deadline. Exponential (or fixed
30–60 s) backoff preserves semantics at a fraction of the calls.

### 3. `max_vector_distance` silently disables the lexical retrieval arm

`harness/memory/retrieval.py:411`: the final filter keeps only memories in
`admitted_by_distance`, which is built exclusively from vector matches. Any
memory found only by FTS (keyword hit outside the vector top-k) is dropped
whenever the knob is set. Dormant today (default `None`), and the existing
test (`tests/m5/test_retrieval.py:150`) doesn't cover the lexical-only
case. Setting the knob would quietly defeat half the hybrid design. Fix:
drop only vector-sourced items beyond the distance, or document + test the
intended interplay.

### 4. Mid-execution crash strands a task until process restart

If an iteration dies between `dispatch_action` committing and the receipt
landing (task `waiting_for_tool`, pending action, no receipt), the job
retry runs `load_pending_action` → route `"end"`
(`harness/agent/graph.py:154`) and completes without recovery;
`run_and_reschedule` does not re-enqueue for `waiting_for_tool`. Recovery
exists only in `recover.reconcile` at worker startup. Parity with the
pre-LangGraph loop (not a regression), and it surfaces as a dead job in
`/health` — but in-process recovery (e.g. running the reconcile logic when
`load_pending_action` meets a `waiting_for_tool` task) would close the gap.

### 5. `jobs` table `done` rows are never pruned

Every chat turn and agent step enqueues jobs; nothing deletes them. Unlike
`events` (explicitly the audit record) and `checkpoints` (write-only by
spec), `jobs` is not documented as an audit surface, and
`tasks.enqueue_step` (`harness/store/tasks.py:1479`) plus
`schedule_maintenance` scan tables that only grow. A sweep of old `done`
rows keeps those scans flat.

## Minor / nits

- Self-satisfying invariant: `assert state["task_version"] ==
  state["task"].version` in the `_node` wrapper
  (`harness/agent/graph.py:109`) compares values only ever written
  together; it can catch nothing except deserialization corruption, and
  vanishes under `python -O`.
- No-op host check: `prepare_dispatch` (`harness/agent/graph.py:640`) sets
  `host = spec.hosts[0]` then checks `host not in spec.hosts` — only
  `web_fetch` can fail this; for every other external tool it is dead code
  that reads like a real check.
- `run_iteration` builds a fresh `NousSQLiteSaver` (and serializer) per
  call just for `aprepare_thread` while the cached graph already owns one.
- `NousSQLiteSaver.alist` (`harness/agent/checkpoint.py:147`) materializes
  every checkpoint row, then filters/limits in Python, with N+1 write loads
  per row. Cold today; degrades as finding 1 accretes rows.
- `iteration_graph` `lru_cache(maxsize=32)` pins up to 32 compiled graphs
  keyed by `Database`. Fine in production (one DB); never releases across
  long test sessions.

## Redundancies

Worth consolidating:

1. **Failure-strike increment in four places.** "Read `spent`, bump
   `failures` + `consecutive_failures`, write back with an event" is
   hand-rolled in `tasks.deny_decision` (`harness/store/tasks.py:1298`),
   `record_decision_failure` (`harness/agent/graph.py:452`), and
   `refuse_complete_step` (`harness/agent/graph.py:801`), with the inverse
   reset inside `complete_action`. Strikes are exactly where task deaths
   come from (see budget-exhausted diagnosis log), so the policy should be
   one `tasks.record_strike(...)` helper.
2. **Receipt envelope hand-built five times.** The
   `{"error", "ok", "output", "tool_id", "truncated"}` literal appears in
   `_receipt` (`harness/agent/loop.py:73`), the
   `target_changed_since_dispatch` receipt (`loop.py:206`),
   `record_external_verdict` (`harness/agent/graph.py:198`), and twice in
   `recover.py` (`:56`, `:78`). The shape is load-bearing — observational
   evidence paths (`latest.ok`) resolve against it — so it deserves one
   constructor.
3. **Four-key sort cascade duplicated verbatim** in
   `fuse_rankings` (`harness/memory/retrieval.py:291-294`) and the
   post-staleness rescore (`:407-410`): id → created_at → source trust →
   score. Extract a `_rank(fused)` helper so the rescore path cannot drift.
4. **Two independent identical-observation loop detectors:**
   `_execute_action` (`loop.py:288-301`, emits `loop_detected`) and
   `load_observations` (`graph.py:327`, routes to revise/fail). Different
   windows and consequences, no cross-reference; at minimum comment the
   relationship, ideally one detector feeds both.

Smaller, defensible as-is:

5. Operator-guard triplets in `app.py`
   (`require_{mcp,schedule,ingest}_operator`,
   `reject_{mcp,schedule,ingest}_secret`) differ only by flag/detail
   string; a parameterized factory collapses six functions to two.
6. Deadline-expiry sequence duplicated between `_budget_failure`
   (`loop.py:85-93`) and startup `reconcile` (`recover.py:19-28`).
7. Schema-mismatch error message formatted identically in
   `checkpoint.py:53` and `:112`.
8. `refuse_finish` recomputes the `incomplete` list `dispatch_decision`
   just computed (`graph.py:488` vs `:912`).
9. `tasks.py` transaction boilerplate (select → raise → mutate → re-select)
   repeats across ~8 functions — deliberately left alone: the repetition
   keeps each transaction contract self-contained and readable.

Not redundant despite appearances: `_criteria` in both `prepare_decision`
and `evaluate_completion` is a cache-with-fallback (recompute only when the
first pass didn't run); the graph's route-string + `_wire` ceremony buys
the enforced "routing is a pure state lookup" property and the uniform
error edge.

## Disposition

Implemented in the follow-up worktree:

- graph checkpoints are deleted after terminal graph transitions, safe
  cancellations, and startup expiry; live-task snapshots remain available to
  LangGraph until the task reaches a terminal boundary;
- external reconciliation now waits 30 seconds between checks;
- lexical-only retrieval survives `max_vector_distance`;
- an in-process retry reconciles a task stranded in `waiting_for_tool`;
- old completed jobs are pruned in bounded batches, with the latest
  consolidation scheduling state retained;
- failure strikes, receipt envelopes, ranking order, and identical-observation
  detection now use shared implementations;
- the no-op host check was removed; and
- checkpoint listing pushes an unfiltered limit into SQLite.

Validation after implementation: full offline suite green (717 passed,
2 deselected), `ruff check .` and `ruff format --check .` clean. The
architecture-only API/worker/gateway decomposition remains a separate
refactor; it is not required to close the defects ranked above.
