# LangGraph as the orchestration runtime for the Nous agent iteration

## Status

Stages 1 and 2 implemented and verified 2026-07-26. Implementation evidence:
`build_history/maintenance/LANGGRAPH_STAGE1_2026-07-26.md` and
`build_history/maintenance/LANGGRAPH_STAGE2_2026-07-26.md`.
Design migration Phase 3 is delivered by Stage 2's interrupts. Migration Phase 4
was separately authorized and implemented 2026-07-26 as bounded parallel context
retrieval; evidence:
`build_history/maintenance/LANGGRAPH_PHASE4_2026-07-26.md`.

## Context

`docs/design/DESIGN_LANGGRAPH_ORCHESTRATION.md` proposes adopting LangGraph as the orchestration runtime
underneath Nous while the platform keeps owning memory, tools, persistence, safety,
receipts, provenance, and APIs. This plan implements that proposal.

The problem it addresses: `harness/agent/loop.py` is 1,143 lines with 14 distinct
execution phases and ~20 early-return exit paths. The control flow is implicit in
the ordering of guards and returns, and the iteration's `task` snapshot goes stale
mid-flight — it is bound at line 669, rebound at 739 and 791, and separately
re-read via `tasks.get` at six further sites (515, 639, 885, 933, 969, 999). Which
sites read fresh and which read stale is currently a code-reading exercise. Making
the phases explicit nodes with declared inputs turns that into a signature.

Intended outcome, in two stages:

- **Stage 1** — the iteration's control flow becomes an explicit, inspectable graph
  with no behaviour change. Worker, job leasing, scheduling, the approval mechanism,
  and `recover.reconcile` are untouched.
- **Stage 2** — a custom SQLite checkpointer plus conversion of the confirmation
  pause into a graph `interrupt()`, delivering the doc's Human Approval section.

Two decisions are recorded up front because they were made deliberately against
stated alternatives:

1. **Staged A→B was chosen over A alone.** Stage 2 introduces a serialized
   continuation, which is a resilience cost: today a deploy can never poison an
   in-flight task, because `recover.reconcile` rebuilds from live rows and nothing
   is suspended inside old code. Once checkpoints carry graph topology, a renamed
   node or changed state schema makes every in-flight task a migration problem.
   This was raised and accepted in exchange for the interrupt model.
2. **Uncaught exceptions become explicit error edges** rather than propagating
   implicitly. This changes what the graph looks like but must **not** change what
   the worker observes — see "Error edges" below.

## Governance prerequisites

These are hard gates from `CLAUDE.md`, not process theatre. **The documentation
half is done (2026-07-26); the enforcement half is not, and is the first code
that lands.**

Recorded:

- **DECISIONS.md entry for the dependency** — "LangGraph adopted as the
  agent-iteration orchestration runtime (2026-07-26)". "langgraph only" is not
  achievable transitively; the entry names all 23 new distributions, and records
  that this is a different trade from the `mcp` amendment.
- **Spec amendment** — `BUILD_SPEC_PHASE4.md` §9, second narrow exception on the
  framework-swap bullet. Scoped to `run_iteration` and `_call_tool` only, with the
  multi-agent stop line and §7 explicitly untouched, and no §7 metric trigger
  claimed.
- **CLAUDE.md** — allowlist hard rule carries `langgraph` (importable only under
  `harness/agent/`), the langsmith egress facts, and the `LLMProvider` constraint;
  Current status carries a "Ratified but unbuilt" entry.
- **RISKS.md** — three accepted rows: second HTTP stack, in-flight migration
  surface, 23-distribution dependency growth.

Still to enforce, before or with the first dependency commit:

- **`LANGSMITH_TRACING=false` and `LANGCHAIN_TRACING_V2=false`** set explicitly in
  `conftest.py` and the container environment, never relied on as defaults.
- **A no-egress test** asserting no socket opens to any host outside the configured
  llama.cpp endpoints during a full agent iteration. `langsmith.client` imports
  `requests`, which does not route through `harness/tools/egress` and so inherits
  neither the host allowlist nor DNS pinning — this test is the only control in
  that stack's path.
- **Exact version pins** in `requirements.lock`, regenerated with `uv export` and
  committed alongside `uv.lock`.
- **The import-scan test extended** so `langgraph` and `langchain_core` are
  importable only under `harness/agent/`.
