# Design Proposal: Integrating LangGraph into Nous

## Status

Ratified as rationale, 2026-07-26 (`DECISIONS.md`). Rationale only — this
document is never normative. The binding texts are `BUILD_SPEC_PHASE4.md` §9 as
amended and the `CLAUDE.md` dependency-allowlist hard rule; the buildable form
is `docs/plans/LANGGRAPH_INTEGRATION_PLAN.md`.

Three sections below are ratified with their scope narrowed, and the narrowing
governs:

- **Reflection** (in *Current Architecture*, *Proposed Architecture*, and
  *Better Testing*) is **not adopted**. No reflection phase exists in the
  runtime today, and it is Phase 12 scope, gated behind that spec's §0 entry
  gate and the M46 governance milestone. The plan leaves a placeholder comment
  and nothing else.
- **Parallelism** was not adopted in Stages 1–2. The operator separately
  ratified migration Phase 4 on 2026-07-26, narrowed to the existing agent
  context inputs: one semantic-memory branch plus read-only core-memory and
  recent-observation siblings. There are no concurrent model calls, new
  retrieval sources, ranking changes, or Section 7 activations.
- **Checkpointing** landed in Stage 2 as a separate `graph_checkpoints`
  table. The existing `checkpoints` table stays write-only audit and
  `recover.reconcile` keeps its current meaning.

*Migration Strategy* Phase 1 (wrap the runtime in a single node) is skipped: a
one-node graph proves nothing and still pays the whole dependency cost. The plan
goes straight to the split, defended by a differential golden test.

## Motivation

Nous already provides durable task execution, SQLite-backed
checkpointing, long-lived tasks, human approval gates, episodic memory,
core digest memory, artifact-derived memory, MCP integration, auditable
tool execution, structured receipts, and strong safety boundaries.

LangGraph should **not** replace Nous' architecture. Instead, it should
become the orchestration runtime underneath the existing execution
engine.

## Goals

-   Preserve existing task semantics.
-   Preserve SQLite storage.
-   Preserve memory implementation.
-   Preserve tool implementation.
-   Preserve approval model.
-   Replace only the execution orchestration.

## Non-Goals

Do **not** replace: - Episodic memory - Trust ranking - Artifact
memories - Session summaries - MCP registry - Receipt system - Safety
model - CLI - REST API

## Current Architecture

``` text
Task
 ↓
Planner
 ↓
Loop
 ↓
Decision
 ↓
Tool
 ↓
LLM
 ↓
Reflection
 ↓
Done
```

The execution flow is largely procedural. As behaviors are added, the
runtime becomes harder to visualize and maintain.

## Proposed Architecture

``` text
             START
                |
                v
        Retrieve Memory
                |
                v
            Planner
                |
                v
           Decision Node
          /             \
 Execute Tool        Finish Task
      |
      v
 Need Approval?
   /         \
Interrupt   Continue
    |
    v
Resume Graph
    |
    v
Reflection
    |
    v
 Finished?
```

LangGraph becomes the runtime while Nous remains the platform.

## Graph State

``` python
class TaskState:
    task_id
    goal
    conversation_context
    retrieved_memories
    current_plan
    tool_results
    pending_actions
    approval_request
    observations
    retry_count
    final_answer
```

State transitions become deterministic while LLM reasoning remains
probabilistic.

## Memory Integration

Current:

``` text
User
 ↓
Retrieve Memories
 ↓
LLM
 ↓
Tool
 ↓
LLM
 ↓
Store Memory
```

Proposed:

``` text
Retrieve Core Digest
        ↓
Retrieve Episodic Memory
        ↓
Retrieve Session Context
        ↓
Planner
        ↓
Executor
        ↓
Answer
        ↓
Memory Distillation
        ↓
Artifact Extraction
        ↓
Persist
```

Existing retrieval algorithms, trust scoring, embeddings, provenance,
and schema remain unchanged.

## Tool Integration

Filesystem, MCP, Google Calendar, web search, reminders, and local
utilities remain unchanged.

Instead of procedural orchestration:

``` text
Planner
 ↓
Tool
 ↓
Planner
```

use graph orchestration:

``` text
Planner
 ↓
Tool Node
 ↓
Planner
```

Tool execution continues producing receipts, observations, audit
records, and artifact memories.

## Human Approval

Convert procedural pauses into graph interrupts.

Current:

``` text
Execute Tool
 ↓
Pause Runtime
 ↓
Resume Runtime
```

Proposed:

``` text
Tool Request
 ↓
Interrupt
 ↓
User Decision
 ↓
Resume Graph
 ↓
Execute Tool
```

## Checkpointing

Continue using SQLite as the source of truth. Reuse existing persistence
where practical.

## Parallelism

Keep a single active LLM generation. Parallelize only non-LLM work.

``` text
Planner
   |
+--+-----------+
|  |           |
v  v           v
Memory GitHub Docs
 \    |      /
  \   |     /
   +--+----+
      |
      v
Merged Context
      |
      v
     LLM
```

Benefits: - No additional GPU memory pressure - Better CPU/I/O
utilization - Lower latency

## Error Handling

``` text
Tool Failure
    |
 Retry?
 /     \
Yes     No
 |       |
Retry  Planner
```

## Benefits

### Improved Visibility

``` text
✓ Memory Retrieval
✓ Planning
✓ GitHub Search
✓ Read File
✓ Reflection
✓ Final Answer
```

### Easier Extension

``` text
Planner
 ↓
Security Review
 ↓
Code Review
 ↓
Executor
```

### Better Testing

Each node can be unit tested independently: - Planner - Memory
retrieval - Tool execution - Approval - Reflection - Artifact extraction

## Migration Strategy

### Phase 1

Wrap the existing runtime in a single LangGraph node.

### Phase 2

Split into planner, tool, reflection, and completion nodes.

### Phase 3

Convert approvals into graph interrupts.

### Phase 4

Parallelize retrieval work.

### Phase 5

Optionally add specialized nodes such as code review, security review,
or planning heuristics.

## Risks

### Over-modeling

Keep nodes coarse. Do not model every LLM thought as a graph node.

### Duplicate Infrastructure

Continue using Nous implementations for memory, tools, persistence, and
safety.

### Added Complexity

If the execution loop remains small, LangGraph may add unnecessary
abstraction.

## Recommendation

Use LangGraph strictly as the orchestration runtime.

Continue owning: - Memory - Persistence - Tools - Safety - Receipts -
Provenance - APIs

Delegate only: - Execution flow - State transitions - Interrupt
handling - Visualization - Bounded parallel non-LLM execution

This preserves the architectural strengths of Nous while replacing its
procedural execution loop with an explicit, inspectable, extensible
state machine.
