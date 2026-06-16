# Cognitive Agent Harness Design Document v3

## Executive Summary

This document specifies a distributed cognitive architecture for long-running AI agents on consumer hardware. Cognition is decomposed into specialized subsystems responsible for memory, planning, skill selection, orchestration, reasoning, and reflection. The primary objectives are to maintain high-quality reasoning over extremely long sessions while minimizing context-window degradation, inference costs, and memory pollution.

**v2 → v3 changes:** Revised latency budgets to reflect realistic 4090 throughput; added token output caps per tier; tightened memory retrieval with dynamic thresholds and hybrid scoring; added graph-to-text compression for context injection; added tool call latency budget and structured result injection; added Session/Conversation State Manager as a required Phase 1 component; replaced static reflection model with self-evaluation pilot → separate model progression; added Observability & Tracing section with concrete metrics; added Security & Privacy section; added Thermal/Power Management section; reordered Implementation Phasing to reflect new priorities.

---

# Design Goals

## Primary Goals

- Sustain multi-day or multi-week agent sessions.
- Maintain reasoning quality regardless of conversation length.
- Reduce dependency on extremely large models.
- Efficiently utilize consumer hardware.
- Enable modular upgrades of individual cognitive subsystems.
- Mimic functional specialization found in biological cognition.
- **End-to-end latency under 15 seconds for simple queries; under 50 seconds for complex multi-step tasks.**

## Non-Goals

- Perfect biological simulation.
- Autonomous AGI.
- Replacing the primary reasoning model.

---

# Latency Budget

Every component in the pipeline consumes wall-clock time on consumer hardware. This budget must drive architectural decisions. Components that cannot meet their allocation must be parallelized, cached, or simplified.

**Token output caps are enforced per tier.** The primary latency lever on a 4090 is output token count, not input. Caps are non-negotiable — the context assembly layer enforces them before invoking the reasoning model.

| Component | Target Latency | Output Cap | Strategy |
|---|---|---|---|
| Executive Controller classification | ≤ 1.5s | 150 tokens | 7B model, 4-bit quant, short structured prompt |
| Memory retrieval (vector + BM25 + cross-encoder) | ≤ 1.0s | — | ONNX Runtime cross-encoder (GPU ep or optimized CPU); pre-indexed |
| Skill classification | ≤ 0.5s | 100 tokens | 3B model; run parallel with memory retrieval |
| Tool calls (if required) | ≤ 2.0s | — | Async with hard timeout; structured result injection |
| Plan generation | ≤ 2.5s | 400 tokens | 7B model; complex tier only |
| Context assembly | ≤ 0.2s | — | CPU-only string operations |
| Primary reasoning — Simple tier | ≤ 8.0s | 500 tokens | 27B Q4_K_M |
| Primary reasoning — Standard tier | ≤ 18.0s | 800 tokens | 27B Q4_K_M |
| Primary reasoning — Complex tier | ≤ 30.0s | 1,000 tokens | 27B Q4_K_M |
| Reflection / self-evaluation | ≤ 5.0s | 300 tokens | Self-eval prompt (Phase 1–2); 7B model (Phase 3+) |
| Memory write | async | — | Non-blocking; queued post-response |
| **Total — Simple** | **≤ 12s** | | Retrieval + skill run in parallel |
| **Total — Standard** | **≤ 28s** | | Retrieval + skill run in parallel |
| **Total — Complex** | **≤ 48s** | | Retrieval + skill run in parallel; tools overlap with retrieval where possible |

**Revision budget.** Each reflection revision cycle adds up to 35s (Standard) or 35s (Complex) to the total. The `revision_budget` is tracked wall-clock from the moment the first draft is produced. If a second revision would push past 2× the base latency target, it is skipped and the best draft is returned with a transparency note.

### Latency Reduction Strategies

**Parallelize early-stage components.** Memory retrieval, skill classification, and eligible tool pre-calls are independent and run concurrently after task classification completes.

**Token output caps.** On a 4090 at Q4_K_M, a 27B model generates roughly 30–40 tokens/second. A 1,000-token cap yields ~25–33s of generation time. Caps are the primary mechanism for hitting latency targets; they are not optional quality tradeoffs.

**ONNX Runtime cross-encoder.** The cross-encoder re-ranker (ms-marco-MiniLM-L-6-v2 or equivalent) must run via ONNX Runtime with `ExecutionProvider=CUDAExecutionProvider` or `OpenVINOExecutionProvider`. Pure PyTorch cross-encoding on CPU easily exceeds the 1.0s retrieval budget.

**Speculative prefill.** While the Executive Controller classifies, begin warming the reasoning model's KV cache with the system prompt and user message preamble.

**Async memory writes.** Memory storage never blocks the response path. New experiences are queued and written after the response is returned.

