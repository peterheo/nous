# M17 Governance: General MCP Client Specified, Nothing Built

*Backfilled 2026-07-18 from commit `f503684`, `PROGRESS.md`, and the three
`DECISIONS.md` entries of 2026-07-18, per the build_history workflow rule
added after Phase 5 completed.*

## Purpose

M17 records the deliberate authority decision to adopt a general MCP client —
runtime server management, HTTP and stdio transports, dynamic tool discovery —
before any implementation, so that the stop-line rewrites, dependency
amendment, and accepted risks exist as reviewable records rather than
side effects of code.

## What was recorded

- `BUILD_SPEC_PHASE5.md` (460 lines), the normative spec: §0.2 names the four
  stop-line amendments exhaustively (hot-reload relaxed only for a separate
  operator-mutated MCP host partition; the §6.3 restart requirement relaxed
  for that partition with the context-sourced-authority prohibition retained
  verbatim; arbitrary-code-execution narrowed to operator-configured argv-exec
  stdio spawns; the §6.5 closed set moved from tools to servers), and §9 adds
  Phase 5's own stop lines (no model-initiated management, no annotation-based
  policy relaxation, no fire-and-forget MCP registrations, no server→client
  capabilities).
- Three `DECISIONS.md` entries: the governance rewrite itself (including the
  declined narrower statically-pinned-transport alternative), the first-ever
  dependency allowlist amendment (`mcp` SDK, importable only under
  `harness/mcp/`), and the receipt-class rule (transactional-with-ambiguity-
  routing default, key-verifiable by operator override, ID-based verify
  documented but deferred).
- Four `RISKS.md` rows accepting residuals pre-build: description poisoning,
  behavioral drift behind unchanged schemas, unsandboxed stdio processes, and
  the runtime-mutable host partition.
- `CLAUDE.md`: authority-order slot 4, the M17→M21 workflow, amended hard
  rules.

## Definition of Done

No source file changed. The phase lands dormant by spec (`[mcp].enabled =
false`, zero shipped server rows) and M18 was gated on `PHASE4_GATES.md`
remaining green.
