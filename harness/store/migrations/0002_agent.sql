CREATE TABLE tasks (
  task_id TEXT PRIMARY KEY,
  goal TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('queued','planning','running','waiting_for_tool','waiting_for_user',
     'waiting_for_external_condition','paused','completed','failed',
     'cancelled','expired')),
  session_id TEXT REFERENCES sessions(session_id),
  plan_id TEXT,
  pending_action_id TEXT,
  checkpoint_id TEXT,
  budgets TEXT NOT NULL,
  spent TEXT NOT NULL DEFAULT '{}',
  result TEXT,
  deadline_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE plans (
  plan_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id),
  version INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (task_id, version)
);

CREATE TABLE plan_steps (
  step_id TEXT PRIMARY KEY,
  plan_id TEXT NOT NULL REFERENCES plans(plan_id),
  seq INTEGER NOT NULL,
  description TEXT NOT NULL,
  tools TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','active','completed','skipped')),
  completion_criteria TEXT NOT NULL,
  UNIQUE (plan_id, seq)
);

CREATE TABLE actions (
  action_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id),
  step_id TEXT NOT NULL REFERENCES plan_steps(step_id),
  tool_id TEXT NOT NULL,
  arguments TEXT NOT NULL,
  arguments_hash TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  intent_hash TEXT,
  prior_state TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','completed','failed','denied','cancelled')),
  receipt TEXT,
  requires_confirmation INTEGER NOT NULL DEFAULT 0,
  confirmed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE checkpoints (
  checkpoint_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id),
  plan_id TEXT,
  step_id TEXT,
  reason TEXT NOT NULL CHECK (reason IN
    ('plan_committed','plan_revised','side_effect','step_completed',
     'waiting_for_user','read_interval')),
  state TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_tasks_status ON tasks(status, created_at);
CREATE INDEX idx_actions_task ON actions(task_id, created_at);
CREATE INDEX idx_checkpoints_task ON checkpoints(task_id, created_at);