**Thermal headroom.** On sustained complex workloads, GPU boost clocks decay under thermal pressure. A 10% latency buffer is built into all complex-tier targets to account for this. See the Thermal/Power Management section.

---

# Architectural Overview

```
User Request
     │
     ▼
┌─────────────────────────────────────────────────┐
│           Session State Manager                 │  CPU / KV store
│  - Resolve session_id                           │  Target: ≤0.1s
│  - Load active_goal, turn_history, boundaries   │
└──────────────────┬──────────────────────────────┘
                   │
                   ▼
┌─────────────────────────────────────────────────┐
│           Executive Controller                  │  7B model
│  - Classify request + assign tier               │  Target: ≤1.5s
│  - Produce memory_query + tool_hints            │
│  - Update session active_goal if changed        │
└──────────────────┬──────────────────────────────┘
                   │
      ┌────────────┼────────────┐
      │  (parallel)│            │
      ▼            ▼            ▼
┌───────────┐ ┌──────────┐ ┌──────────────────┐
│  Memory   │ │  Skill   │ │  Tool Pre-call   │
│  System   │ │Classifier│ │  (if hinted)     │
│ vec+BM25  │ │  3B CPU  │ │  async, ≤2.0s    │
│ +rerank   │ │          │ └──────────────────┘
└─────┬─────┘ └────┬─────┘
      └────────────┘
                   │
                   ▼
┌─────────────────────────────────────────────────┐
│              Context Assembly                   │  CPU-only
│  - Compose working memory (token budget)        │  Target: ≤0.2s
│  - Graph-to-text compression (≤10 edges)        │
│  - Inject tool results as structured blocks     │
│  - Enforce per-tier output token cap            │
└──────────────────┬──────────────────────────────┘
                   │
                   ▼  (complex tier only)
          ┌────────────────┐
          │ Planning System│  7B model, ≤2.5s
          │ (conditional)  │  400-token plan cap
          └───────┬────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────┐
│           Primary Reasoning Model               │  27B Q4_K_M
│  - Receives fully assembled context package     │  ≤8–30s by tier
│  - Output capped by tier (500/800/1,000 tokens) │
│  - Does NOT manage memory, tools, or planning   │
└──────────────────┬──────────────────────────────┘
                   │
                   ▼
┌─────────────────────────────────────────────────┐
│      Reflection / Self-Evaluation               │  See phasing
│  - Checklist-based critique                     │  Target: ≤5s
│  - Max 2 revision cycles; revision_budget check │
│  - Skipped for Simple tier                      │
└──────────────────┬──────────────────────────────┘
                   │
         ┌─────────┴──────────┐
         ▼                    ▼
    Response            Async Memory Write
    returned            + Session State Update
                        (non-blocking)
```

---

# Core Components

## 0. Session / Conversation State Manager

### Purpose

Track within-session and cross-session state independently of the memory system. This is a required Phase 1 component, not a future enhancement — without it, multi-turn interactions cannot maintain coherent goal tracking.

### Responsibilities

- Assign and resolve `session_id` per conversation
- Maintain `active_goal`: the current high-level objective the user is pursuing
- Track `turn_count` and `context_window_boundary` (the token offset at which earlier turns are no longer in-context)
- Persist lightweight turn history for the Executive Controller to reference
- Update `active_goal` when the Executive Controller signals a goal change

### State Schema

```json
{
  "session_id": "sess_20260422_a3f9",
  "active_goal": "Design and deploy a zero-downtime Kubernetes migration",
  "turn_count": 7,
  "context_window_boundary": 4200,
  "turn_history": [
    { "turn": 1, "summary": "User asked about StatefulSet options", "tier": "standard" },
    { "turn": 2, "summary": "User requested rollback strategy", "tier": "complex" }
  ],
  "session_start": "2026-04-22T09:14:00Z",
  "last_active": "2026-04-22T09:47:33Z"
}
```

### Storage

Lightweight key-value store (SQLite or Redis) keyed by `session_id`. Session state is loaded at the start of every request and updated async after the response. Sessions expire after 24 hours of inactivity; expired sessions are summarized and written to episodic memory before deletion.

### Integration with Executive Controller

The Executive Controller receives the current session state alongside the user message. If the new request represents a goal shift (detected via its classification output), it emits a `goal_update` field that triggers a session state write before context assembly proceeds.

---

## 1. Executive Controller

### Purpose

Acts as the system's prefrontal cortex and pipeline orchestrator.

### Responsibilities

- Request classification and complexity tier assignment
- Workflow orchestration and subsystem routing
- Goal continuity detection (via session state)
- Memory query formulation

### Recommended Model

7B class model (Qwen3-8B-Instruct or equivalent)

