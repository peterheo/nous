-- LangGraph Stage 2: durable orchestration checkpoints.
--
-- This is deliberately separate from `checkpoints`, which remains the
-- write-only task audit trail consumed by the existing recovery model.

CREATE TABLE graph_checkpoints (
  sequence INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
  checkpoint_ns TEXT NOT NULL DEFAULT '',
  checkpoint_id TEXT NOT NULL,
  parent_checkpoint_id TEXT,
  schema_version INTEGER NOT NULL CHECK (schema_version > 0),
  checkpoint_type TEXT NOT NULL,
  checkpoint BLOB NOT NULL,
  metadata_type TEXT NOT NULL,
  metadata BLOB NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (task_id, checkpoint_ns, checkpoint_id)
);

CREATE INDEX idx_graph_checkpoints_latest
  ON graph_checkpoints(task_id, checkpoint_ns, sequence DESC);

CREATE TABLE graph_checkpoint_writes (
  task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
  checkpoint_ns TEXT NOT NULL DEFAULT '',
  checkpoint_id TEXT NOT NULL,
  write_task_id TEXT NOT NULL,
  task_path TEXT NOT NULL DEFAULT '',
  write_index INTEGER NOT NULL,
  channel TEXT NOT NULL,
  value_type TEXT NOT NULL,
  value BLOB NOT NULL,
  PRIMARY KEY (
    task_id, checkpoint_ns, checkpoint_id, write_task_id, write_index
  ),
  FOREIGN KEY (task_id, checkpoint_ns, checkpoint_id)
    REFERENCES graph_checkpoints(task_id, checkpoint_ns, checkpoint_id)
    ON DELETE CASCADE
);

CREATE INDEX idx_graph_checkpoint_writes_checkpoint
  ON graph_checkpoint_writes(task_id, checkpoint_ns, checkpoint_id);
