# LangGraph migration Phase 4 — parallel context retrieval

Date: 2026-07-26

## Authority and scope

The operator explicitly authorized migration Phases 3 and 4 and the governance
amendment needed for Phase 4. Phase 3 is already implemented by Stage 2's durable
approval interrupts. Phase 4 is narrowed to the existing running-iteration
context inputs:

- semantic memory through `retrieve_for_task`;
- served core memory through `core.served`;
- recent durable observations through `tasks.recent_observations`.

This is orchestration concurrency, not BUILD_SPEC_PHASE4 §7 sophistication.
There are no new sources, packages, retrieval/ranking changes, or concurrent
model calls. The rationale document's illustrative GitHub and Docs branches are
not built.

## Implementation

`retrieve_context_parallel` is an explicit graph node after `load_context`.
Planning iterations preserve their prior semantic-only path. Running iterations
start one semantic-memory coroutine and dispatch the two independent read-only
SQLite calls with `asyncio.to_thread`.

The semantic branch is the only model-bearing branch. Its embed and optional
judge operations remain sequential inside the unchanged `retrieve_for_task`.
All three results settle before routing and are assigned by source, not completion
order. `prepare_decision` consumes the stored core/retrieval/observation values
through the unchanged fixed-order context assembler.

`asyncio.gather(..., return_exceptions=True)` ensures all siblings settle before
the first error in declared order is re-raised through the graph's existing error
edge. Context failures now occur before `select_step`, so they do not spend the
step budget.

The node and its `core_memory`/`recent_context` channels bump
`GRAPH_CHECKPOINT_SCHEMA_VERSION` from 1 to 2. Boundary checkpoints reconstruct
from durable task rows; suspended version-1 approvals fail closed under the Stage
2 compatibility policy.

## Verification

- Phase 4 acceptance: 3 passed.
- Governed agent surface: 114 passed.
- Full offline suite: 709 passed, 2 live tests deselected, with the one existing
  FastAPI TestClient deprecation warning.
- `ruff check .`, `ruff format --check .`, `uv lock --check`,
  `docker compose config --quiet`, `uv pip check`, and `git diff --check`
  passed.