### Complexity Tiers

| Tier | Criteria | Output Cap | Components Activated |
|---|---|---|---|
| Simple | Single-hop factual, no prior context needed, ≤2 reasoning steps | 500 tokens | Memory retrieval, reasoning, no reflection |
| Standard | Multi-hop reasoning, references prior context, 3–6 steps | 800 tokens | Full pipeline minus planning; self-eval reflection |
| Complex | Multi-step planning required, cross-domain, >6 steps | 1,000 tokens | Full pipeline; reflection with revision budget |

### Failure Mode

Malformed or ambiguous classification → default to **Standard** tier. Never default to Complex (latency protection). Never silently drop the request.

### Prompt Contract

```json
{
  "tier": "standard",
  "task_type": "code_generation",
  "required_skill_domains": ["python", "async_programming"],
  "memory_query": "FastAPI async pattern user preferences",
  "tool_hints": [],
  "goal_update": null,
  "reasoning": "User wants refactor of prior code; references earlier conversation"
}
```

---

## 2. Memory System

### Purpose

Manage long-term knowledge independently from the reasoning model's context window.

### Retrieval Architecture: Hybrid Search

- **Vector search** (Qdrant): semantic similarity and paraphrase matching.
- **BM25 keyword search** (SQLite FTS5): exact technical terms, identifiers, and names that embeddings miss.
- **RRF fusion** then **ONNX cross-encoder re-rank** (ms-marco-MiniLM-L-6-v2 via ONNX Runtime, GPU execution provider).

```
Query
  │
  ├──► Vector Search (top-20)  ──►┐
  │                               ├──► RRF Fusion ──► ONNX Cross-Encoder ──► Top-5
  └──► BM25 Search (top-20)   ──►┘                   (GPU ep, ≤0.3s)
```

### Dynamic Retrieval Threshold

The v2 static cosine threshold (< 0.65) is replaced with a **per-tier dynamic threshold** based on cross-encoder scores rather than raw cosine similarity:

| Tier | Minimum cross-encoder score to inject | Rationale |
|---|---|---|
| Simple | 0.75 | High bar — only inject highly relevant memories |
| Standard | 0.60 | Moderate bar — context is often useful |
| Complex | 0.50 | Lower bar — breadth matters for planning |

If no chunks meet the threshold, inject nothing and inform the reasoning model explicitly: `"No relevant history found for this query."` Never inject low-confidence noise.

### Hybrid Truncation Scoring

When the top-N results exceed the working memory token budget, chunks are dropped lowest-score-first using a weighted composite:

```
score = α × cross_encoder_score + β × recency_score + γ × relevance_to_goal
```

Default weights (tune empirically after Phase 1 baseline):
- α = 0.5 (retrieval quality)
- β = 0.3 (recency; decays over 30 days)
- γ = 0.2 (cosine similarity to active_goal embedding)

### Memory Categories

#### Episodic Memory

```json
{
  "type": "episodic",
  "timestamp": "2026-04-22T09:14:00Z",
  "summary": "User deployed Kubernetes cluster; resolved ingress 502 using NGINX annotation nginx.ingress.kubernetes.io/proxy-buffer-size.",
  "tags": ["kubernetes", "nginx", "ingress", "debugging"],
  "embedding_id": "ep_00421"
}
```

#### Semantic Memory

```json
{
  "type": "semantic",
  "fact": "User's production environment uses EKS on eu-west-1.",
  "confidence": 0.95,
  "source": "ep_00421",
  "last_confirmed": "2026-04-22T09:14:00Z"
}
```

#### Procedural Memory

```json
{
  "type": "procedural",
  "title": "Deploy FastAPI to ECS with ALB",
  "steps": ["Build Docker image", "Push to ECR", "Update task definition", "Deploy service", "Validate health check"],
  "success_count": 3,
  "failure_count": 0,
  "last_used": "2026-03-15"
}
```

### Memory Contradiction Handling

Before writing a new semantic fact, the memory system queries for conflicting facts on the same topic. If a conflict is detected:

1. Both facts are flagged with `conflict: true`.
2. The newer fact is written with lower initial confidence (0.7).
3. On retrieval, both are returned together with a conflict marker so the reasoning model can reconcile them.
4. A stale contradicted fact is never returned as ground truth.

### Memory Write Pipeline (Async)

1. Extract new episodic memory from the session turn.
2. Derive semantic facts (lightweight 3B extraction model).
3. Deduplication check (embedding similarity > 0.92 → merge candidate).
4. PII scan and redaction before write (see Security section).
5. Write to episodic and semantic stores.
6. Update Knowledge Graph edges if new relationships detected.

### PII Redaction

