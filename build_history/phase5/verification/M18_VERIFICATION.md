# M18 Verification — MCP Client and Lifecycle Manager

- **Verified:** 2026-07-18 (backfilled re-run; original run at the M18/M21
  commits, re-executed for this record)
- **Milestone cases:** `pytest -q tests/m18` → 9 passed
- **Verdict:** complete

## Acceptance Evidence

| Criterion (BUILD_SPEC_PHASE5 §8 M18) | Evidence |
|---|---|
| Handshake, discovery, `tools/call` plain and structured | `test_handshake_discovery_plain_and_structured_results` |
| Plain-JSON and SSE-framed responses through the real SDK | `test_official_sdk_parses_plain_json_and_sse_streamable_http` (parametrized over both framings) |
| `isError`, `tools/list_changed`, reconnect | `test_error_result_change_notification_and_reconnect` |
| Protocol-version mismatch failure; refusal of server-initiated requests | `test_protocol_mismatch_and_server_requests_are_refused` |
| Stdio spawn/kill: absolute path, no shell, clean environment, capped stderr | `test_stdio_configuration_is_absolute_no_shell_clean_env_and_capped_stderr`; real spawn/shutdown in `test_official_sdk_spawns_clean_stdio_and_waits_for_shutdown` |
| Manager lifecycle (connect, change, reconnect, shutdown) | `test_manager_connect_change_reconnect_and_shutdown` |
| Dormant default; `mcp` imported only under `harness/mcp/` | `test_mcp_defaults_ship_disabled_and_sdk_import_boundary` (import scan) |
| No network in the default suite; only the test's own fake/fixture spawned | All fakes in-process; the stdio target is `tests/fixtures/fake_mcp_stdio.py` |

The real-SDK transport cases were added post-M21 by commit `22bf7f2`
(see `SDK_TRANSPORT_VERIFICATION.md`); before that, M18 verification relied
on injected fakes only.
