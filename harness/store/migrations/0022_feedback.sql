-- Operator feedback: the durable fix list (DECISIONS.md 2026-08-16).
--
-- Deliberately not the Phase 9 `corrections` table. That one is FK-locked to
-- `actions`, so a bad chat turn has no handle; it carries no note, so it records
-- that something was wrong and never what to fix; and the ledger computes its
-- counts from it at read time, so a dev note filed here would subtract trust
-- from a tool that behaved correctly. `correction_id` links the two when the
-- operator deliberately escalates one into the other.
--
-- The target is polymorphic because the four referents live in different table
-- families, so the FK is traded for store-side validation — the same trade
-- `record_correction` already makes by SELECTing its parent row rather than
-- trusting the constraint. `session_id` and `task_id` are denormalized and FK'd
-- so the CLI can group without a polymorphic join.
--
-- No content snapshot: turns and actions are durable, so the reference is the
-- record. The note is the human's own words and is the only free text here.

CREATE TABLE feedback (
  feedback_id   TEXT PRIMARY KEY,
  target_kind   TEXT NOT NULL CHECK (target_kind IN ('turn','action','task','session')),
  target_id     TEXT NOT NULL,
  session_id    TEXT REFERENCES sessions(session_id),
  task_id       TEXT REFERENCES tasks(task_id),
  category      TEXT NOT NULL CHECK (category IN
                  ('wrong_answer','wrong_tool','bad_wording','missed_context','crash','other')),
  note          TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'open'
                  CHECK (status IN ('open','triaged','fixed','wontfix')),
  source        TEXT NOT NULL CHECK (source IN ('chat','mobile','cli','api')),
  correction_id TEXT REFERENCES corrections(correction_id),
  trace_id      TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  resolved_at   TEXT,
  resolution    TEXT
);

CREATE INDEX idx_feedback_open ON feedback(created_at DESC) WHERE status = 'open';
CREATE INDEX idx_feedback_target ON feedback(target_kind, target_id);
