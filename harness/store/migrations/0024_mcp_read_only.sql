-- An operator may declare an MCP tool a read: it performs no external
-- mutation, so plan validation's gate-placement rule has nothing to gate.
-- Defaults to 0, which is the pre-amendment behaviour, so an existing policy
-- row keeps being treated as mutating until an operator says otherwise.
-- Never set from the server's own `readOnlyHint`; see BUILD_SPEC_PHASE4 §0.2.
ALTER TABLE mcp_tool_policies ADD COLUMN external_read_only INTEGER NOT NULL DEFAULT 0;
