-- Phase 11: operator-ratified message classes and the durable inbox.
CREATE TABLE message_classes (
  class_id TEXT PRIMARY KEY,
  ratified_at TEXT NOT NULL,
  daily_budget INTEGER NOT NULL CHECK (daily_budget > 0),
  priority TEXT NOT NULL CHECK (priority IN ('digest', 'timely')),
  status TEXT NOT NULL CHECK (status IN ('active', 'muted', 'retired'))
);

CREATE TABLE initiative_state (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  global_muted INTEGER NOT NULL DEFAULT 0 CHECK (global_muted IN (0, 1)),
  updated_at TEXT NOT NULL
);

INSERT INTO initiative_state(singleton, global_muted, updated_at)
VALUES (1, 0, '1970-01-01T00:00:00Z');

CREATE TABLE originated_messages (
  message_id TEXT PRIMARY KEY,
  class_id TEXT NOT NULL REFERENCES message_classes(class_id),
  task_id TEXT NOT NULL REFERENCES tasks(task_id),
  action_id TEXT NOT NULL UNIQUE REFERENCES actions(action_id),
  content TEXT NOT NULL,
  source_refs TEXT NOT NULL,
  composed_at TEXT NOT NULL,
  delivered_at TEXT,
  delivery_day TEXT,
  hold_reason TEXT,
  read_at TEXT
);

CREATE INDEX idx_originated_messages_inbox
  ON originated_messages(delivered_at, read_at, composed_at);
CREATE INDEX idx_originated_messages_budget
  ON originated_messages(class_id, delivery_day, delivered_at);

ALTER TABLE task_templates
  ADD COLUMN message_class_id TEXT REFERENCES message_classes(class_id);

ALTER TABLE actions
  ADD COLUMN originated_message_id TEXT REFERENCES originated_messages(message_id);
