# Codebase Review — 2026-07-26

## Scope

This review examined the Python application, storage layer, agent runtime,
background worker, local tools, MCP bridges, reminder adapter, migrations, and
focused tests for:

- defects and behavioral incongruities;
- avoidable performance costs;
- unbounded or append-only growth;
- overengineering and concentrated complexity;
- duplicated implementation; and
- concrete refactoring opportunities.

No implementation changes were made as part of the review.

## Executive summary

The codebase has strong transaction boundaries, defensive validation, and broad
test coverage, but several important issues remain:

1. Concurrent chat commits can preserve atomicity while violating conversational
   causality, and partition changes do not participate in session versioning.
2. Local file tools perform unbounded filesystem work that continues after an
   asynchronous timeout.
3. The deterministic time tool can generate nonexistent daylight-saving times.
4. Retrieval can discard all useful context after one oversized high-ranked
   candidate.
5. Reconstructible LangGraph snapshots are retained indefinitely.
6. Append-only job and event hot paths perform full scans.
7. Frequent SQLite connection setup and per-memory provenance lookups add
   avoidable overhead.
8. Complexity is concentrated in a few large composition roots and state
   dispatchers.
9. MCP bridge infrastructure and serialization helpers contain notable
   duplication, while the job-state contract has minor inconsistencies.

## Findings

### 1. High — concurrent chat commits can create causally invalid history

`harness/store/sessions.py:346` retries `commit_turn()` after a
`VersionConflict` by loading the latest version and committing the already
generated user/assistant pair again.

This preserves database atomicity but not conversational causality:

1. Requests A and B load the same transcript and session version.
2. Both generate responses from that transcript.
3. A commits first.
4. B conflicts, reloads only the version, and appends its old response after A.
5. B's response now appears to follow a turn it never saw.

`tests/m1/test_store.py:77` explicitly accepts a stale expected version and
asserts that the second pair is appended, so the current tests codify this
behavior.

There is a related partition-isolation race. `set_partition()` at
`harness/store/sessions.py:104` changes the session partition without incrementing
the session version. A chat can retrieve and generate with one partition, have
the partition changed concurrently, and still commit successfully into the
now-different session context.

#### Proposed refactor

- Do not retry `VersionConflict` below the model-generation boundary.
- Return `409 Conflict`, or serialize the complete
  load → retrieve → generate → commit operation per session.
- Increment the session version whenever its partition changes.
- If automatic retry is desired, repeat retrieval and generation from the new
  transcript rather than retrying only the database write.
- Add regression tests for overlapping requests and a partition change during
  generation.

### 2. High — local file tools perform unbounded, non-cancellable work

`read_file()` and `search_files()` at `harness/tools/builtin.py:43` read complete
files. `search_files()` recursively enumerates the entire workspace, reads every
matching file, and accumulates every matching line before returning.

The gateway caps the serialized output only after the handler finishes.
`harness/tools/gateway.py:369` executes local handlers with
`asyncio.to_thread()` inside `wait_for()`. Cancelling the await does not terminate
the underlying worker thread, so a timed-out filesystem search continues
consuming I/O and CPU. Repeated calls can leave multiple expensive searches
running after their callers have already received timeout results.

`list_directory()` has a smaller version of the same problem: it gathers every
entry before output limiting.

#### Proposed refactor

- Enforce maximum file size before reading.
- Stream text instead of using unbounded `read_text()`.
- Bound files visited, directory entries, matches, bytes read, and result bytes.
- Stop scanning as soon as the result budget is exhausted.
- Pass a deadline or cancellation event into handlers that can run for a
  meaningful duration.
- Test that oversized reads and broad searches stop work, not merely truncate
  their eventual output.

### 3. Medium — `next_occurrence` can return nonexistent local times

`next_occurrence()` at `harness/tools/builtin.py:139` uses `datetime.replace()` on
a zoned datetime without validating daylight-saving transitions.

A focused reproduction returned:

```text
2026-03-08T02:30:00-05:00
```

for `America/New_York`, even though 02:30 does not exist on that spring-forward
date.

Ambiguous fall-back times also have no explicit fold policy.

#### Proposed refactor

- Construct candidate local times and round-trip them through UTC.
- Detect nonexistent and ambiguous local times.
- Adopt an explicit policy: reject, shift forward to the next valid instant, or
  choose a documented fold.
- Add spring-forward and fall-back test cases for representative IANA zones.

### 4. Medium — retrieval stops after one oversized candidate

`select_injected()` at `harness/memory/retrieval.py:298` uses `break` when a
candidate exceeds the remaining token budget:

```python
if used + cost > token_budget:
    break
```

This prevents lower-ranked, smaller candidates from being considered. A focused
reproduction with an oversized top result and a small second result returned an
empty selection even though the second result fit.

The context assembler already uses skip-and-continue behavior for non-history
context, making these two admission stages incongruent.

#### Proposed refactor

- Replace `break` with `continue`.
- Add a regression test with an oversized first candidate and a fitting later
  candidate.
