-- Retire the Phase 3 `checkpoints` table (DECISIONS.md 2026-08-07 amendment).
--
-- The table was the pre-LangGraph resumption record. Since migration 0014 the
-- durable orchestration snapshot is `graph_checkpoints`, and `agent/recover.py`
-- reconciles from `tasks.pending_action_id` and the action rows alone. Nothing
-- read a `checkpoints` row: `get_checkpoint` was reachable only from
-- `task_detail`, whose `checkpoint` key no client consumed. On peter-sys the
-- table had grown to 886 rows and 886 `checkpoint_written` events written from
-- inside the §5.1 transaction contracts, all of it write-only.
--
-- The amendment removes the table, the `tasks.checkpoint_id` pointer, the
-- `checkpoint_written` event type, and the `checkpoint_every_read_steps`
-- budget. Historical `checkpoint_written` rows in `events` are left in place:
-- `events` is an append-only audit record and rewriting history to match a
-- schema change would be the larger fault.

DROP INDEX IF EXISTS idx_checkpoints_task;

DROP TABLE checkpoints;

ALTER TABLE tasks DROP COLUMN checkpoint_id;