- **`LLMProvider` stays the model interface.** No `BaseChatModel`, no langchain
  provider packages. `decide` calls `deps.llm.chat_structured` directly.

Note for the record: the `training/shadow/` experiment (FINDINGS.md, 2026-07-26)
measured graph structure changing 3 of 200 real decision points, and found the
dominant failure mode to be completion-criteria validation, which this change does
not address. This plan is justified on structure and maintainability, not on
decision quality.

---

# Stage 1 — the node/edge architecture

The graph replaces the **bodies** of `run_iteration` (655–1110) and `_call_tool`
(414–652). Nothing else changes.

## Design rules

1. **A node is a unit of durable effect.** Anything that writes SQLite, calls the
   LLM, or executes a tool is a node. Side-effect-free predicates are edges.
2. **Routers are pure functions of state.** No router touches the DB, so a Stage 2
   replay takes the same edge from the same channel values.
3. **Leaf helpers are byte-identical.** `_budget_failure`, `_criteria`,
   `_execute_action`, `_prepare_write`, `_write_preconditions`, `_fingerprint_count`,
   `_deny_decision_or_revise`, `_active_step_hint`, `_receipt`, `plan.produce`,
   `assemble_agent_context`, `build_decision_instruction` are **not** rewritten.
   This bounds the diff to control flow.
4. **One routing function.** `_route(state) -> state["route"]`, with a per-node
   `path_map`. The diagram is then exactly the union of the path maps.
5. **Every node has an error edge.** `error → END` is the only static edge.

**Symbol constraints (verified by grep, non-negotiable).** `run_iteration` is
imported by 7 test files; `_execute_action` and `_fingerprint_count` by
`tests/m20/test_mcp_gateway.py:8`; `build_decision_instruction` by
`training/harvest/source.py:13` and `training/shadow/export_traces.py:26`;
`run_and_reschedule` by `harness/jobs/worker.py:163`. All keep their names and
signatures. `_call_tool` is imported nowhere and may dissolve.

## Nodes

**Preamble**

| Node | Lines | Responsibility | Routes |
|---|---|---|---|
| `load_task` | 668–671 | `tasks.get`; classify terminal / `waiting_for_user` / `paused` | `end` \| `ok` |
| `budget_guard` | 672–673 | `_budget_failure` verbatim; classify `pending_action_id` | `end` \| `pending_action` \| `ok` |

**Phase 4 — pending-action re-entry (three nodes after Stage 2)**

| Node | Lines | Responsibility | Routes |
|---|---|---|---|
| `load_pending_action` | 677–685, 711 | `get_action`, `registry.get`; classify external reconciliation vs inactive pending action | `verify_external` \| `end` |
| `verify_external_action` | 686–694 | `gateway.verify_action`; its `except` is normal control flow, **not** an error edge | `verify_unavailable` \| `pending` \| `resolved` |
| `record_external_verdict` | 695–710 | `complete_action` with the reconciliation receipt | `ok` |

Human-approval resumption no longer re-enters through this preamble. Stage 2
restores the suspended `dispatch_action` node directly from its checkpoint.

**Context and planning**

| Node | Lines | Responsibility | Routes |
|---|---|---|---|
| `load_context` | 722–736, 738, 755 | `prior_session_context`; classify queued/planning vs running | `plan` \| `running` \| `end` |
| `retrieve_context_parallel` | migration Phase 4 | planning: semantic memory only; running: one semantic branch alongside read-only core-memory and recent-observation reads; fixed-order merge | `plan` \| `running` |
| `plan_task` | 738–754 | queued→planning transition, `plan.produce`, catches `PlanRejected` | `ok` |
| `load_observations` | 758–765 | `current_step_ids`, `observed`, 3-identical-receipt detection; reads the revision budget from the **stale** `state.task`, matching line 765 | `revise` \| `fail` \| `ok` |

**Decision**

| Node | Lines | Responsibility | Routes |
|---|---|---|---|
| `select_step` | 787–791 | `active_step`, `get_steps`, **spend the step**, rebind `state.task` | `ok` |
| `prepare_decision` | 792–831 | `all_steps_complete`, `active_step_ready`, instruction, fixed-order `assemble_agent_context` from retrieved state | `ok` |
| `decide` | 832–883 | `decision_tokens`; the `for attempt in range(2)` loop stays **internal** | `decided` \| `invalid` |
| `record_decision_failure` | 884–897 | fresh `tasks.get`, `+failures`, `invalid_decision_output` | `ok` |
| `dispatch_decision` | 899–901, 925–927, 1037–1039, 1103 | write-free classifier owning Phase 14's dispatch table | 9 routes |

