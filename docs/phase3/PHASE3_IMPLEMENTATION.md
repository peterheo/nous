# Phase 3 Implementation — Bounded Agent Loop

Phase 3 adds explicit durable tasks without changing assistant-mode `/chat`. A task plans through a
strict JSON schema, executes one decision per P1 job, persists every action before execution, and
stops at deterministic budget, cancellation, confirmation, or deadline boundaries.

The implementation is divided along the specification's boundaries:

- `harness/store/tasks.py` exclusively owns task/plan/step/action/checkpoint SQL and the atomic
  transition, plan-commit, dispatch, completion, and confirmation contracts.
- `harness/agent/schema.py`, `plan.py`, `validators.py`, and `loop.py` own structured model output,
  verifiability rules, durable validators, and one bounded iteration.
- `harness/agent/recover.py` reconciles pending reads and writes, expires deadlines, and resumes safe
  states at worker startup.
- `harness/tools/write.py` is the only new tool: a five-second, byte-capped, workspace-local,
  reversible UTF-8 write. Existing files require exact-action confirmation.
- `harness/jobs/worker.py` claims agent work at P1 whenever no chat is active; P2 enrichment keeps
  its prior idle gate.
- `harness/api/app.py` and `harness/cli/task.py` expose create, inspect, list, confirm, reply, and
  cancel operations.

Agent mode ships disabled. No external effects, egress, deletion/move, fire-and-forget tools,
sub-agents, or other Phase 4 surface was added.