- Consider consolidating token admission into the context assembler, which
  measures the fully rendered content including labels, provenance, subject
  keys, and artifact references.

### 5. Medium — LangGraph snapshots grow without bound

`NousSQLiteSaver.aput()` at `harness/agent/checkpoint.py:157` stores another
serialized graph snapshot at node boundaries. A single interrupted action already
creates multiple `graph_checkpoints` rows, as asserted by
`tests/m9/test_langgraph_stage2.py:142`.

The production path deletes snapshots only when `aprepare_thread()` at
`harness/agent/checkpoint.py:101` encounters incompatible reconstructible state.
The general `adelete_thread()` method is otherwise unused outside tests.

Consequently, completed, failed, cancelled, and ordinary iteration-boundary tasks
retain all graph BLOBs indefinitely. This is especially redundant because the
recorded compatibility policy classifies completed-iteration graph state as
derived and reconstructible from canonical task rows.

#### Proposed refactor

- Retain graph checkpoints only while an unconfirmed approval interrupt is
  suspended.
- Delete the thread after a successful resume, a terminal task state, or an
  ordinary completed iteration boundary.
- Add a bounded maintenance action or migration to prune existing snapshots for
  terminal tasks.
- Preserve the separate `checkpoints` audit table; it serves a different durable
  contract.
- Add a retention test that completes a task and asserts that derived graph rows
  are removed.

### 6. Medium — append-only queue and event hot paths lack indexes

The original `jobs` and `events` definitions in
`harness/store/migrations/0001_init.sql:30` have no indexes supporting their
frequent filters.

SQLite query-plan inspection confirmed full scans for:

- job claiming in `harness/store/jobs.py:228`;
- latest task-event lookup in `harness/store/events.py:108`;
- schedule-fire deduplication;
- the global daily schedule-fire count; and
- queued agent-step deduplication.

`enqueue_step()` at `harness/store/tasks.py:1470` loads every queued agent-job
payload and parses the JSON in Python to find a matching `task_id`.

Both tables are append-only in the current implementation, so these costs grow
with runtime history rather than active workload.

#### Proposed refactor

Add indexes based on measured query plans, such as:

- a partial queued-job claim index supporting kind, priority, creation order,
  and readiness;
- `(task_id, type, event_seq DESC)` for latest task events;
- `(type, event_seq)` for event-tail consumers;
- `(type, created_at)` for time-window counts; and
- a partial expression index on
  `json_extract(payload, '$.task_id')` for queued `agent_step` jobs.

Move agent-step deduplication into a single SQL lookup. Consider a unique partial
expression index if the intended invariant is at most one queued step per task.

Schedule deduplication could similarly use an expression index, potentially
unique after existing data is audited:

```sql
json_extract(payload, '$.schedule_id'),
json_extract(payload, '$.scheduled_fire_time')
```

restricted to `type = 'schedule_fired'`.

### 7. Medium/low — excessive SQLite connection and provenance-query overhead

Every `Database.connect()` call at `harness/store/db.py:26`:

- opens a new SQLite connection;
- enables extension loading;
- loads `sqlite-vec`;
- enables foreign keys; and
- executes `PRAGMA journal_mode=WAL`.

The extension and foreign-key setup are connection-local, but WAL mode is
persistent and should be established during initialization rather than every
read.

There are also N+1 provenance lookups. `context_content()` at
`harness/memory/retrieval.py:225` may open separate connections for source and
artifact metadata for each selected memory. A tool-observation memory can query
the same artifact once in `provenance_label()` and again in `context_content()`.

#### Proposed refactor

- Move WAL configuration to database initialization/startup.
- Batch source and artifact metadata for all selected memory IDs.
- Pass the already loaded artifact into provenance rendering instead of looking
  it up twice.
- For related read sequences, consider a bounded read-unit-of-work connection
  without weakening the existing write transaction contracts.

### 8. Maintainability — complexity is concentrated in oversized roots

An advisory complexity scan identified the following concentrations:

- `create_app()` at `harness/api/app.py:370`: complexity 182 and 487 statements;
- `Worker.run_once()` at `harness/jobs/worker.py:132`: complexity 25;
- `ToolGateway.execute()` at `harness/tools/gateway.py:287`: complexity 27; and
- `_execute_external()` at `harness/tools/gateway.py:505`: complexity 18.

`Worker.__init__()` also accepts 24 parameters. It owns scheduling, agent
execution, maintenance generation, and dispatch for seven enrichment job kinds.

After the LangGraph migration, `harness/agent/graph.py:19` imports several private
execution helpers from `loop.py`. `loop.py` is now simultaneously a public runtime
facade and an implicit shared-helper module, which obscures ownership.

#### Proposed refactor

- Split the HTTP surface into focused `APIRouter` modules for chat, tasks,
  memories, MCP, schedules, ingestion, and operator functions.
- Introduce a small typed runtime-services container for shared dependencies.
- Replace the worker's job-kind branch chain with a handler map whose handlers
  receive a typed dependency bundle.