`select_step` **must** stay its own node: it is the only place a step is spent, and
Stage 2's resume must not re-enter it or `spent["steps"]` double-counts.

`decide` keeps its retry internal rather than as a graph cycle — there is no durable
write between attempts, so a cycle would add a checkpoint boundary inside a pure
retry and consume recursion budget for a non-decision.

**`call_tool` branch — six nodes plus one shared denial terminal**

| Node | Lines | Responsibility | Routes |
|---|---|---|---|
| `deny_step_not_active` | 902–909 | `deny_decision` with `_active_step_hint` | `ok` |
| `tool_admission` | 429–505 | G1–G5; no durable write; emits `state.denial` or falls through | `deny` \| `ok` |
| `repeat_guard` | 506–536 | G6 `loop_detected`; G7 fresh `tasks.get` (line 515), revise vs fail | `revise` \| `fail` \| `ok` |
| `prepare_dispatch` | 538–597 | G8–G12; `get_plan` raises `ValueError` → error edge | `deny` \| `ok` |
| `dispatch_action` | 598–629 | `tasks.dispatch_action` (mutex untouched), G13, replay, confirmation `interrupt()` and resume validation | `deny` \| `replay` \| `ok` |
| `execute_dispatched_action` | 630–652 | `_execute_action` + read-interval checkpoint | `ok` |
| `deny_tool_decision` | shared: 431, 449, 471, 480, 498, 547, 564, 590, 618 | `_deny_decision_or_revise` if `denial["revisable"]`, else `deny_decision` | `ok` |

Not one node (240 lines, 13 exits, no benefit at the point of maximum complexity),
and not seventeen: nine of the gates reduce to the *same* durable write.

⚠️ **`revisable` must be an explicit flag, never inferred from the reason string.**
`gateway.prepare` genuinely raises `ArgumentsInvalidError("tool_not_allowed")`
(`harness/tools/gateway.py:263`), and G12/G13 propagate `str(error)` into plain
`deny_decision`. Set `revisable=True` only at the three sites that call
`_deny_decision_or_revise` today: 431, 449, 564.

⚠️ **Gate order cannot be regrouped.** `loop_detected` (507) fires before the
write-file policy check (541). Hoisting the read-only gates would suppress
`loop_detected` for calls that later fail G8. `tool_admission` is a *contiguous
slice*, not a semantic grouping.

**Remaining branches**

| Node | Lines | Responsibility | Routes |
|---|---|---|---|
| `refuse_complete_step` | 928–944 | fresh `tasks.get`, `+failures`, `decision_refused` | `ok` |
| `evaluate_completion` | 946 | populate criteria memo; expose `failures`, `claims` | `failures` \| `ok` |
| `refuse_completion` | 947–993 | `latest_for_task` compare, `decision_refused`, repeat → `loop_detected` | `revise` \| `fail` \| `ok` |
| `commit_step_completion` | 995–997 | `tasks.complete_step` | `ok` |
| `revise_plan_gate` | 999–1015 | fresh `tasks.get`; exhausted → checkpoint + `budget_exhausted` | `exhausted` \| `ok` |
| `ask_user` | 1029–1036 | `transition("waiting_for_user", checkpoint_reason=…)` | `ok` |
| `refuse_finish` | 1043–1078 | `unfinished_steps` payload incl. the **uncached** `_criteria` at 1062 | `ok` |
| `complete_task` | 1081–1102 | `transition("completed", after_event=enqueue_answer_distillation)` | `ok` |

**Shared terminals**

| Node | Subsumes | Responsibility |
|---|---|---|
| `revise_plan` | 517–527, 766–776, 973–983, 1017–1027 | `plan.produce(..., revision=True, …)` — argument-identical at all four sites |
| `fail_task` | 529–535, 778–784, 985–993, 1009–1015, 1104–1110 | `transition("failed", result=partial_result(…, state.fail_reason))` |
| `error` | — | no durable writes; see below |

Gates are site-specific (different freshness, different preceding writes, different
reason strings); the revise/fail *actions* are textually identical, so they are one
node each. This removes five near-duplicate nodes without touching a predicate.

