-- Phase 12 reflective governance: watched thresholds and inert drafts (§5).
--
-- `governance_watches` is a transcription table. Every row restates a threshold
-- already recorded in ratified text — a Phase 4 §7 ledger trigger, a `RISKS.md`
-- review cadence, a posture cadence — so `reference` names the source line and
-- `threshold` holds the human's own definition. Machinery evaluates and stamps;
-- it never edits either column. `crossed_at` is written once and never cleared
-- by machinery, because detection is not activation: a crossing is a fact
-- awaiting a human, and `acked_at` records that the human saw it.
--
-- `governance_drafts` tracks status, never content. The draft itself is a plain
-- workspace file under `governance_drafts/` carrying the mandatory
-- `STATUS: MODEL DRAFT — NO AUTHORITY` header; this table stores its relative
-- path so the operator inventory can list drafts without reading them, and so a
-- rejected composition leaves a durable record with no file behind it.
-- `withdrawn` is the operator retiring a composed draft; nothing here promotes
-- one, by any path.

CREATE TABLE governance_watches (
  watch_id          TEXT PRIMARY KEY,
  kind              TEXT NOT NULL CHECK (kind IN ('ledger_trigger','risk_review','posture')),
  reference         TEXT NOT NULL,
  threshold         TEXT NOT NULL,
  last_evaluated_at TEXT,
  crossed_at        TEXT,
  acked_at          TEXT
);

CREATE TABLE governance_drafts (
  draft_id       TEXT PRIMARY KEY,
  kind           TEXT NOT NULL CHECK (kind IN ('evidence_memo','risk_note')),
  watch_id       TEXT REFERENCES governance_watches(watch_id),
  workspace_path TEXT NOT NULL,
  status         TEXT NOT NULL CHECK (status IN ('composed','rejected','withdrawn')),
  created_at     TEXT NOT NULL
);

CREATE INDEX idx_governance_watches_crossed
  ON governance_watches(crossed_at) WHERE crossed_at IS NOT NULL AND acked_at IS NULL;
CREATE INDEX idx_governance_drafts_open
  ON governance_drafts(created_at DESC) WHERE status = 'composed';
