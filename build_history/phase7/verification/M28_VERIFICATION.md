# M28 Verification

Date: 2026-07-19

## Acceptance coverage

Eleven tests in `tests/m28/test_ingest_pipeline.py` prove:

- rollback after item insertion, memory insertion, and event append, followed
  by a clean whole-item retry;
- human contradiction preservation, non-injection, and review parking;
- core-candidate review plus complete exclusion from consolidation input;
- hostile server/schedule instruction strings remain inert source facts and
  mutate no MCP, template, or schedule row;
- secret item rejection calls no model, stores no value, and emits only the
  detector pattern;
- deletion reaches the item layer and blocks resurrection before extraction;
- item and memory caps bound each run;
- unmatched/non-source actions cannot call the pipeline;
- a real allowlisted `web_fetch` action through the agent loop automatically
  invokes the matching pipeline and writes one externally provenanced memory.

## Results

Verification ran in the project Python 3.12 container:

- `pytest -q`: 388 passed, 2 live tests deselected.
- `ruff check .`: all checks passed.
- `ruff format --check .`: 135 files already formatted.

All M27 acceptance tests remained green. No live source was attached and the
production master switch remains false.