## Diagram

```mermaid
flowchart TD
  START([START]) --> load_task
  load_task -->|end| E([END])
  load_task -->|ok| budget_guard
  budget_guard -->|end| E
  budget_guard -->|pending_action| load_pending_action
  budget_guard -->|ok| load_context

  subgraph P4["Phase 4 — pending-action re-entry"]
    load_pending_action -->|verify_external| verify_external_action
    verify_external_action -->|resolved| record_external_verdict
  end
  load_pending_action -->|end| E
  verify_external_action -->|verify_unavailable| E
  verify_external_action -->|pending| E
  record_external_verdict --> E

  load_context -->|plan| retrieve_context_parallel
  load_context -->|end| E
  load_context -->|running| retrieve_context_parallel
  retrieve_context_parallel -->|plan| plan_task --> E
  retrieve_context_parallel -->|running| load_observations
  load_observations -->|revise| revise_plan
  load_observations -->|fail| fail_task
  load_observations -->|ok| select_step

  select_step --> prepare_decision --> decide
  decide -->|invalid| record_decision_failure --> E
  decide -->|decided| dispatch_decision

  dispatch_decision -->|call_tool| tool_admission
  dispatch_decision -->|deny_step_not_active| deny_step_not_active --> E
  dispatch_decision -->|complete_step| evaluate_completion
  dispatch_decision -->|refuse_complete_step| refuse_complete_step --> E
  dispatch_decision -->|revise_plan| revise_plan_gate
  dispatch_decision -->|ask_user| ask_user --> E
  dispatch_decision -->|finish| complete_task --> E
  dispatch_decision -->|refuse_finish| refuse_finish --> E
  dispatch_decision -->|fail| fail_task

  subgraph CT["call_tool"]
    tool_admission -->|ok| repeat_guard
    repeat_guard -->|ok| prepare_dispatch
    prepare_dispatch -->|ok| dispatch_action
    dispatch_action -->|ok| execute_dispatched_action
  end
  tool_admission -->|deny| deny_tool_decision
  prepare_dispatch -->|deny| deny_tool_decision
  dispatch_action -->|deny| deny_tool_decision
  repeat_guard -->|revise| revise_plan
  repeat_guard -->|fail| fail_task
  dispatch_action -->|replay| E
  dispatch_action -.->|interrupt| approval([durable approval pause])
  approval -.->|Command resume| dispatch_action
  execute_dispatched_action --> E
  deny_tool_decision --> E

  evaluate_completion -->|failures| refuse_completion
  evaluate_completion -->|ok| commit_step_completion --> E
  refuse_completion -->|revise| revise_plan
  refuse_completion -->|fail| fail_task
  refuse_completion -->|ok| E
  revise_plan_gate -->|exhausted| fail_task
  revise_plan_gate -->|ok| revise_plan
  revise_plan --> E
  fail_task --> E

  ALL[["every node · __error__"]] -.-> error --> E
```

Longest path is 14 supersteps. **Set `recursion_limit=50` explicitly** so adding a
node never produces a mysterious `GraphRecursionError`.

## State

Runtime handles ride in `config["configurable"]["deps"]`, **never in state** — a
live SQLite connection in a channel would break Stage 2 serialization.

```python
@dataclass
class IterationDeps:
    database: Database; llm: LLMProvider; registry: ToolRegistry
    gateway: ToolGateway; context_settings: ContextSettings
    memory_settings: MemorySettings | None; embedding_query_prefix: str
    ingest_settings: IngestSettings | None
    failure: BaseException | None = None

def keep_first(old, new):          # the criteria memo: compute-once, never re-key
    return old if old is not None else new

class IterationState(TypedDict, total=False):
    task_id: str; trace_id: str
    task: tasks.Task; task_version: int
    steps: list[tasks.PlanStep]; observed: list[tasks.Action]
    active_step: tasks.PlanStep | None
    action: tasks.Action | None; spec: ToolSpec | None
    reconciliation: dict | None
    prior_tasks: list[dict]; retrieved_memories: list[ContextItem]
    all_steps_complete: bool; active_step_ready: bool
    criteria: Annotated[tuple[list[dict], list[int]] | None, keep_first]
    messages: list[Message]
    decision: dict | None; invalid_reason: str
    arguments: dict; arg_hash: str; repeats: int
    intent_hash: str | None; prior_state: dict | None
    requires_confirmation: bool; external_disclosure: dict | None
    idempotency_key: str
    denial: dict | None; revision_denial: dict | None; fail_reason: str | None
    route: str; error_node: str | None; error_type: str | None
```