All memory writes pass through a PII redaction step before storage. Detected PII (emails, names, IP addresses, credentials) is replaced with typed placeholders (`[EMAIL]`, `[CREDENTIAL]`, etc.). Raw PII is never persisted to disk. See Security & Privacy section.

---

## 3. Knowledge Graph System

### Purpose

Represent relationships between entities rather than storing isolated facts.

### Storage

Lightweight embedded graph database (Kuzu or SQLite adjacency tables):

```sql
CREATE TABLE entities (
  id TEXT PRIMARY KEY,
  type TEXT,           -- user, tool, project, concept, person
  name TEXT,
  properties JSON,
  created_at TIMESTAMP,
  updated_at TIMESTAMP
);

CREATE TABLE relationships (
  id TEXT PRIMARY KEY,
  from_id TEXT REFERENCES entities(id),
  to_id TEXT REFERENCES entities(id),
  relation TEXT,       -- uses, prefers, manages, created, blocked_by
  weight REAL DEFAULT 1.0,
  evidence_episode TEXT,
  created_at TIMESTAMP
);
```

### Graph-to-Text Compression

Graph context is injected into the context package as a **compact inline string**, not as JSON. This is significantly easier for the reasoning model to consume and uses fewer tokens.

Format:
```
[GRAPH] User→prefers→Python(0.9); User→uses→AWS(0.85); User→blocked_by→K8s_Networking(0.6); Project:APIGatewayRefactor→uses→FastAPI; Project:APIGatewayRefactor→deployed_on→EKS
```

**Context injection is capped at ≤10 highest-weight edges per query.** A 2-hop BFS from matched entities is performed first; the top-10 edges by weight are selected. This prevents graph bloat from inflating the context package on long-running sessions.

### Contradiction and Staleness

Edges older than 90 days with no reinforcing evidence are downweighted (weight × 0.8 per 30-day period). Edges that directly contradict a more recent edge of the same relation type are flagged for background review rather than silently overwritten.

---

## 4. Skill Classification System

### Purpose

Determine expertise domains required to solve a task.

### Output Schema

```json
{
  "primary_skill": "kubernetes",
  "secondary_skills": ["networking", "cloud_architecture"],
  "confidence": {
    "kubernetes": 0.91,
    "networking": 0.74,
    "cloud_architecture": 0.62
  },
  "unknown_domain": false
}
```

Skills with confidence below 0.5 are excluded. If `unknown_domain` is true, the request is logged for taxonomy expansion.

### Recommended Model Size

3B class model (CPU or secondary GPU)

---

## 5. Planning System (Complex Tier Only)

### Purpose

Generate structured execution strategies before reasoning begins.

### Plan Schema

Plans are capped at **400 tokens** and structured as JSON for reliable parsing:

```json
{
  "goal": "Design a zero-downtime Kubernetes migration strategy for a stateful service",
  "steps": [
    {
      "id": 1,
      "action": "Audit current StatefulSet configuration and PVC bindings",
      "depends_on": [],
      "tool_required": null,
      "checkpoint": true
    },
    {
      "id": 2,
      "action": "Define migration phases: shadow deployment → canary → cutover",
      "depends_on": [1],
      "tool_required": null,
      "checkpoint": true
    },
    {
      "id": 3,
      "action": "Specify rollback trigger conditions and procedures",
      "depends_on": [2],
      "tool_required": null,
      "checkpoint": true
    }
  ],
  "requires_tools": false
}
```

The `checkpoint: true` flag marks steps that should be verified by the Reflection System. For the initial implementation, all steps are checkpointed. Full checkpointed execution (resuming mid-plan after failure) is a Phase 4 enhancement.

### Plan Failure Handling

If the reasoning model's output does not address one or more checkpointed steps:

1. **Patch**: Re-invoke with a targeted prompt for the missed step only (preferred).
2. **Regenerate**: Re-run with the full plan if multiple steps were missed.
3. **Surface**: After two failed attempts, return the partial response with explicit acknowledgment of what was not completed.

The system never silently drops plan steps.

---

## 6. Tool Routing System

### Purpose

Determine when external tools should be invoked, keeping this decision entirely outside the primary reasoning model.

### Tool Registry Schema

```json
{
  "tool_id": "web_search",
  "trigger_conditions": ["current events", "real-time data", "unknown entity lookup"],
  "input_schema": { "query": "string" },
  "output_schema": { "results": "array", "source_urls": "array" },
  "call_budget_ms": 2000,
  "fallback": "inform_user_no_realtime_data"
}
```

### Tool Call Latency Budget

All tool calls run with a hard **2,000ms timeout**. Calls are executed async and overlap with memory retrieval where the Executive Controller emits `tool_hints` during classification. A tool that exceeds its budget is cancelled; the reasoning model is informed of the failure in its context.

### Tool Result Injection

