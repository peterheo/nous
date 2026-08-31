-- Working memory: task-scoped intermediate findings and tool results.
-- This table holds working knowledge, NOT durable facts. Nothing in it
-- may ever be written into the memories table. See memory/answers.py.
-- Must not contain PRAGMA statements.

CREATE TABLE working_memory (
  entry_id       TEXT PRIMARY KEY,
  task_id        TEXT NOT NULL REFERENCES tasks(task_id),
  session_id     TEXT REFERENCES sessions(session_id),
  scope          TEXT NOT NULL CHECK (scope IN ('task','session')),
  entry_type     TEXT NOT NULL CHECK (entry_type IN ('tool_result','agent_note')),
  step_id        TEXT,
  action_id      TEXT REFERENCES actions(action_id),
  tool_id        TEXT,
  content        TEXT NOT NULL,
  metadata       TEXT NOT NULL DEFAULT '{}',
  token_estimate INTEGER NOT NULL,
  created_at     TEXT NOT NULL,
  CHECK (scope = 'task' OR session_id IS NOT NULL)
);

CREATE INDEX ix_wm_task_time ON working_memory(task_id, created_at DESC);
CREATE INDEX ix_wm_session_time ON working_memory(session_id, created_at DESC)
  WHERE scope = 'session';
CREATE INDEX ix_wm_age ON working_memory(created_at);

CREATE VIRTUAL TABLE working_memory_fts USING fts5(
  content,
  tool_id,
  content='working_memory',
  content_rowid='rowid'
);

CREATE TRIGGER working_memory_ai AFTER INSERT ON working_memory BEGIN
  INSERT INTO working_memory_fts(rowid, content, tool_id)
    VALUES (new.rowid, new.content, new.tool_id);
END;

CREATE TRIGGER working_memory_ad AFTER DELETE ON working_memory BEGIN
  INSERT INTO working_memory_fts(working_memory_fts, rowid, content, tool_id)
    VALUES ('delete', old.rowid, old.content, old.tool_id);
END;

CREATE TRIGGER working_memory_au AFTER UPDATE ON working_memory BEGIN
  INSERT INTO working_memory_fts(working_memory_fts, rowid, content, tool_id)
    VALUES ('delete', old.rowid, old.content, old.tool_id);
  INSERT INTO working_memory_fts(rowid, content, tool_id)
    VALUES (new.rowid, new.content, new.tool_id);
END;
