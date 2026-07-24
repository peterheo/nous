-- Phase 8 (BUILD_SPEC_PHASE8 §5): memory lifecycle columns and contradiction
-- tables. Names finalized against the real schema: `valid_until` already
-- carries the supersession contract's closure timestamp and `expires_at`
-- carries retention expiry, so the lifecycle horizon gets its own column,
-- `lifecycle_valid_until`. Everything lands at dormant defaults.

ALTER TABLE memories ADD COLUMN validity_class TEXT NOT NULL DEFAULT 'durable'
  CHECK (validity_class IN ('durable','seasonal','volatile'));

ALTER TABLE memories ADD COLUMN lifecycle_valid_until TEXT;

ALTER TABLE memories ADD COLUMN lifecycle_status TEXT NOT NULL DEFAULT 'active'
  CHECK (lifecycle_status IN ('active','stale','archived'));

ALTER TABLE memories ADD COLUMN partition TEXT NOT NULL DEFAULT 'personal'
  CHECK (partition IN ('personal','work'));

CREATE INDEX idx_memories_lifecycle_due ON memories(lifecycle_valid_until)
  WHERE lifecycle_status = 'active' AND lifecycle_valid_until IS NOT NULL
  AND tombstoned = 0;

CREATE TABLE contradiction_digests (
  digest_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open','reviewed')),
  reviewed_at TEXT
);

CREATE TABLE contradiction_items (
  digest_id TEXT NOT NULL REFERENCES contradiction_digests(digest_id),
  memory_id_a TEXT NOT NULL,
  memory_id_b TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  resolution TEXT CHECK (resolution IS NULL
    OR resolution IN ('superseded_a', 'superseded_b', 'kept_both')),
  PRIMARY KEY (digest_id, memory_id_a, memory_id_b)
);
