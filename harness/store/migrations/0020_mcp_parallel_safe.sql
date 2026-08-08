-- Operator-asserted parallel eligibility for one MCP tool (DECISIONS.md
-- 2026-08-08 amendment to BUILD_SPEC_PHASE3 §5.1).
--
-- `manager.py` registers every MCP tool at side_effect_level "external", reads
-- included, so the host has no read/write signal of its own to decide whether
-- concurrent calls are safe. Phase 5 §9 forbids taking that signal from the
-- server: `readOnlyHint` is server-supplied content and never authority. This
-- column is the operator supplying what cannot be derived, per (server, tool).
--
-- It lives on `mcp_tool_policies` rather than in a separate allowlist so drift
-- handling covers it for free: `apply_discovery` reverts the whole policy row
-- and clears `acked_snapshot_sha256` when a tool's schema hash moves, which
-- withdraws concurrency along with every other relaxation granted against the
-- shape the operator actually read. A second table would have been a second
-- place for the ratification to drift out of agreement with the snapshot.
--
-- Default 0: a capability switch defaults to off, and every tool discovered
-- before this migration is unratified.

ALTER TABLE mcp_tool_policies ADD COLUMN parallel_safe INTEGER NOT NULL DEFAULT 0;
