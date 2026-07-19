# M27 Verification

Date: 2026-07-19

## Acceptance coverage

Seven tests in `tests/m27/test_ingest_sources.py` prove:

- disabled defaults and zero shipped rows;
- source-mutation/audit atomicity under an injected crash;
- per-source content-hash deduplication;
- rejection of missing, unknown, cross-class, or overconfident provenance;
- external content cannot supersede a current human fact;
- API/CLI transport binding permits attached MCP and exact allowlisted HTTPS
  targets while rejecting unknown servers and hosts;
- the disabled master switch and internal tool-execution header cannot mutate
  the source registry.

The pre-existing migration-version assertion was advanced from 5 to 6.

## Results

Verification ran in the project Python 3.12 container:

- `pytest -q`: 377 passed, 2 live tests deselected.
- `ruff check .`: all checks passed.
- `ruff format --check .`: 131 files already formatted.

The host Python 3.14.4 executor-shutdown issue recorded at M26 remains an
environment-only limitation; the deployed/runtime Python version is 3.12.