Tool results are injected as structured blocks, not raw text:

```json
{
  "tool": "web_search",
  "status": "success",
  "data": { "results": [...], "source_urls": [...] },
  "source": "duckduckgo",
  "latency_ms": 847
}
```

If status is `"error"` or `"timeout"`, the data field contains the error reason and the reasoning model is expected to acknowledge the gap explicitly rather than hallucinate around it.

---

## 7. Primary Reasoning Model

### Purpose

Sole responsibility: solve the task given a fully assembled context package.

### Recommended Model

Qwen3-32B Q4_K_M or Gemma 4 31B Q4_K_M (both fit on RTX 4090 at ~18–20GB VRAM). For general reasoning tasks, either is suitable; Gemma 4 31B has a slight edge on abstract reasoning benchmarks, Qwen3-32B on agentic coding tasks.

### Context Package Structure

```
[SYSTEM]
You are a reasoning agent. You receive a structured context package. Reason only
from what is provided. Do not call tools. Do not ask for more information.
Your response must not exceed {output_cap} tokens.

[SESSION]
Goal: {active_goal}
Turn: {turn_count}

[CONTEXT PACKAGE]
Task: {task description}
Tier: {simple|standard|complex}
Plan: {structured plan JSON, complex tier only}
Graph: {inline graph string, if entities detected}
Memories:
  [1] {chunk 1}
  [2] {chunk 2}
  ...
Tool Results: {structured tool result blocks, if applicable}
Skills: {active skill domains}

[USER MESSAGE]
{original user request}
```

### Hard Constraints

- Does not call tools.
- Does not write to memory.
- Does not make orchestration decisions.
- Output token count is enforced by the context assembly layer before invocation; the model is told its cap explicitly in the system prompt.

---

## 8. Reflection / Self-Evaluation System

### Purpose

Critique outputs before delivery. Applied to Standard and Complex tier responses only.

### Implementation Phasing

The reflection component follows a deliberate rollout to avoid paying infrastructure cost before validating value:

**Phase 1–2 (Self-Evaluation):** A self-evaluation prompt is appended to the reasoning model's output generation. The same 27B model critiques its own draft using a structured checklist. This is cheaper (no separate model load), faster (no inter-process call), and often adequate for checklist-style verification tasks. Measure false positive and false negative rates before deciding to graduate.

**Phase 3+ (Separate 7B Model):** If self-evaluation false negative rate exceeds 15% on real workload data, graduate to a dedicated 7B critique model. Use a model from the same family as the reasoning model where possible (same tokenizer, similar training distribution improves critique quality).

### Checklist

```json
{
  "checklist": [
    "Does the response complete all plan steps? (complex tier only)",
    "Does the response contradict any retrieved memory?",
    "Are all stated facts consistent with known context?",
    "Is the response complete relative to the user's request?",
    "Does the response stay within the stated scope?"
  ]
}
```

### Workflow

```
Draft Response
      │
      ▼
Self-Eval / Reflection Model
      │
      ├── PASS: confidence ≥ 0.8 → return response
      │
      └── FAIL: specific critique produced
            │
            ├── revision_budget remaining? → Revision Attempt 1
            │         │
            │         ├── PASS → return revised response
            │         │
            │         └── FAIL + revision_budget remaining? → Revision Attempt 2
            │                   │
            │                   ├── PASS → return revised response
            │                   └── FAIL → return best draft + transparency note
            │
            └── revision_budget exhausted → return best draft + transparency note
```

### Transparency Note

When the system cannot verify the response after maximum revision cycles, it appends:

> "Note: this response may be incomplete — the system was unable to fully verify: [specific concern]. Please review before relying on this output."

---

# Memory Architecture

## Working Memory

| Slot | Content | Token Budget |
|---|---|---|
| System prompt | Role, constraints, output format, output cap | 500 |
| Session | active_goal, turn_count | 150 |
| Task | Classified request + tier + skills | 300 |
| Plan | Structured execution plan (complex only) | 400 |
| Memories | Top-5 retrieved chunks | 2,000 |
| Graph | Compressed inline graph (≤10 edges) | 200 |
| Tool results | Structured tool result blocks | 800 |
| User message | Original request | 500 |
| **Total** | | **≤ 4,850 tokens** |

Working memory hard ceiling: **6,000 tokens**. If budget is exceeded, memories are truncated by hybrid score (lowest score dropped first). Plan is never truncated. System prompt is never truncated.

## Long-Term Memory

| Store | Technology | Capacity |
|---|---|---|
| Episodic (vector) | Qdrant (embedded) | Millions of entries |
| Semantic (vector + structured) | Qdrant + SQLite | Millions of facts |
| Procedural | SQLite JSON | Thousands of workflows |
| Knowledge Graph | Kuzu / SQLite adjacency | Millions of edges |
| Session State | SQLite / Redis | Active sessions only |

