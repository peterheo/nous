-- Stage D: admit verified answer claims as a second artifact type.
--
-- SQLite cannot alter a CHECK constraint, so memory_artifacts is rebuilt the
-- way 0006 rebuilt memories. The widening is backward compatible: every
-- existing row stays valid and every existing query keeps working.

ALTER TABLE memory_artifacts RENAME TO memory_artifacts_pre_answers;

CREATE TABLE memory_artifacts (
  memory_id TEXT PRIMARY KEY REFERENCES memories(memory_id),
  artifact_key TEXT NOT NULL UNIQUE,
  artifact_type TEXT NOT NULL CHECK (artifact_type IN ('calendar_event','answer_claim')),
  tool_id TEXT NOT NULL,
  metadata TEXT NOT NULL,
  distiller_version INTEGER NOT NULL,
  observed_at TEXT NOT NULL,
  disabled_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT INTO memory_artifacts (
  memory_id, artifact_key, artifact_type, tool_id, metadata,
  distiller_version, observed_at, disabled_at, created_at, updated_at
)
SELECT
  memory_id, artifact_key, artifact_type, tool_id, metadata,
  distiller_version, observed_at, disabled_at, created_at, updated_at
FROM memory_artifacts_pre_answers;

DROP TABLE memory_artifacts_pre_answers;

CREATE INDEX idx_memory_artifacts_type ON memory_artifacts(artifact_type, updated_at);
CREATE INDEX idx_memory_artifacts_tool ON memory_artifacts(tool_id, updated_at);
