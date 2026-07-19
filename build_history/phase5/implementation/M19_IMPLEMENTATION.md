# M19 Implementation: MCP Persistence and Operator Management Surface

*Backfilled 2026-07-18 from commit `9624943`, `PROGRESS.md`, and
`tests/m19/`, per the build_history workflow rule added after Phase 5
completed.*

## Purpose

M19 makes servers durable and puts their entire lifecycle behind the
authenticated operator surface, so that attaching a server is a recorded
ratification act and nothing about the store is reachable from model or tool
context.

## Implementation

- Migration `0004_mcp.sql`: `mcp_servers`, per-tool policy rows, and tool
  snapshots; the shipped database contains zero server rows.
- `harness/store/mcp.py` (396 lines) is the exclusive persistence boundary
  for server, policy, and snapshot state — no raw SQL elsewhere. Server
  mutations commit with their audit events in one transaction; removal also
  fails any pending actions for that server and routes affected tasks to
  explicit user resolution in the same transaction.
- `harness/api/app.py` gains the operator routes; `python -m harness.cli.mcp`
  wraps them: add/remove/enable/disable/list/policy/ack/test.
- Routes reject internal tool-execution context, secret-bearing inputs,
  forbidden financial purposes, invalid HTTPS/stdio configurations, and all
  access while `[mcp].enabled=false` (409).
- Enabled sessions start and stop with application lifecycle.

## Safety Boundaries

The operator surface is the only writer of the server store. Context-sourced
mutation is structurally impossible (execution-context rejection tested), no
credential value is accepted by any route, and the master switch gates every
route before any persistence occurs.

## Definition of Done

Six M19 tests: zero-server migration, mutation+event single-transaction
atomicity, atomic removal with in-flight action failure and task routing,
CRUD/policy/ack/removal through CLI and API, secrets- and
execution-context-rejection without persistence, and the disabled master
switch connecting nothing. Complete 314-test offline suite green at the
milestone; Ruff lint and format clean.