### Staleness — the rule that makes this safe

The current code deliberately distinguishes the iteration's task snapshot from a
fresh read taken for one specific decision. The state object must preserve both.

> **`state["task"]` is written by exactly three nodes** — `load_task` (669),
> `plan_task` (739), `select_step` (791). Nothing else writes it.

Every node that today takes `current = tasks.get(...)` takes it as a **local** and
does not write it back: `repeat_guard` (515), `execute_dispatched_action` (639),
`record_decision_failure` (885), `refuse_complete_step` (933), `refuse_completion`
(969), `revise_plan_gate` (999).

- **`spent` is never a channel.** The local at 789 is deliberately shadowed at 886
  and 934; that shadowing is *why* those sites re-read. Every node that writes
  `spent` computes `dict(fresh_task.spent)` locally.
- **`task_version`** exists purely as an assertion surface — a debug hook asserts
  it matches `state["task"].version` at node entry, so an accidental rebind fails a
  test rather than production.
- **Auto-refreshing `task` at node entry is rejected**: it would erase the
  deliberate difference between line 765 (stale) and 516 (fresh).

⚠️ Lines 516 and 765 disagree on freshness when reading the revision budget. They
are equivalent today (nothing mutates `spent["revisions"]` between them). Preserve
both verbatim; file an issue, do not normalise here.

### The criteria memo

`criteria_cache` (801) is a single-slot memo keyed by nothing, populated
conditionally at 812 and read at 946. Benign today because both readers pass the
same `step`. Encode it as an ordinary last-value state channel: `prepare_decision`
writes it before either reader, and a new iteration overwrites it rather than
accumulating checkpoint state. Two hard requirements:

1. `prepare_decision` retains the short-circuit (compute only when the step has an
   observation), or `evaluate_completion` computes it fresh exactly as today.
2. **`refuse_finish` (1062) calls `_criteria` directly and must never read or write
   `state["criteria"]`** — that call is on `incomplete[0]`, a different step.
   `tests/maintenance/test_criteria_revalidation.py` monkeypatches
   `loop_module.validators.evaluate` and counts calls; it guards this directly.

## Early returns → edges

All ~20 `return`s become edges to `END`, not error edges. Notable mappings:

| Line | Becomes |
|---|---|
| 691 `verify_action` raised (**swallowed today**) | `verify_external_action` → `verify_unavailable` → END. **Not** an error edge. |
| 629 idempotent replay | `dispatch_action` → `replay` → END |
| implicit 652 confirmation required | `dispatch_action` → `interrupt()`; `Command(resume=...)` re-enters the node, then follows `ok` |
| 443/461/478/487/505, 554/576/597, 625 | → `deny_tool_decision` → END |
| 536, 785, 994 | → shared `revise_plan` / `fail_task` → END |

## Error edges

**Contract to preserve.** Today an exception escapes `run_iteration`, escapes
`run_and_reschedule` before the reschedule block (`loop.py:1138-1143`) so **no
`enqueue_step`**, and reaches `worker.py:180` → `jobs.fail(...)`. Critically
`surface_task_status` and `jobs.complete` do **not** run (they are in the `else:`).
Partial writes stay committed.

```python
def node(name):
    def wrap(fn):
        @functools.wraps(fn)
        async def run(state, config):
            deps = config["configurable"]["deps"]
            try:
                return await fn(state, deps)
            except Exception as exc:          # NOT BaseException
                deps.failure = exc
                return {"route": "__error__", "error_node": name,
                        "error_type": type(exc).__name__}
        return run
    return wrap

# in run_iteration, after ainvoke:
if deps.failure is not None:
    raise deps.failure        # preserves type, message, __traceback__
```

1. **`except Exception`, never `BaseException`** — `asyncio.CancelledError` must
   propagate so the worker's `jobs.release` path (`worker.py:177`) still runs.
2. **The error node writes nothing.** Nothing is written today between the raise and
   `jobs.fail`; a diagnostic event here would be a behaviour change.
3. **Re-raising is mandatory.** Swallowing flips the worker from `jobs.fail` to
   `jobs.complete` + `surface_task_status`, and lets `run_and_reschedule` re-enqueue
   a task the exception was meant to stop.