---

# Request Lifecycle

```
1.  User submits request
         │
2.  Session State Manager loads session (session_id, active_goal, turn_history)
         │
3.  Executive Controller classifies → tier, memory_query, tool_hints, goal_update
         │
4a. Memory retrieval (hybrid: vec + BM25 + ONNX cross-encoder) ─┐
4b. Skill classification (3B, CPU)                               ├─ PARALLEL
4c. Tool pre-calls (if tool_hints present, async ≤2s)           ─┘
         │
5.  Context assembly → working memory composition → token budget enforcement
         │
6.  (Complex tier) Planning model → structured plan (≤400 tokens)
         │
7.  Primary reasoning model → draft response (capped by tier)
         │
8.  Reflection / self-evaluation → up to 2 cycles within revision_budget
         │
9.  Final response returned to user
         │
10. (Async) Memory write pipeline + session state update
```

---

# Observability & Tracing

Observability is a Phase 1 requirement, not a future enhancement. You cannot optimize, debug, or validate a multi-component pipeline without per-stage instrumentation.

## Minimum Viable Instrumentation (Phase 1)

Start with structured JSON logs per pipeline stage. Each request gets a `trace_id` that propagates through every component log entry.

```json
{
  "trace_id": "tr_20260422_a9c3f1",
  "session_id": "sess_20260422_a3f9",
  "stage": "memory_retrieval",
  "tier": "standard",
  "latency_ms": 412,
  "chunks_retrieved": 5,
  "chunks_injected": 4,
  "top_score": 0.81,
  "threshold_used": 0.60,
  "timestamp": "2026-04-22T09:47:33.412Z"
}
```

Every pipeline stage emits a log entry with at minimum: `trace_id`, `stage`, `latency_ms`, and stage-specific metrics.

## Key Metrics to Track from Day 1

| Metric | Target | Why |
|---|---|---|
| End-to-end latency p50 / p95 | p50 ≤ 12s (simple), ≤ 28s (std), ≤ 48s (complex) | Primary SLA |
| Memory retrieval precision@5 | > 0.7 | Are retrieved chunks actually relevant? |
| Memory retrieval latency | ≤ 1.0s | Component budget compliance |
| Reflection pass rate (first attempt) | > 0.75 | Low pass rate = planning/reasoning problem |
| Reflection false positive rate | < 0.15 | High = wasting revision cycles |
| Revision cycle rate | < 0.25 of Standard+Complex requests | Indicates reasoning model quality |
| Token output utilization | < 90% of cap | If consistently hitting cap, cap may be too low |
| Tool call timeout rate | < 0.05 | High = tool reliability problem |
| Memory write queue depth | < 10 at any time | Indicates async pipeline health |

## Upgrade Path

Once Phase 1 structured logging is stable, migrate spans to **OpenTelemetry** with a local collector (Jaeger or Grafana Tempo). This enables visual trace analysis across components and latency flame graphs for identifying bottlenecks. OTel adoption is a Phase 3 activity — not because it isn't valuable, but because retrofitting it onto a stable logging foundation is far easier than designing around it from scratch.

---

# Security & Privacy

Consumer hardware deployments frequently handle sensitive personal or professional data. This section is non-optional.

## PII Redaction

All data written to persistent storage (episodic memory, semantic facts, knowledge graph) passes through a PII redaction step before write. Detected entities are replaced with typed placeholders:

| PII Type | Placeholder |
|---|---|
| Email addresses | `[EMAIL]` |
| Full names | `[NAME]` |
| IP addresses | `[IP_ADDRESS]` |
| API keys / credentials | `[CREDENTIAL]` |
| Phone numbers | `[PHONE]` |
| Dates of birth | `[DOB]` |

**Implementation:** Use a lightweight NER model (e.g., spaCy `en_core_web_sm` or Microsoft Presidio) running on CPU. This adds < 50ms to the async write pipeline and never touches the response path.

## Local-Only Data Flow

By default, all data stays on-device. No memory content, session state, or user data is transmitted to external services unless the user explicitly configures a cloud API fallback. When a cloud fallback is active, the system must log this clearly and the user must have opted in.

## User Consent for Memory Writes

Memory writes should be transparent to the user. Recommended minimum:

- Inform the user during first session that interactions are stored in local memory.
- Provide a `/memory clear` or equivalent command to wipe episodic and semantic stores.
- Do not write memory during guest/incognito session modes.

## Credential Isolation

Tool credentials (API keys for web search, code execution environments, etc.) are stored in a separate credential store, never in the memory system, and never injected into model context. Tool call results may reference data that came from an authenticated source, but the credential itself is never in the context package.

