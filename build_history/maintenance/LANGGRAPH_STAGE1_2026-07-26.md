# LangGraph Stage 1 implementation — 2026-07-26

## Scope

Implemented only Stage 1 of `docs/plans/LANGGRAPH_INTEGRATION_PLAN.md`: LangGraph now
orchestrates one agent iteration while Nous continues to own persistence,
memory, tools, safety, receipts, provenance, scheduling, and recovery. Stage 2
checkpoint persistence and confirmation interrupts remain unbuilt.

## Implementation

- Added `harness/agent/graph.py` with explicit state, runtime-only dependency
  handles, pure routing, error edges, and the ratified durable-effect nodes.
- Reduced `harness/agent/loop.py::run_iteration` to graph invocation, exact
  exception re-raise, and cancellation restoration. Removed `_call_tool`.
- Kept the leaf helpers and every store/gateway transaction boundary unchanged.
- Set `thread_id = task_id` and `recursion_limit = 50`; the graph factory keeps a
  `checkpointer` parameter for Stage 2.
- Added the exact LangGraph 1.2.9 dependency and regenerated both lockfiles.
- Disabled LangSmith tracing in test and container environments, disabled its
  pytest plugin, added a no-egress iteration test, and generalized the SDK
  import-boundary scan.

## Compatibility findings

On the repository's Python 3.14 test runtime, LangGraph 1.2.9 stalls when a
synchronous router or an async conditional edge targets `END` directly. The
router is therefore pure-and-async, and normal early exits pass through a
write-free `graph_end` compatibility node. LangGraph also wraps a
node-originated `asyncio.CancelledError` in `NodeCancelledError`; the invoker
restores the original cancellation so the worker's release contract holds.

## Verification

- Governed agent surface: 105 passed.
- Full offline suite: 700 passed, 2 live tests deselected.
- `ruff check .`: passed.
- `ruff format --check .`: passed.
- `git diff --check`: passed.
