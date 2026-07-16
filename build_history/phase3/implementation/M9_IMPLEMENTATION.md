# M9 Implementation: Plans and the Read-Only Decision Loop

## Purpose

Milestone M9 turns durable tasks into bounded execution. It adds strict plan and decision schemas,
deterministic plan validation, completion validators, one-decision-per-job execution, budget and
loop guards, and priority-one scheduling. The initial milestone was read-only; later post-M12
amendments made task memory and tool offering match live product behavior without expanding tool
authority.

## Structured Contracts

`harness/agent/schema.py` stores the execution contract byte-for-byte and defines closed JSON
schemas for plans and decisions. Application validation rejects unknown keys, malformed steps,
unsupported decision kinds, and missing decision-specific fields. Structured failure retries once;
agent mode never falls back to executable prose.

`FakeLLM` supports ordered per-schema response queues. Script exhaustion fails loudly, so tests
detect unexpected extra model iterations.

## Plan Production and Validation

`harness/agent/plan.py` produces versioned plans and validates:

- non-empty step and completion-criterion sets;
- registered and task-authorized tools;
- the three verification classes;
- registered deterministic validators and observational evidence paths;
- verifiable upstream criteria for every side-effecting step; and
- step and plan-token budgets.

Rejected plans emit a rule ID and details, then receive one fresh structured repair. Accepted plans,
steps, first-active-step selection, checkpoint, task transition, and events commit atomically.
Revisions create a new plan version and consume the snapshotted revision budget.

## Decision Loop

`harness/agent/loop.py` executes one bounded iteration:

1. stop at terminal, waiting, deadline, or exhausted-budget boundaries;
2. resume an already-confirmed pending action without allowing argument changes;
3. plan or revise when required;
4. assemble contract, schemas, memory, durable task state, observations, and instruction;
5. request one structured decision with one repair attempt; and
6. deterministically apply `call_tool`, `complete_step`, `revise_plan`, `ask_user`, `finish`, or
   `fail`.

`finish` is refused until all steps are complete. Completion is refused when deterministic or
observational criteria fail. Asserted criteria are marked as claims, not treated as external proof.
Failures increment bounded counters and produce durable events and partial results.

## Validators and Loop Guards

`harness/agent/validators.py` implements `file_exists`, `file_contains`,
`observation_equals`, and `observation_field_true`. Paths reuse workspace containment and validators
read durable state only.

Repeated action fingerprints and three identical durable observations trigger revision or a bounded
failure. Read progress periodically checkpoints according to `checkpoint_every_read_steps`.

## Priority-One Scheduling

`harness/jobs/worker.py` claims `agent_step` work whenever no chat is active, independently of the
P2 idle delay. One iteration runs per job; a successor is enqueued only when the task remains
runnable and has no pending action. The single worker preserves sequential execution.

## Post-M12 Live Revisions

Live use exposed two context/planning gaps:

1. Tasks saw only the served core digest. `harness/agent/memory.py` now runs the existing bounded
   hybrid retrieval pipeline against the immutable goal before planning and every decision. Keyed
   facts enter template-safe user-role untrusted envelopes; retrieval/judge failures degrade without
   failing the task.
2. Advice goals saw `write_file`, causing unsolicited write plans. Plan schemas now dynamically
   enumerate the goal-authorized tools, and commit validation independently enforces the same list.
   `write_file` is offered only for explicit file-mutation intent.

Targeted live checks then recalled the stored birthday and completed the previously failing
interview-preparation request with retrieved career context.

## Acceptance Coverage

`tests/m9/test_agent_loop.py` covers multi-step read-only execution, the byte-verbatim contract,
unverifiable-plan rejection, unknown-tool repair, invalid decision repair/failure, premature-finish
refusal, completed-plan finish prompting, P1 scheduling, semantic-memory injection in planning and
decisions, retrieval degradation, and unrequested side-effect tool suppression.

## Repository Record

M9 shipped with M8–M12 in commit `78a0b6b`; the semantic-memory and goal-scoped-tool amendments are
current working-tree revisions recorded in `BUILD_SPEC_PHASE3.md`, `DECISIONS.md`, and `PROGRESS.md`.