4. **The exception lives on `deps`, not state** — state must stay serializable.

Sites that become error edges: `PlanRejected` from `revise_plan` (517, 767, 973,
1017) and `deny_tool_decision` (helper line 400); `ValueError("task has no
committed plan")` from `prepare_dispatch` (584); `IllegalTransition`/
`VersionConflict` from any transition node; non-`Truncated`/`StructuredOutput`/
`SchemaValue` LLM errors from `decide`.

---

# Stage 2 — checkpointer and interrupts (implemented)

- **Checkpointer**: a `BaseCheckpointSaver` subclass implementing `aget_tuple`,
  `alist`, `aput`, `aput_writes`, with `thread_id = task_id`. It must go through
  `harness.store.db.transaction` to inherit `BEGIN IMMEDIATE` rather than opening a
  second write path. **Use a separate `graph_checkpoints` table** joined on
  `task_id`, so `tasks.write_checkpoint`, `_checkpoint_state`, and
  `recover.reconcile` keep their exact current meaning. Note the existing
  `checkpoints` table is write-only audit — nothing reads it back — so Stage 2 is
  also building the restore path that does not exist today.
- **Confirmation as interrupt**: `dispatch_action` calls
  `interrupt({action_id, tool_id, disclosure})` instead of ending. Resumption
  uses `Command(resume=…)`, and `resume_confirmed_action` is **deleted**.
  `tasks.confirm_action` and the job enqueue remain the trigger.
- **The gateway gate still applies.** `gateway.execute` independently re-verifies
  `action_id`, `arguments_hash`, `disclosure_hash`, `idempotency_key`, and
  `confirmed_at`. Any resume path must still satisfy it.

Implementation uses migration `0014_graph_checkpoints.sql`,
`harness/store/graph_checkpoints.py`, and the LangGraph-only adapter in
`harness/agent/checkpoint.py`. `graph_checkpoint_writes` is the companion table
needed for LangGraph's pending interrupt/resume writes; both tables are joined to
`tasks` and remain separate from the audit `checkpoints` table.

**Resume compatibility policy:** every snapshot carries
`GRAPH_CHECKPOINT_SCHEMA_VERSION`. Node/channel/state changes that are not
resume-compatible must bump that version. A missing matching interrupt or a
version mismatch on a suspended confirmation fails closed before tool execution;
there is no reconstruction, procedural fallback, or best-effort execution of a
confirmed action. A checkpoint left at a completed iteration boundary is derived
orchestration state and is discarded/rebuilt from Nous' durable task rows after a
version bump. Operators must drain/cancel in-flight confirmations or provide an
explicit checkpoint migration before deploying an incompatible graph.

**Stage 2 invariants carried forward:** no runtime handles or live exceptions in
state; keep `select_step` separate from the resumed node (double-spend risk);
`thread_id = task_id`; `_build_graph(checkpointer=None)` remains a factory
parameter; routers stay pure; no accumulating reducers.

---

# TODO — reflection node (Phase 12, gated)

The design doc's `Reflection` stage is **not** in this plan. There is no reflection
phase in the current runtime (`grep -rn "reflect" harness/agent/` returns nothing),
and it is Phase 12 scope.

Per `CLAUDE.md`, Phases 10–12 are ratified as specs only: no code until each phase's
§0 entry gate passes (or a recorded operator waiver) **and** its governance milestone
(M46 for Phase 12) re-ratifies its thresholds against real evidence. Phase 10
additionally requires Phase 9 built, green, and production-proven.

Leave a placeholder comment at the `complete_task` / `commit_step_completion`
boundary noting where a reflection node would attach, and nothing more. Do not add
the node, an enum value, a config flag, or a dormant edge.

---

# Verification

**Primary proof — differential golden test.** Snapshot the current body as
`harness/agent/_loop_legacy.py` (git-tracked, deleted at the end of the migration).
Add `tests/m9/test_graph_parity.py`: for ~25 scenarios, run legacy and graph against
two fresh `tmp_path` databases seeded identically, driven by the same `FakeLLM`
script (`harness/llm/fake.py` queues structured outputs deterministically). Assert
equality of:

- the ordered `(event_type, payload)` stream, normalising `event_id`/`created_at`/`trace_id`;
- the final `tasks` row including **`version`** — it counts writes, so any extra or
  missing `UPDATE` shows up immediately. This is the sharpest instrument available;
