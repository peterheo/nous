# M20 Verification — Dynamic Registry and Gateway Execution

- **Verified:** 2026-07-18 (backfilled re-run; original run at the M20
  commit, re-executed for this record)
- **Milestone cases:** `pytest -q tests/m20` → 6 passed
- **Verdict:** complete

## Acceptance Evidence

| Criterion (BUILD_SPEC_PHASE5 §8 M20) | Evidence |
|---|---|
| Discovered tool executes end-to-end through `gateway.execute` with confirmation binding, disclosure, secrets scan, caps | `test_gateway_executes_confirmed_call_and_maps_tool_error` |
| Reserved `mcp.` namespace; a colliding server cannot shadow a builtin | `test_discovery_registers_sanitized_deny_biased_namespaced_tools` |
| Removal mid-flight fails closed | `test_removal_between_dispatch_and_execute_fails_closed` |
| `verifiable` override reconciles by idempotency key before any retry | `test_verifiable_policy_builds_same_server_idempotency_lookup` |
| Interrupted `transactional` MCP action routes to the user, never auto-retries | `test_transactional_pending_action_routes_to_user_on_recovery` |
| Hostile descriptions/schemas arrive sanitized, capped, provenance-prefixed | `test_hostile_description_and_schema_are_capped_and_provenance_marked` |
