-- Two indexes the chat-turn hot path was missing.
--
-- `tasks.session_id` is a foreign key with no index, so the three lookups in
-- `store/tasks.py` that filter on it scanned every task row — including the
-- origination cap, which runs on the turn that decides to start a task.
--
-- The second covers the current-memory predicate on its own. `idx_memories_subject`
-- already carries the same WHERE clause, but only queries that also name
-- `subject_key` can use it; the ten that do not fell back to a table scan over
-- every superseded and tombstoned row. The indexed columns are not the predicate
-- columns: under this WHERE clause every row's (valid_until, tombstoned) pair is
-- the same (NULL, 0) by construction, so indexing them would yield nothing but a
-- rowid list. `created_at` leads instead because those queries ORDER BY it, which
-- the index can then satisfy without a sort, and `memory_id` follows because most
-- of them break ties on it.

CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id);

CREATE INDEX IF NOT EXISTS idx_memories_current ON memories(created_at, memory_id)
  WHERE valid_until IS NULL AND tombstoned = 0;
