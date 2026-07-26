ALTER TABLE jobs RENAME TO jobs_pre_contract_cleanup;

CREATE TABLE jobs (
  job_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  priority INTEGER NOT NULL DEFAULT 2,
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','done','dead')),
  attempts INTEGER NOT NULL DEFAULT 0,
  run_after TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT INTO jobs(
  job_id, kind, payload, priority, status, attempts, run_after, created_at, updated_at
)
SELECT
  job_id,
  kind,
  payload,
  priority,
  CASE WHEN status = 'failed' THEN 'dead' ELSE status END,
  attempts,
  run_after,
  created_at,
  updated_at
FROM jobs_pre_contract_cleanup;

DROP TABLE jobs_pre_contract_cleanup;

CREATE INDEX idx_jobs_queued_claim
  ON jobs(kind, priority, created_at, run_after)
  WHERE status = 'queued';

CREATE INDEX idx_jobs_status_updated
  ON jobs(status, updated_at DESC);

CREATE INDEX idx_jobs_active_kind
  ON jobs(kind, status, updated_at);

CREATE INDEX idx_jobs_queued_agent_task
  ON jobs(json_extract(payload, '$.task_id'))
  WHERE kind = 'agent_step' AND status = 'queued';

CREATE INDEX idx_events_task_type_latest
  ON events(task_id, type, event_seq DESC);

CREATE INDEX idx_events_type_sequence
  ON events(type, event_seq);

CREATE INDEX idx_events_type_created
  ON events(type, created_at);

CREATE INDEX idx_events_schedule_fire
  ON events(
    json_extract(payload, '$.schedule_id'),
    json_extract(payload, '$.scheduled_fire_time')
  )
  WHERE type = 'schedule_fired';
