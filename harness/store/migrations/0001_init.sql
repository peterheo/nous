PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);

CREATE TABLE sessions (
  session_id TEXT PRIMARY KEY,
  active_goal TEXT,
  turn_count INTEGER NOT NULL DEFAULT 0,
  latest_committed_turn_id TEXT,
  summary_version INTEGER NOT NULL DEFAULT 0,
  core_memory_version INTEGER NOT NULL DEFAULT 0,
  open_questions TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  last_active_at TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE turns (
  turn_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(session_id),
  seq INTEGER NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('user','assistant')),
  content TEXT NOT NULL,
  token_estimate INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (session_id, seq)
);

CREATE TABLE events (
  event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  trace_id TEXT NOT NULL,
  session_id TEXT,
  task_id TEXT,
  type TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE memories (
  memory_id TEXT PRIMARY KEY,
  type TEXT NOT NULL CHECK (type IN ('semantic','episodic','procedure')),
  subject_key TEXT NOT NULL,
  value TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK (source_type IN
    ('user_statement','tool_observation','system_inference','assistant_claim')),
  source_event_id TEXT,
  source_span TEXT,
  confidence TEXT NOT NULL CHECK (confidence IN ('explicit','confirmed','inferred')),
  valid_from TEXT NOT NULL,
  valid_until TEXT,
  supersedes TEXT REFERENCES memories(memory_id),
  pinned_by_user INTEGER NOT NULL DEFAULT 0,
  sensitivity TEXT NOT NULL DEFAULT 'personal',
  retention_policy TEXT NOT NULL DEFAULT 'default',
  tombstoned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_memories_subject ON memories(subject_key)
  WHERE valid_until IS NULL AND tombstoned = 0;

CREATE VIRTUAL TABLE memories_fts USING fts5(
  value, subject_key, content='memories', content_rowid='rowid'
);

CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
  INSERT INTO memories_fts(rowid, value, subject_key)
  VALUES (new.rowid, new.value, new.subject_key);
END;

CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, value, subject_key)
  VALUES ('delete', old.rowid, old.value, old.subject_key);
END;

CREATE TRIGGER memories_au AFTER UPDATE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, value, subject_key)
  VALUES ('delete', old.rowid, old.value, old.subject_key);
  INSERT INTO memories_fts(rowid, value, subject_key)
  VALUES (new.rowid, new.value, new.subject_key);
END;

CREATE TABLE tombstones (
  subject_key TEXT NOT NULL,
  source_span_hash TEXT NOT NULL,
  deleted_at TEXT NOT NULL,
  PRIMARY KEY (subject_key, source_span_hash)
);

CREATE TABLE summaries (
  summary_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(session_id),
  covers_seq_start INTEGER NOT NULL,
  covers_seq_end INTEGER NOT NULL,
  content TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE core_memory (
  version INTEGER PRIMARY KEY,
  content TEXT NOT NULL,
  diff TEXT,
  created_by TEXT NOT NULL CHECK (created_by IN ('consolidation','user')),
  pending_review INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE jobs (
  job_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  priority INTEGER NOT NULL DEFAULT 2,
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','done','failed','dead')),
  attempts INTEGER NOT NULL DEFAULT 0,
  run_after TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