---

# Thermal / Power Management

Consumer GPUs throttle under sustained load. On an RTX 4090, sustained generation at high utilization causes boost clock decay from ~2,500MHz to ~1,800–2,000MHz within 5–10 minutes, adding 20–30% to generation latency. This is not a hardware defect — it is expected behavior that must be designed around.

## Monitoring

Monitor GPU temperature and clock state every 10 seconds during active sessions:

```python
import subprocess, json

def get_gpu_state():
    result = subprocess.run([
        "nvidia-smi",
        "--query-gpu=temperature.gpu,clocks.current.graphics,power.draw",
        "--format=csv,noheader,nounits"
    ], capture_output=True, text=True)
    temp, clock, power = result.stdout.strip().split(", ")
    return {"temp_c": int(temp), "clock_mhz": int(clock), "power_w": float(power)}
```

## Adaptive Response

| Condition | Action |
|---|---|
| Temp > 83°C | Log warning; reduce complex-tier output cap by 200 tokens |
| Temp > 88°C | Downgrade complex → standard tier for current request |
| Temp > 92°C | Pause pipeline; wait for temp < 80°C before next request |
| Clock sustained < 1,800MHz | Log performance degradation; surface latency warning |

## Physical Mitigation

Ensure adequate case airflow and GPU cooler maintenance. A well-cooled 4090 sustains boost clocks significantly longer than one operating at thermal limits. This is outside software control but worth documenting as a deployment requirement.

---

# Hardware Strategy

## Reference Configuration: High-End Consumer

| Component | Hardware | Notes |
|---|---|---|
| Primary reasoning (32B) | RTX 4090 (24GB) | Q4_K_M; ~18–20GB VRAM |
| Executive Controller (7B) | CPU (llama.cpp) | Runs while 4090 is idle between requests |
| Reflection / self-eval (Phase 1–2) | 27B on 4090 | Same model, second pass |
| Reflection model (Phase 3+, 7B) | CPU or secondary GPU | llama.cpp; ~5s on CPU |
| Memory / Skill models (3B) | CPU | Parallel with retrieval; ~0.5s |
| ONNX cross-encoder | CPU (OpenVINO) or 4090 | < 0.3s with ONNX Runtime |
| Vector DB (Qdrant) | CPU + NVMe SSD | Embedded mode; fast mmap reads |
| Knowledge Graph (Kuzu) | CPU + NVMe SSD | Embedded; low memory overhead |
| Session State | CPU (SQLite) | Negligible resource cost |

**VRAM note:** Qwen3-32B at Q4_K_M requires ~18–20GB. This is tight on a 4090 (24GB). If supporting models need to share the GPU, use a 27B model instead (~14GB), freeing ~10GB for Executive Controller offload during classification.

## Reference Configuration: Mid-Range Consumer

| Component | Hardware | Notes |
|---|---|---|
| Primary reasoning (14B) | RTX 3080 (10GB) | Q4_K_M; quality tradeoff vs 27–32B |
| Supporting models (3B) | CPU | All CPU-only |
| Fallback | Cloud API | Complex tier only if latency unacceptable |

---

# Failure Modes and Fallbacks

| Failure | Detection | Response |
|---|---|---|
| Session state load fails | Exception catch | Create new session; log; continue |
| Executive Controller malformed output | JSON schema validation | Default to Standard tier; log |
| Memory retrieval timeout | Wall-clock > 1.0s | Inject nothing; notify reasoning model; log |
| No chunks meet dynamic threshold | Score check | Inject nothing; "no relevant history found" |
| Tool call timeout | Wall-clock > 2.0s | Cancel call; inject error block; log |
| Tool call error | Error response | Inject structured error block; reasoning model acknowledges gap |
| Planning model timeout | Wall-clock > 3.0s | Skip planning; downgrade to Standard tier |
| Reasoning model empty output | Length check | Retry once at lower temperature; if still empty, return error |
| Reflection revision budget exhausted | Wall-clock check | Return best draft + transparency note |
| Knowledge graph query fails | Exception catch | Proceed without graph context; log |
| Total latency exceeds tier budget | Wall-clock check | Skip reflection (first), then skip planning (second) |
| GPU temp > 92°C | nvidia-smi monitor | Pause pipeline until < 80°C; surface latency warning |
| Memory write queue overflow | Queue depth > 10 | Drop oldest queued write; log data loss event |

---

# Evaluation Framework

Evaluation is a Phase 1 deliverable. Define the metrics first; the test suite follows from them.

## Core Metrics

