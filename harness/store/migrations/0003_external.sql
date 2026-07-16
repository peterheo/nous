ALTER TABLE actions ADD COLUMN disclosure_hash TEXT;

CREATE TABLE external_calls (
  call_id TEXT PRIMARY KEY,
  action_id TEXT NOT NULL REFERENCES actions(action_id),
  tool_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  host TEXT NOT NULL,
  data_categories TEXT NOT NULL,
  opt_in_source TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_external_calls_action ON external_calls(action_id);

ALTER TABLE checkpoints RENAME TO checkpoints_phase3;

CREATE TABLE checkpoints (
  checkpoint_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id),
  plan_id TEXT,
  step_id TEXT,
  reason TEXT NOT NULL CHECK (reason IN
    ('plan_committed','plan_revised','side_effect','step_completed',
     'waiting_for_user','waiting_for_external_condition','read_interval')),
  state TEXT NOT NULL,
  created_at TEXT NOT NULL
);

INSERT INTO checkpoints(checkpoint_id, task_id, plan_id, step_id, reason, state, created_at)
SELECT checkpoint_id, task_id, plan_id, step_id, reason, state, created_at
FROM checkpoints_phase3;

DROP TABLE checkpoints_phase3;

CREATE INDEX idx_checkpoints_task ON checkpoints(task_id, created_at);
