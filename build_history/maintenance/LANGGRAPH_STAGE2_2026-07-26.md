# LangGraph Stage 2 — durable checkpoints and interrupts

Date: 2026-07-26

## Outcome

Stage 2 of `docs/plans/LANGGRAPH_INTEGRATION_PLAN.md` is implemented. The existing agent
graph now persists its snapshots in Nous' SQLite database and confirmation-gated
actions pause with LangGraph `interrupt()` and resume with `Command(resume=...)`.

## Implementation

- Migration `0014_graph_checkpoints.sql` adds `graph_checkpoints` plus the
  companion pending-write table `graph_checkpoint_writes`. Both are task-keyed
  and separate from the existing `checkpoints` audit table.
- `harness/store/graph_checkpoints.py` owns all SQL and uses the existing
  `BEGIN IMMEDIATE` transaction helper.
- `harness/agent/checkpoint.py` implements `BaseCheckpointSaver`'s asynchronous
  get, list, put, pending-write, and thread-delete contracts with the pinned
  LangGraph serializer.
- Graph state no longer carries `ToolSpec`: its live handler/verification
  callables are runtime dependencies and resumed nodes re-resolve the durable
  tool ID from the registry.
- `dispatch_action` now raises an interrupt containing only `action_id`,
  `tool_id`, and disclosure. On resume it verifies that the exact action is
  still pending, durably confirmed, and attached to the running task before
  calling the unchanged execution path.
- `run_iteration` recognizes the confirmed pending action created by the
  existing `tasks.confirm_action` trigger, verifies a matching persisted
  interrupt, and resumes it while updating the invocation trace ID.
- The procedural `resume_confirmed_action` node and its edge were deleted.

## Compatibility and failure policy

`GRAPH_CHECKPOINT_SCHEMA_VERSION` is stored on every snapshot. Any incompatible
node, channel, or state-schema change must bump it. State saved at a completed
bounded iteration is derived and is safely discarded/rebuilt from durable task
rows. A mismatched suspended confirmation or a confirmed action without its
exact durable interrupt fails closed before tool execution. There is deliberately
no reconstruction or procedural fallback for approvals: deployments must
drain/cancel in-flight confirmations or explicitly migrate their snapshots before
an incompatible graph ships.

This preserves the gateway as the final authority. It still independently
checks the action ID, argument/disclosure hashes, idempotency key, and
confirmation timestamp on every resumed effect.

## Verification

- Stage 2 acceptance tests cover migration shape, saver restore/list behavior,
  durable interrupt payloads, reconstruction before resume, one action only,
  no second step spend, safe boundary reconstruction, and missing/incompatible
  approval fail-closed behavior.
- Governed agent surface: 111 passed.
- Full offline suite: 706 passed, 2 live tests deselected, with the one existing
  FastAPI TestClient deprecation warning.
- `ruff check .`, `ruff format --check .`, `uv lock --check`,
  `docker compose config --quiet`, `uv pip check`, and `git diff --check`
  passed.
