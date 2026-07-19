CREATE TABLE task_templates (
    template_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    goal_template TEXT NOT NULL,
    purpose TEXT NOT NULL,
    budget_overrides_json TEXT,
    created_at TEXT NOT NULL,
    disabled_at TEXT
);

CREATE TABLE schedules (
    schedule_id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL REFERENCES task_templates(template_id),
    cron_expr TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    overlap_policy TEXT NOT NULL DEFAULT 'skip' CHECK (overlap_policy IN ('skip')),
    next_fire_at TEXT NOT NULL,
    last_fired_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX idx_schedules_due ON schedules(enabled, next_fire_at);
CREATE INDEX idx_schedules_template ON schedules(template_id);

ALTER TABLE tasks ADD COLUMN origin TEXT NOT NULL DEFAULT 'api'
    CHECK (origin = 'api' OR origin GLOB 'schedule:*');
CREATE INDEX idx_tasks_origin_status ON tasks(origin, status);
