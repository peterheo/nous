# M29 Verification

Date: 2026-07-19

## Acceptance coverage

Seven M29 tests prove:

- external trust ordering, hard non-injection filtering, source labels, and
  trust/provenance fields in the relevance-judge payload;
- contradiction resolution rollback under an injected crash, followed by an
  atomic human-authored supersession;
- no core write before review and an atomic user-created core version after
  explicit promotion;
- operator API/CLI review resolution and internal tool-context denial;
- source-bound schedule notices expose only an open-review count;
- calendar/feed/document golden probes retrieve with labels while poisoned
  content remains inert;
- Phase 7 store scans are zero and open-review latency is reported.

## Results

Verification ran in the project Python 3.12 container:

- `pytest -q`: 395 passed, 2 live tests deselected.
- `ruff check .`: all checks passed.
- `ruff format --check .`: 137 files already formatted.
- `PHASE7_GATES.md`: PASS — 0 unprovenanced external memories, 0 external
  supersessions of human facts, 0 poisoned-fixture escapes, 1 poisoning
  scenario, review latency reported.

All Phase 7 and prior `RISKS.md` rows were reviewed. The sensitivity-aggregation
prerequisite remains open operationally, so no production source was enabled.
The Phase 4 §7 ledger was reviewed with no trigger crossed.
