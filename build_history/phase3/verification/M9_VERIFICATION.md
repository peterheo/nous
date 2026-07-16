# M9 Verification — Plans and Read-Only Decision Loop

- **Verified:** 2026-07-13; refreshed after live context/tool amendments
- **Commit verified:** `78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates`
- **Current milestone tests:** `pytest -q tests/m9` → 10 passed
- **Current full suite:** 167 passed, 2 live tests deselected; Ruff lint/format clean
- **Verdict:** complete after two live-driven revisions

## Method

Reviewed `agent/{schema,context,memory,plan,validators,loop}.py`, P1 worker integration, fake-model
queues, `tests/m9/test_agent_loop.py`, the Phase 3 §6.2–§6.4 contracts, and the post-M12 amendments
recorded in `DECISIONS.md`. Re-ran the two formerly failing live tasks after service restart.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| Unverifiable side-effect plan is rejected atomically | `test_unverifiable_side_effect_plan_is_rejected_twice`; no plan rows commit |
| Valid plan commits with checkpoint | `test_read_only_multi_step_sequence_and_contract` asserts plan/action/checkpoint events |
| Every decision branch is implemented | `run_iteration()` has deterministic handlers for call, complete, revise, ask, finish, and fail; M9/M12 scripted sequences exercise them |
| Invalid structured decision repairs once | `test_invalid_decision_repairs_once`; exhausted repair is covered by `test_invalid_decision_after_failed_repair_is_recorded` |
| Premature finish/completion is refused | `test_completed_plan_prompts_finish_and_accepts_message_as_summary` and completion-validator checks in M9/M12 |
| Contract block is byte-exact and first | `test_read_only_multi_step_sequence_and_contract` compares the first system content with `EXECUTION_CONTRACT` |
| P1 work does not wait for P2 idle | `test_p1_worker_runs_without_waiting_for_p2_idle` |
| Task-relevant semantic memory reaches planning and decisions | `test_agent_planning_retrieves_relevant_semantic_memory`; live birthday task completed in 2 decisions, 0 tools |
| Retrieval failure degrades without failing the task | `test_agent_retrieval_failure_degrades_without_failing_task` |
| Unrequested side-effect tool is not offered | `test_advice_goal_does_not_offer_unrequested_write_tool`; live interview task completed in 5 decisions with one read-only call |

## Post-M12 Revisions

1. Added task-goal hybrid retrieval after the live store showed 49 memories but tasks saw only the
   eight-line served core digest.
2. Added goal-scoped dynamic plan schemas after advice tasks repeatedly proposed unsolicited
   `write_file` steps and failed `P3_SIDE_EFFECT_VERIFIABILITY`.

Both changes preserve untrusted envelopes, deterministic authority, and Phase 4 stop lines. They
reset the live Phase 3→4 measurement window because decision quality and latency changed.

## Findings

Task retrieval runs at each durable model boundary rather than being snapshotted. This intentionally
keeps deletion/supersession current but adds embedding/judge latency per decision; the live gate
window must measure that cost.

## Revisions Made During Verification

The two revisions above are implemented, covered, documented, and live-checked.
