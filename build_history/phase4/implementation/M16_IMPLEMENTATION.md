# M16 Implementation: External Scenarios and Posture Report

## Purpose

M16 turns the Phase 4 safety contracts into an ongoing, reproducible posture record.

## Implementation

- `harness.eval.external_gates` aggregates JSONL scenario measurements for unauthorized calls,
  duplicate sends, confirmation enforcement, disclosure coverage, and credential leaks.
- The report fails on any unauthorized call, duplicate send, missing confirmation, missing
  disclosure, or secret-pattern hit, and requires at least five scenario records.
- `credential_leak_scan` inspects every persisted SQLite text column rather than only memory rows.
- `tests/fixtures/phase4_scenarios.jsonl` is the checked-in offline measurement input.
- `PHASE4_GATES.md` and `data/phase4_external_report.json` are generated from that input.
- README documents the exact-host egress opt-in, restart requirement, Keychain setup, disclosure,
  reconciliation, report command, and excluded production capabilities.

## Sophistication Ledger Review

No Part II trigger fired. Current memory, agent-validity, debugging, latency, and local-runtime
records do not authorize a reranker, semantic reviewer, OpenTelemetry, specialist extraction model,
cache refinement, or cloud/multi-GPU fallback. No Part II machinery was added.
