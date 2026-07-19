CREATE TABLE ingest_sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    transport TEXT NOT NULL CHECK (transport IN ('mcp','web_fetch')),
    transport_ref TEXT NOT NULL,
    purpose TEXT NOT NULL,
    schedule_id TEXT REFERENCES schedules(schedule_id),
    sensitivity_default TEXT NOT NULL
        CHECK (sensitivity_default IN ('public','personal','sensitive')),
    created_at TEXT NOT NULL,
    disabled_at TEXT,
    UNIQUE(transport, transport_ref)
);

CREATE INDEX idx_ingest_sources_schedule ON ingest_sources(schedule_id)
    WHERE schedule_id IS NOT NULL;

CREATE TABLE ingest_items (
    item_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES ingest_sources(source_id),
    content_hash TEXT NOT NULL,
    external_ref TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    extracted_at TEXT,
    tombstoned_at TEXT,
    UNIQUE(source_id, content_hash)
);

CREATE INDEX idx_ingest_items_source_seen ON ingest_items(source_id, seen_at);

DROP TRIGGER memories_ai;
DROP TRIGGER memories_ad;
DROP TRIGGER memories_au;
DROP TABLE memories_fts;
DROP INDEX idx_memories_subject;
ALTER TABLE memories RENAME TO memories_pre_ingest;

CREATE TABLE memories (
  memory_id TEXT PRIMARY KEY,
  type TEXT NOT NULL CHECK (type IN ('semantic','episodic','procedure')),
  subject_key TEXT NOT NULL,
  value TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK (source_type IN
    ('user_statement','tool_observation','system_inference','assistant_claim',
     'external_document','external_feed','external_calendar')),
  source_event_id TEXT,
  source_span TEXT,
  ingest_item_id TEXT REFERENCES ingest_items(item_id),
  injection_allowed INTEGER NOT NULL DEFAULT 1 CHECK (injection_allowed IN (0,1)),
  confidence TEXT NOT NULL CHECK (confidence IN ('explicit','confirmed','inferred')),
  valid_from TEXT NOT NULL,
  valid_until TEXT,
  supersedes TEXT REFERENCES memories(memory_id),
  pinned_by_user INTEGER NOT NULL DEFAULT 0,
  sensitivity TEXT NOT NULL DEFAULT 'personal',
  retention_policy TEXT NOT NULL DEFAULT 'default',
  tombstoned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  CHECK (
    (source_type IN ('external_document','external_feed','external_calendar')
      AND ingest_item_id IS NOT NULL AND confidence = 'inferred')
    OR
    (source_type NOT IN ('external_document','external_feed','external_calendar')
      AND ingest_item_id IS NULL AND injection_allowed = 1)
  )
);

INSERT INTO memories (
  rowid, memory_id, type, subject_key, value, source_type, source_event_id,
  source_span, ingest_item_id, injection_allowed, confidence, valid_from, valid_until, supersedes,
  pinned_by_user, sensitivity, retention_policy, tombstoned, created_at
)
SELECT
  rowid, memory_id, type, subject_key, value, source_type, source_event_id,
  source_span, NULL, 1, confidence, valid_from, valid_until, supersedes,
  pinned_by_user, sensitivity, retention_policy, tombstoned, created_at
FROM memories_pre_ingest;

DROP TABLE memories_pre_ingest;

CREATE INDEX idx_memories_subject ON memories(subject_key)
  WHERE valid_until IS NULL AND tombstoned = 0;

CREATE INDEX idx_memories_ingest_item ON memories(ingest_item_id)
  WHERE ingest_item_id IS NOT NULL;

CREATE VIRTUAL TABLE memories_fts USING fts5(
  value, subject_key, content='memories', content_rowid='rowid'
);

INSERT INTO memories_fts(rowid, value, subject_key)
SELECT rowid, value, subject_key FROM memories;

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

CREATE TABLE memory_review (
    review_id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(memory_id),
    reason TEXT NOT NULL
        CHECK (reason IN ('contradiction','core_promotion','sensitivity')),
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolution TEXT
        CHECK (resolution IS NULL OR resolution IN
            ('promoted','superseded','tombstoned','dismissed'))
);

CREATE INDEX idx_memory_review_open ON memory_review(created_at, review_id)
    WHERE resolved_at IS NULL;
