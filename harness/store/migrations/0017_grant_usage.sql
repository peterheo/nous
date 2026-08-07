-- Phase 9 M36 (BUILD_SPEC_PHASE9 §6.4): the standing path's budget ledger.
--
-- One row per action that executed under a grant. The daily budget is COUNTed
-- from these rows rather than decremented in a stored counter, so "exactly
-- once" is a property of the schema: the usage row is written inside the same
-- transaction as the action it belongs to, and the action_id primary key makes
-- a second row for the same dispatch impossible. A crash before COMMIT leaves
-- neither, which is why a rolled-back dispatch consumes no budget.
--
-- This table is also the audit link from an action back to the authority that
-- let it run unattended, and the gateway's proof that a non-confirmed external
-- action was in fact grant-backed.

CREATE TABLE grant_usage (
  action_id TEXT PRIMARY KEY REFERENCES actions(action_id),
  grant_id TEXT NOT NULL REFERENCES standing_grants(grant_id),
  day TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_grant_usage_grant_day ON grant_usage(grant_id, day);
CREATE INDEX idx_grant_usage_day ON grant_usage(day);