| Metric | Measurement Method |
|---|---|
| Retrieval precision@5 | Human-labeled relevance on 50 test queries; % of top-5 chunks rated relevant |
| Plan adherence rate | % of Complex-tier plan steps addressed in final response |
| Reflection false positive rate | % of FAIL verdicts on responses humans rate as acceptable |
| End-to-end latency p50/p95 | Instrumented wall-clock per tier across 100 test requests |
| Memory recall across sessions | % of key facts from session N correctly applied in session N+1 test |

## Minimum Test Suite (Build in Phase 1)

Twenty synthetic test cases covering:
- 5 Simple-tier requests (factual, no history dependency)
- 5 Standard-tier requests (multi-hop, requires prior context)
- 5 Complex-tier requests (multi-step planning required)
- 5 Edge cases (empty memory, tool failure, near-threshold retrieval scores)

Each test case specifies: input, expected tier classification, expected memory chunks retrieved, expected plan steps (complex only), and pass/fail criteria for the final response.

Run the test suite after every Phase boundary and after any change to the Executive Controller prompt, retrieval threshold, or output token caps.

---

# Implementation Phasing

Build in this order. Each phase is independently deployable and testable. Do not begin a new phase until the success criteria of the current phase are met.

## Phase 1: Critical Path + Observability

**Goal:** Working end-to-end pipeline with full instrumentation from day one.

Components:
1. Session State Manager (SQLite-backed; session_id, active_goal, turn_count)
2. Executive Controller (classification + tier routing; no goal-update logic yet)
3. Hybrid memory retrieval (vector + BM25; ONNX cross-encoder; dynamic thresholds)
4. Context assembly layer (token budget enforcement; graph-to-text compression)
5. Primary reasoning model integration (output caps enforced)
6. Structured logging with trace_id propagation
7. Baseline evaluation suite (20 test cases; latency instrumented)

Success criteria: End-to-end request completes. Latency is measured and baselined per tier. Retrieval precision@5 > 0.65 on test suite. All pipeline stages emit structured logs.

**Do not build reflection, planning, knowledge graph, or thermal monitoring until Phase 1 success criteria are met.**

## Phase 2: Quality Systems

Components:
1. Self-evaluation reflection (self-eval prompt on primary reasoning model; 2-cycle limit with revision_budget)
2. Planning system (Complex tier; ≤400-token plan cap; checkpoint flags)
3. Goal-update handling in Executive Controller + Session State Manager
4. Thermal monitoring (nvidia-smi polling; adaptive tier downgrade)

Success criteria: Complex queries produce measurably more complete responses vs Phase 1 baseline. Reflection false positive rate < 0.20. Latency budgets verified against targets at sustained load (10 consecutive complex requests).

## Phase 3: Memory Depth + Observability Upgrade

Components:
1. Knowledge Graph (Kuzu embedded; graph-to-text injection)
2. Async memory write pipeline (PII redaction; deduplication; contradiction detection)
3. Session expiry → episodic memory summarization
4. OpenTelemetry migration (spans replacing structured logs; Jaeger local collector)
5. Evaluate self-eval false negative rate → decide whether to graduate to 7B reflection model

Success criteria: System correctly recalls and applies user-specific context across sessions spanning multiple days. Memory recall test > 0.75. OTel traces available for all components.

## Phase 4: Robustness + Expert Networks

Components:
1. Full failure mode table implemented and tested
2. 7B reflection model (if Phase 3 evaluation warrants it)
3. Domain expert model routing (software engineering, security, DevOps, research)
4. Background consolidation workers (memory deduplication, graph validation, confidence decay)
5. User-facing memory controls (/memory clear, session modes)

---

# Key Design Principles

**Separation of concerns is non-negotiable.** The reasoning model must not manage memory, tools, planning, or orchestration. Mixing these responsibilities degrades output quality and makes debugging impossible.

**Latency is a first-class design constraint.** Every component has a time budget. Token output caps are the primary latency lever — enforce them before invoking the reasoning model, not as a post-hoc limit.

**Measure before you optimize.** Structured logging and the evaluation suite ship in Phase 1. Every subsequent decision — threshold tuning, reflection graduation, output cap adjustment — is made from real data, not intuition.

**Fail visibly, not silently.** Every failure mode has a defined fallback. The system never hallucinates memories, silently drops plan steps, or returns unverified contradicted facts as ground truth. Transparency notes surface uncertainty to the user rather than hiding it.

**Build the critical path first.** The skeleton is: Session State → Executive Controller → Memory Retrieval → Reasoning Model. This must work reliably and be fully instrumented before any quality or depth systems are added.

**Consumer hardware has physical limits.** Thermal throttling, VRAM pressure, and sustained load degradation are real operational constraints, not edge cases. Design around them from the start.

The system should behave less like a single chatbot and more like a distributed cognitive operating system — one where the plumbing is observable, debuggable, incrementally deployable, and honest about its own uncertainty.
