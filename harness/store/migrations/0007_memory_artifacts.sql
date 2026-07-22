ALTER TABLE memories ADD COLUMN expires_at TEXT;

CREATE INDEX idx_memories_expires_at ON memories(expires_at)
  WHERE expires_at IS NOT NULL AND valid_until IS NULL AND tombstoned = 0;

CREATE TABLE memory_artifacts (
  memory_id TEXT PRIMARY KEY REFERENCES memories(memory_id),
  artifact_key TEXT NOT NULL UNIQUE,
  artifact_type TEXT NOT NULL CHECK (artifact_type IN ('calendar_event')),
  tool_id TEXT NOT NULL,
  metadata TEXT NOT NULL,
  distiller_version INTEGER NOT NULL,
  observed_at TEXT NOT NULL,
  disabled_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX idx_memory_artifacts_type ON memory_artifacts(artifact_type, updated_at);
CREATE INDEX idx_memory_artifacts_tool ON memory_artifacts(tool_id, updated_at);

CREATE TABLE memory_artifact_sources (
  memory_id TEXT NOT NULL REFERENCES memories(memory_id),
  source_kind TEXT NOT NULL CHECK (source_kind IN
    ('action','event','turn','task_result','memory')),
  source_id TEXT NOT NULL,
  support_role TEXT NOT NULL CHECK (support_role IN
    ('primary','supporting','confirmation')),
  created_at TEXT NOT NULL,
  PRIMARY KEY (memory_id, source_kind, source_id, support_role)
);

CREATE INDEX idx_memory_artifact_source
  ON memory_artifact_sources(source_kind, source_id);
