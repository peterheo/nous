# Repairs: Three Management-Surface Defects Surfaced by the First Attach

*Written 2026-07-19 alongside the live attach. Commits `7f2946a`,
`1e5f7e3`, `b465ddd`; live evidence in
`../verification/LIVE_FIRST_SERVER_ATTACH.md`.*

All three defects shipped green through M18–M21 because the offline suite
drove fakes or single-task lifecycles; each became visible only when a real
server met real request-task boundaries. Each fix landed with a regression
test that fails on the old code.

## 1. Operator surfaces scanned compact JSON, not values

`reject_mcp_secret`/`reject_schedule_secret` ran the entropy detector over
`model_dump_json()`. Compact JSON has no whitespace, so a multi-arg body is
a single token whose aggregate entropy clears the 4.5-bit threshold —
`high_entropy` rejection with no secret anywhere. Both rejecters now walk
the model dump and scan every string leaf individually; a credential value
in any single field still rejects. Regressions: the exact nous-status
payload shape on the MCP surface, a long clean `goal_template` on the
schedules surface, each paired with a still-rejected secret-bearing twin.

## 2. Nobody created the stdio state_dir

`_mcp_server_config` derives `state_dir = workspace.root/.mcp/<name>` as
the spawn cwd, but no code created it, so every fresh stdio server's first
enable failed `FileNotFoundError` — evented and fail-closed (correct
behavior, wrong outcome). The client now creates the harness-owned
directory immediately before spawn. The M18 real-spawn test starts from a
nested nonexistent `state_dir` to pin it.

## 3. SDK sessions torn down from the wrong task

The SDK's transport contexts hold anyio cancel scopes that must be entered
and exited by the same asyncio task. Harness lifecycle operations arrive on
different HTTP request tasks — enable connects, then test/policy/disable/
removal tears down — so the first cross-request teardown raised "Attempted
to exit a cancel scope that isn't the current tasks's current cancel
scope". Sessions now run inside a dedicated owner task holding the
`AsyncExitStack`; `disconnect` signals it and awaits in-place unwinding.
Session method calls (initialize, list_tools, call_tool) remain direct —
memory-stream sends are task-safe; only context enter/exit is not.
Regression: real spawn with connect, reconnect, and disconnect issued from
three different tasks.
