-- Phase 9 (BUILD_SPEC_PHASE9 §5): corrections evidence and standing grants.
-- M35 writes `corrections` only. `standing_grants` lands here because §5 is
-- one migration; it ships with zero writers and stays empty until M36, whose
-- entry gate is still closed (DECISIONS.md 2026-07-25).

CREATE TABLE corrections (
  correction_id TEXT PRIMARY KEY,
  action_id TEXT NOT NULL REFERENCES actions(action_id),
  kind TEXT NOT NULL CHECK (kind IN ('undo','edit','flag','revoke_context')),
  created_at TEXT NOT NULL
);

CREATE INDEX idx_corrections_action ON corrections(action_id);

CREATE TABLE standing_grants (
  grant_id TEXT PRIMARY KEY,
  tool_id TEXT NOT NULL,
  shape TEXT NOT NULL,
  shape_sha256 TEXT NOT NULL,
  daily_budget INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','suspended','revoked')),
  evidence_snapshot TEXT NOT NULL,
  granted_at TEXT NOT NULL,
  suspended_reason TEXT
);

CREATE INDEX idx_standing_grants_match ON standing_grants(tool_id, shape_sha256)
  WHERE status = 'active';