- Move graph-independent action and completion primitives into an explicit
  `harness/agent/execution.py` module.
- Split gateway policy admission, execution, and observation normalization into
  focused components while preserving the current safety-gate order.

The LangGraph framework itself is not shown by this review to be unnecessary; it
supports the accepted durable approval model. The avoidable complexity lies in
retained derived state and unclear helper ownership.

### 9. Low — duplicated and incongruent implementations

#### MCP bridge duplication

`servers/exa_bridge.py` and `servers/firecrawl_bridge.py` duplicate most of their:

- command-line parsing;
- origin and URL validation;
- JSON encoding;
- credential redaction;
- no-redirect HTTP setup;
- response-size enforcement;
- JSON-RPC responses;
- MCP tool dispatch; and
- stdio server loop.

The provider-specific tool schemas and response normalization are relatively
small compared with the shared runtime.

Extract a stdlib-only `servers/stdio_mcp.py` runtime and retain provider adapters
as small declarative modules.

#### Canonical JSON duplication

Canonical JSON serialization is separately implemented in task, schedule, MCP,
grant, bridge, and reminder modules. Consolidate it within valid dependency
boundaries:

- one harness utility for application/store modules; and
- one stdlib server utility for standalone bridges.

Do not make standalone bridge processes import broad harness modules merely to
remove a one-line duplicate.

#### Job-state contract mismatch

`jobs.requeue()` at `harness/store/jobs.py:119` documents requeueing a dead job,
and the CLI advertises only that operation, but the implementation accepts both
`dead` and `done`. The schema also permits a `failed` status that the job runtime
does not write or report.

Either:

- restrict requeue to `dead` and remove the unused `failed` state; or
- explicitly define a separate replay operation for completed jobs, with
  per-kind idempotency analysis.

## Recommended implementation order

1. Fix session concurrency and partition versioning.
2. Bound local file tools and add real cancellation/deadline behavior.
3. Correct DST handling and retrieval admission.
4. Add graph-checkpoint cleanup.
5. Add measured job/event indexes and SQL-side agent-job deduplication.
6. Batch provenance reads and move WAL initialization.
7. Split the API, worker dispatch, gateway pipeline, and agent helper ownership.
8. Consolidate MCP bridge infrastructure and small serialization duplicates.

The three inviolable transaction contracts in the build specification should
remain unchanged during these refactors.

## Validation performed

- Configured lint:

  ```text
  ruff check .
  All checks passed.
  ```

- Focused tests:

  ```text
  45 passed
  ```

  Covered:

  - `tests/m1/test_store.py`
  - `tests/m5/test_retrieval.py`
  - `tests/m9/test_langgraph_stage2.py`
  - `tests/maintenance/test_worker_resiliency.py`
  - `tests/servers/test_firecrawl_exa_bridges.py`

- Advisory complexity checks were run separately from the configured lint rules.
- SQLite `EXPLAIN QUERY PLAN` confirmed full scans on the identified queue and
  event queries.
- Focused reproductions confirmed:

  - an empty retrieval result when a smaller lower-ranked memory fit; and
  - a nonexistent `America/New_York` spring-forward timestamp.

The full release suite was not run because this was a read-only review rather
than a release ceremony or implementation change.

## Implementation follow-up

The concrete correctness and bounded-growth findings were implemented in the
follow-up worktree:

- stale session commits now return `409` instead of appending a response
  generated from an obsolete transcript, and partition changes increment the
  session version;
- local file reads, searches, and directory listings have explicit work
  budgets, while gateway timeouts signal cooperative cancellation to worker
  threads;
- `next_occurrence` normalizes nonexistent DST times forward by the transition
  gap and selects fold 0 for ambiguous times;
- retrieval skips oversized candidates and preserves lexical-only candidates
  when a vector-distance ceiling is configured;
- LangGraph snapshots are removed after terminal task transitions, safe
  cancellations, and startup expiry; live-task state remains available for
  continued iterations and suspended approval resumes;
- migration `0015_hot_path_indexes.sql` adds the measured job/event indexes,
  and queued agent-step deduplication is now a SQL lookup;
- completed jobs are pruned in bounded batches, WAL mode is established once
  during initialization, and provenance/artifact reads are batched;
- dead-job requeue no longer silently accepts completed jobs, and migration
  `0015` maps the unused legacy `failed` status to `dead` before removing it
  from the table contract;
- Exa and Firecrawl share a stdlib-only MCP stdio runtime; canonical harness
  JSON, receipt envelopes, strike accounting, ranking, and loop detection are
  consolidated.

Post-implementation validation: 717 passed, 2 deselected;
`ruff check .` and `ruff format --check .` clean.

The large composition-root decomposition proposed in finding 8 (API routers,
worker handler map, and gateway component split) remains a separate
architecture-only refactor. It was intentionally not mixed into the
correctness and persistence repair because it would substantially widen the
regression surface without closing an additional behavioral defect.
