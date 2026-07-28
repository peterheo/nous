-- Bounded read-only action batches.
--
-- A task still exposes one pending_action_id for compatibility; for a batch it
-- points at sequence zero. All members are inserted and all receipts are
-- finalized atomically by harness/store/tasks.py.

ALTER TABLE actions ADD COLUMN batch_id TEXT;
ALTER TABLE actions ADD COLUMN batch_seq INTEGER;

CREATE UNIQUE INDEX idx_actions_batch_sequence
  ON actions(batch_id, batch_seq)
  WHERE batch_id IS NOT NULL;

CREATE INDEX idx_actions_batch
  ON actions(batch_id)
  WHERE batch_id IS NOT NULL;
