-- Phase 13: operator-registered project roots, and the task branch snapshot.
--
-- Registration is the ratification act (§6.1): a row here is what authorizes
-- mutation inside a directory, and it lands disabled. `protected_globs` is a
-- JSON array and is never empty -- the store refuses that, because an empty
-- set is how confinement gets turned off by accident.
CREATE TABLE code_projects (
  project_id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  root_path TEXT NOT NULL UNIQUE,
  purpose TEXT NOT NULL,
  protected_globs TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
  created_at TEXT NOT NULL,
  disabled_at TEXT
);

-- One row per task that mutates a project (§5.1 contract 1): the branch and
-- base commit exist before the first edit, so partial work is always
-- inspectable and always revertible. Never auto-reverted (§6.5).
CREATE TABLE code_task_snapshots (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id),
  project_id TEXT NOT NULL REFERENCES code_projects(project_id),
  base_commit TEXT NOT NULL,
  branch TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_code_task_snapshots_project
  ON code_task_snapshots(project_id, created_at);

-- Durable, operator-set, and never written by the model: this is what selects
-- the root a task's file tools resolve against (§6.2). NULL means the task
-- resolves against [workspace].root, which is every task that exists today.
ALTER TABLE tasks
  ADD COLUMN project_id TEXT REFERENCES code_projects(project_id);
