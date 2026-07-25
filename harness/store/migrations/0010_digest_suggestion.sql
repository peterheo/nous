-- Phase 8 §6.3: a digest item MAY carry a model-suggested resolution as one
-- of the three enum values. Storage only — no §0.3-enumerated call produces
-- one in v1, nothing reads it but the operator surface, and it triggers
-- nothing.

ALTER TABLE contradiction_items ADD COLUMN suggested_resolution TEXT
  CHECK (suggested_resolution IS NULL
    OR suggested_resolution IN ('superseded_a', 'superseded_b', 'kept_both'));
