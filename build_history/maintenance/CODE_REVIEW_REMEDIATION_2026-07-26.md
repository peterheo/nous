# Code-review remediation — 2026-07-26

Implemented the concrete correctness, bounded-resource, durability, and
low-risk duplication fixes recorded in `docs/project/CODE_REVIEW_2026-07-26.md` and
`docs/project/CODEBASE_REVIEW_2026-07-26.md`.

The repair covers stale chat concurrency and partition versioning; bounded and
cooperatively cancellable local file tools; explicit DST gap/fold behavior;
both retrieval-admission defects; terminal LangGraph checkpoint cleanup;
in-process pending-action recovery and slower external reconciliation;
completed-job retention; measured job/event indexes and SQL-side step
deduplication; one-time WAL initialization; batched provenance reads; the job
status/requeue contract; and shared receipt, strike, ranking, loop-detection,
canonical-JSON, and stdio-MCP implementations.

The large API-router, worker-dispatch, and gateway-component decomposition was
left as a separate architecture-only refactor. Mixing that reshaping into the
correctness repair would widen the regression surface without closing another
behavioral defect.

Verification:

- full offline suite: 717 passed, 2 deselected;
- final storage/migration focus: 22 passed;
- Exa/Firecrawl bridge integration: 13 passed;
- `ruff check .`: clean;
- `ruff format --check .`: clean;
- `git diff --check`: clean.
