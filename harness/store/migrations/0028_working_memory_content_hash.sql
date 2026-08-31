-- The SHA-256 hex digest of `content`, written by store/working_memory.py:write.
-- Exists so an identical agent note written twice in one step does not
-- consume two max_injected retrieval slots (production task_52ff0500 /
-- step_ec62fb73, 2026-08-31).

ALTER TABLE working_memory ADD COLUMN content_hash TEXT;

CREATE INDEX ix_wm_task_note_hash ON working_memory(task_id, content_hash)
  WHERE entry_type = 'agent_note';