- `actions` (`tool_id`, `arguments_hash`, `status`, `receipt`, `requires_confirmation`,
  `idempotency_key`, `confirmed_at`);
- `plans`/`plan_steps` version and per-step status;
- the ordered `checkpoints.reason` sequence;
- the `jobs` table — catches the `distill_answer` enqueue and any spurious `enqueue_step`.

Scenario coverage must include: read-only multi-step to `finish`; each of the nine
tool-denial reasons; `repeats == 2` and `repeats == 3` with and without revision
budget; three-identical-observation both ways; write_file confirmation dispatch and
its Phase-4b resumption; external verifiable action with all three verdicts and with
`verify_action` raising; decision truncation then success; decision failing both
attempts; `complete_step` with failing criteria twice to trip
`repeated_completion_refusal`; `finish` with unfinished steps hitting the uncached
`_criteria` at 1062; `ask_user`; `fail`; deadline expiry; each budget key.

**Exception parity.** Parametrized over each raise site, assert
`pytest.raises(ExactType)` out of `run_iteration` and that post-raise DB state
matches legacy exactly (partial writes must match).

**Worker-level parity.** Drive `Worker.run_once` with an injected failure; assert
`jobs.fail` ran, `attempts` incremented, `job_failed` at attempt 1 and `job_dead` at
attempt 2 (`max_attempts=2`), `surface_task_status` **not** called, `jobs.complete`
**not** called, no `agent_step` enqueued. This catches an error node that swallows.

**Cancellation parity.** Raise `asyncio.CancelledError` inside a node; assert it
escapes untouched so `jobs.release` runs.

**Edge-coverage ablation.** Instrument the compiled graph with a visit recorder; run
the full suite; assert every node **and every `path_map` entry** was exercised. An
unvisited edge is dead code or a missing test.

**Existing tests, unmodified** — these cover the path and must pass as-is:
`tests/m9/test_agent_loop.py`, `tests/m9/test_agent_completion_repair.py`,
`tests/m9/test_policy_denial_revision.py`, `tests/m12/test_agent_scenarios.py`,
`tests/m14/test_verifiable_external.py`, `tests/m11/test_write_recovery.py`,
`tests/m20/test_mcp_gateway.py`, `tests/m28/test_ingest_pipeline.py`,
`tests/maintenance/test_criteria_revalidation.py`.

**Full gate.** Structural refactor of a governed path → the CLAUDE.md release tier
applies: full offline `pytest -q` + `ruff check .` + `ruff format --check .`.

# Files

| File | Change |
|---|---|
| `harness/agent/graph.py` | **new** — nodes, routers, state, `_build_graph()` |
| `harness/agent/loop.py` | `run_iteration` becomes the graph invoker + error re-raise; `_call_tool` dissolves; helpers and `run_and_reschedule` unchanged |
| `harness/agent/_loop_legacy.py` | **new, temporary** — parity reference, deleted at the end |
| `tests/m9/test_graph_parity.py` | **new** — the differential harness |
| `pyproject.toml`, `requirements.lock` | `langgraph` pinned; regenerate with `uv export` |
| `conftest.py` | `LANGSMITH_TRACING=false`, `LANGCHAIN_TRACING_V2=false` |
| `docs/project/DECISIONS.md` | ✅ done 2026-07-26 — dependency entry + spec amendment |
| `docs/specs/BUILD_SPEC_PHASE4.md` | ✅ done 2026-07-26 — §9 second narrow exception |
| `docs/design/DESIGN_LANGGRAPH_ORCHESTRATION.md` | ✅ done 2026-07-26 — moved from repo root, status ratified-as-rationale, three sections narrowed |
| `docs/project/RISKS.md` | ✅ done 2026-07-26 — three accepted rows |
| `CLAUDE.md` | ✅ done 2026-07-26 — allowlist update + "Ratified but unbuilt" status entry |
| `tests/m18/test_mcp_client.py:192` | generalize the AST import-scan so `langgraph`/`langchain_core` are confined to `harness/agent/` the way `mcp` is to `harness/mcp/` |

**Not touched:** `harness/store/` (transaction contracts), `harness/tools/gateway.py`
(independent external re-verification), `harness/jobs/worker.py`,
`harness/agent/recover.py`, `harness/schedule/`.
