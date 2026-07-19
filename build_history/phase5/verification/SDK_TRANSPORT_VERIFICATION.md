# Verification: Real SDK Transports and Bounded Stderr

*Backfilled 2026-07-18 from commit `22bf7f2` and `tests/m18/`, per the
build_history workflow rule added after Phase 5 completed.*

## What was verified and why

The original M18 suite drove `MCPClient` through injected fakes, which proves
the harness's handling but not that the official SDK actually parses our
transports or that a real child process is spawned and torn down as specced.
This follow-up closed that gap and hardened one seam it exposed.

## Changes

- `CappedStderr` in `harness/mcp/client.py` was reworked to enforce its byte
  limit while draining (not only at read time), so a chatty or hostile stdio
  server cannot grow the sink unboundedly between scans.
- `tests/fixtures/fake_mcp_stdio.py`: a minimal real MCP stdio server used as
  a spawn target.

## Evidence

- `test_official_sdk_parses_plain_json_and_sse_streamable_http`,
  parametrized over both Streamable HTTP framings (plain JSON and SSE),
  drives the real SDK against a local endpoint — no fakes in the transport
  path.
- `test_official_sdk_spawns_clean_stdio_and_waits_for_shutdown` performs a
  real clean-environment stdio spawn against the fixture server and observes
  process-tree shutdown.

Offline suite green after the change; results folded into the M21 whole-suite
record (329 tests, Ruff clean).
