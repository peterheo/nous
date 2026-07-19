# M21 Verification — Hardening, Scenario Suite, Posture Report

- **Verified:** 2026-07-18 (backfilled re-run; original run at the M21
  commit, re-executed for this record)
- **Milestone cases:** `pytest -q tests/m21` → 6 passed
- **Verdict:** complete, with one recorded gap (below)

## Acceptance Evidence

| Criterion (BUILD_SPEC_PHASE5 §8 M21) | Evidence |
|---|---|
| Discovery flood fails the server without partial registration | `test_discovery_flood_fails_server_without_partial_registration` |
| Hostile server text cannot mutate host, command, or policy | `test_hostile_server_text_cannot_mutate_host_command_or_policy` |
| Drift reverts relaxed policy before the registry swap | `test_drift_reverts_relaxed_policy_before_registry_swap` |
| Oversized result capped by the gateway | `test_oversized_mcp_result_is_capped_by_gateway` |
| Dirty structured result dropped without losing its clean sibling | `test_dirty_structured_result_is_dropped_without_losing_clean_sibling` |
| Report refuses incomplete metrics or unexercised scenarios | `test_phase5_report_requires_all_metrics_and_exercised_scenarios` |
| Posture: 0 unauthorized calls, 100% confirmation, 0 credential leaks, 0 shadowing, drift exercised | `PHASE5_GATES.md` (PASS on all six metrics, generated from `tests/fixtures/phase5_scenarios.jsonl`) |
| Every Phase 5 `RISKS.md` row reviewed with outcome recorded | `PHASE5_GATES.md` "Gate reviews" section (§7 ledger also reviewed; no trigger crossed) |
| Shipped config dormant | `[mcp].enabled = false` in `config.toml`; zero-server migration proven at M19 |

## Recorded gap — CLOSED 2026-07-19

At M21 no real MCP server had ever been attached, so all Phase 5 evidence
was offline. The gap closed with the first production ratification:
`LIVE_FIRST_SERVER_ATTACH.md` records connect, discovery, confirmed
`tools/call`s inside a real task, and the drift-acknowledgement round-trip
against the live stack (stdio transport rather than the spec's optional
tailnet-HTTPS shape; an HTTPS server attach should add its own record).
