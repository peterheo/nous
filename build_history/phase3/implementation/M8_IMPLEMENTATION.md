# M8 Implementation: Durable Task State and Transitions

## Purpose

Milestone M8 establishes the durable state machine for the bounded agent loop. It adds task,
versioned plan, plan-step, action, and checkpoint persistence; immutable per-task budget snapshots;
priority-one job creation; and the initial task HTTP/CLI control surface. Agent mode remains an
explicit configuration opt-in.

## Database and Store

`harness/store/migrations/0002_agent.sql` creates `tasks`, `plans`, `plan_steps`, `actions`, and
`checkpoints`, including status/reason checks, foreign keys, unique plan versions and idempotency
keys, and status-oriented indexes. `plan_steps.tools` is an as-built addition required to preserve
the per-step tool allowlist after restart; the deviation is recorded in `DECISIONS.md`.

All Phase 3 SQL is contained in `harness/store/tasks.py`. Typed immutable records represent every
new table. JSON is serialized canonically so argument hashes, checkpoints, and tests are stable.

Task creation atomically:

1. validates the goal and optional session;
2. snapshots all configured budgets;
3. initializes spent counters and a wall-clock deadline;
4. writes `task_created`; and
5. enqueues one priority-one `agent_step` job.

## Lifecycle Contract

`LEGAL_TRANSITIONS` encodes the normative state graph. Terminal states have no outgoing edges, and
`waiting_for_external_condition` is present in schema but rejected by the M8 transition API because
its semantics remain Phase 4-only.

Every transition uses `BEGIN IMMEDIATE`, optimistic `version` matching, a single reload/retry, and
an event in the same transaction. Illegal transitions fail before mutation. The store also provides
forced deadline expiry for any non-terminal recovery state.

## Budget Snapshots

`AgentSettings` defines step, tool-call, failure, plan-revision, deadline, output-token,
read-checkpoint, and write-size limits. `budget_snapshot()` persists these values on task creation;
later config changes cannot expand an existing task's authority. Runtime counters are separately
stored in `spent`.

## API and CLI Surface

`harness/api/app.py` adds:

- `POST /task`;
- `GET /task/{id}` and `GET /tasks?status=`;
- `POST /task/{id}/cancel`;
- confirmation and reply endpoints used by later milestones.

`agent.enabled=false` returns 403 from task creation. `harness/cli/task.py` exposes create, status,
list, cancel, confirm, and reply operations with JSON output. The richer shell/run/watch renderer was
added after M12 without changing these durable contracts.

## Acceptance Coverage

`tests/m8/test_tasks.py` verifies budget snapshots, legal and illegal transitions, event/version
updates, disabled-mode 403, and create/get/list/cancel API behavior. Transaction and optimistic-retry
mechanics reuse the same store primitives exercised by M1 and the later M10/M11 crash suites.

## Repository Record

M8 shipped with M9–M12 in commit:

```text
78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates
```

No external effect, autonomous task creation, network tool, or Phase 4 state was activated.
