-- Phase 8 §6.4 (M33): sensitivity partitions reach the two surfaces that
-- carry partition *context* rather than partition *membership* — the session
-- (whose context is operator-set only) and the core-memory block (which is
-- partitioned exactly like the memories it summarizes). Memory rows already
-- carry `partition` from 0009. Everything lands at the dormant default.

ALTER TABLE sessions ADD COLUMN partition TEXT NOT NULL DEFAULT 'personal'
  CHECK (partition IN ('personal','work'));

ALTER TABLE core_memory ADD COLUMN partition TEXT NOT NULL DEFAULT 'personal'
  CHECK (partition IN ('personal','work'));
