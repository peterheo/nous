# M19 Verification — MCP Persistence and Management Surface

- **Verified:** 2026-07-18 (backfilled re-run; original run at the M19
  commit, re-executed for this record)
- **Milestone cases:** `pytest -q tests/m19` → 6 passed
- **Verdict:** complete

## Acceptance Evidence

| Criterion (BUILD_SPEC_PHASE5 §8 M19) | Evidence |
|---|---|
| CRUD round-trips CLI→API→store | `test_cli_api_store_crud_policy_ack_and_removal` |
| Mutation's audit event commits in the mutation's transaction (crash seam) | `test_server_mutation_and_event_are_one_transaction` |
| Credential-bearing management request rejected; value in no sink | `test_management_rejects_secrets_and_tool_execution_context_without_persistence` (also proves tool-execution-context rejection) |
| Removal marks in-flight actions failed atomically and routes tasks | `test_removal_atomically_fails_inflight_action_and_routes_task` |
| `enabled = false` → routes 409, manager connects nothing | `test_disabled_master_switch_returns_409_and_connects_nothing` |
| Shipped database contains zero server rows | `test_migration_ships_with_zero_servers` |
