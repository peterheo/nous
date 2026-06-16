# Cognitive Agent Harness - Phase 1 Implementation Plan

## Stack Decisions
- **Language:** Python 3.11+
- **Primary model:** Qwen3.6-27B Q4_K_M (~14GB VRAM on RTX 4090)
- **Executive:** Qwen3-8B-Instruct Q4_K_M (CPU via llama.cpp)
- **Skill classifier:** Qwen3-3B-Instruct Q4_K_M (CPU)
- **Inference:** `llama-cpp-python` for GGUF models
- **Vector DB:** Qdrant embedded mode
- **BM25:** SQLite FTS5
- **Reranker:** ONNX Runtime GPU + `ms-marco-MiniLM-L-6-v2`
- **Embeddings:** `nomic-ai/nomic-embed-text-v1.5` via sentence-transformers
- **PII:** Microsoft Presidio
- **Interface:** CLI-first (rich-based TUI)

## Project Structure
```
nous/
├── pyproject.toml
├── config.yaml
├── src/
│   ├── __init__.py
│   ├── config.py              # Load config.yaml, resolve env vars
│   ├── pipeline.py            # Main orchestrator (request lifecycle)
│   ├── cli/
│   │   ├── __init__.py
│   │   └── main.py            # CLI entry point (rich TUI)
│   ├── session/
│   │   ├── __init__.py
│   │   ├── manager.py         # Session CRUD, goal tracking, turn history
│   │   └── models.py          # Pydantic session state schema
│   ├── executive/
│   │   ├── __init__.py
│   │   ├── controller.py      # 7B classification + tier routing
│   │   └── prompts.py         # Classification prompt templates
│   ├── memory/
│   │   ├── __init__.py
│   │   ├── retriever.py       # Hybrid search orchestrator
│   │   ├── writer.py          # Async memory write pipeline
│   │   ├── store.py           # Qdrant + SQLite integration
│   │   ├── embedding.py       # Embedding model wrapper
│   │   └── reranker.py        # ONNX cross-encoder wrapper
│   ├── reasoning/
│   │   ├── __init__.py
│   │   ├── model.py           # 27B primary reasoning wrapper
│   │   └── context.py         # Context assembly + token budget
│   ├── reflection/
│   │   ├── __init__.py
│   │   ├── evaluator.py       # Self-eval (Phase 2)
│   │   └── prompts.py
│   ├── planning/
│   │   ├── __init__.py
│   │   ├── planner.py         # Complex-tier planning (Phase 2)
│   │   └── prompts.py
│   ├── skills/
│   │   ├── __init__.py
│   │   ├── classifier.py      # 3B skill classification
│   │   └── taxonomy.py        # Skill domain definitions
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── registry.py        # Tool registry
│   │   └── router.py          # Tool execution + timeout
│   ├── graph/
│   │   ├── __init__.py
│   │   ├── store.py           # Knowledge graph (Phase 3)
│   │   └── compressor.py      # Graph-to-text (Phase 3)
│   ├── observability/
│   │   ├── __init__.py
│   │   ├── tracer.py          # trace_id, structured JSON logs
│   │   └── metrics.py         # Latency, precision, pass rates
│   ├── security/
│   │   ├── __init__.py
│   │   └── pii.py             # PII redaction
│   └── thermal/
│       ├── __init__.py
│       └── monitor.py         # GPU temp + adaptive response
├── tests/
│   ├── conftest.py
│   ├── test_pipeline.py
│   ├── test_executive.py
│   ├── test_retrieval.py
│   ├── test_context.py
│   ├── test_session.py
│   └── fixtures/
│       └── test_cases.json    # 20 synthetic test cases
├── eval/
│   └── runner.py              # Evaluation suite
├── data/                      # Runtime data (gitignored)
├── logs/                      # Structured logs (gitignored)
└── models/                    # Model download scripts
```

## Implementation Order

### 1. Foundation
**Files:** `pyproject.toml`, `config.yaml`, `src/config.py`, all `__init__.py`

`src/config.py` — Load YAML, resolve `${MODEL_DIR}` env var, validate required paths exist.
Expose as singleton `get_config()`.

### 2. Observability (Phase 1 requirement)
**Files:** `src/observability/tracer.py`, `src/observability/metrics.py`

`tracer.py`:
- `TraceContext` class: generates `trace_id`, propagates through pipeline stages
- `StageTimer` context manager: measures latency per stage, emits structured JSON log
- Log format: `{"trace_id": "...", "session_id": "...", "stage": "...", "tier": "...", "latency_ms": N, ...}`

`metrics.py`:
- In-memory metrics collector: latency p50/p95 per tier, retrieval precision, reflection rates
- `report()` method outputs summary table

### 3. Session State Manager
**Files:** `src/session/models.py`, `src/session/manager.py`

`models.py` — Pydantic models:
```python
class TurnHistory(BaseModel):
    turn: int
    summary: str
    tier: str

class SessionState(BaseModel):
    session_id: str
    active_goal: str
    turn_count: int
    context_window_boundary: int
    turn_history: list[TurnHistory]
    session_start: datetime
    last_active: datetime
```

`manager.py` — SQLite-backed:
- `create_session()` → new session_id, initial state
- `get_session(session_id)` → load state, 404 if expired
- `update_session()` → async write after response
- `expire_sessions()` → summarize + delete after 24h inactivity

SQLite schema:
```sql
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    state JSON NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_sessions_updated ON sessions(updated_at);
```

### 4. Executive Controller
**Files:** `src/executive/prompts.py`, `src/executive/controller.py`

`prompts.py` — Classification system prompt that outputs JSON:
```json
{
  "tier": "simple|standard|complex",
  "task_type": "...",
  "required_skill_domains": ["..."],
  "memory_query": "...",
  "tool_hints": [],
  "goal_update": null,
  "reasoning": "..."
}
```

`controller.py`:
- Load 7B GGUF via `llama-cpp-python`
- `classify(user_message: str, session_state: SessionState) -> ClassificationResult`
- JSON schema validation on output; fallback to Standard tier on parse failure
- Enforce 150-token output cap, 1.5s timeout

### 5. Memory Retrieval
**Files:** `src/memory/embedding.py`, `src/memory/store.py`, `src/memory/reranker.py`, `src/memory/retriever.py`

`embedding.py`:
- Wrap `sentence-transformers` with nomic-embed-text
- `encode(texts: list[str]) -> np.ndarray`

`store.py`:
- Qdrant embedded: two collections (`episodic`, `semantic`), 768-dim vectors
- SQLite FTS5: `memory_fts` virtual table for BM25
- `add_episodic()`, `add_semantic()`, `search_vector()`, `search_bm25()`

`reranker.py`:
- ONNX Runtime with `CUDAExecutionProvider`
- `rerank(query: str, documents: list[str]) -> list[float]`

`retriever.py` — Hybrid search orchestrator:
1. Vector search top-20 from Qdrant
2. BM25 search top-20 from SQLite FTS5
3. RRF fusion: `score = 1/(k+rank_vec) + 1/(k+rank_bm25)`, k=60
4. ONNX cross-encoder rerank fused results
5. Apply tier-specific threshold (simple: 0.75, standard: 0.60, complex: 0.50)
6. Return top-5 that pass threshold
7. If budget exceeded, drop by hybrid truncation score

### 6. Context Assembly
**Files:** `src/reasoning/context.py`

- Compose working memory from components: system prompt, session, task, plan, memories, graph, tool results, user message
- Token counting via `tiktoken`
- Enforce per-slot budgets + 6,000 hard ceiling
- If over budget: truncate memories by hybrid score (lowest first), never truncate plan or system prompt
- Graph-to-text compression (≤10 edges): `[GRAPH] User→prefers→Python(0.9); ...`
- Return formatted context package string + metadata

### 7. Primary Reasoning Model
**Files:** `src/reasoning/model.py`

- Load Qwen3.6-27B GGUF via `llama-cpp-python` with GPU offload
- `generate(context: str, max_tokens: int, temperature: float) -> str`
- Enforce output cap before invocation (pass `max_tokens` to llama.cpp)
- KV cache warmup: prefill system prompt + preamble speculatively
- Handle empty output: retry once at lower temperature

### 8. Pipeline Orchestrator
**Files:** `src/pipeline.py`

Wires the full request lifecycle:
```
1. Session State Manager → load session
2. Executive Controller → classify, get tier/memory_query/tool_hints
3. PARALLEL: Memory retrieval + Skill classification + Tool pre-calls
4. Context Assembly → compose working memory
5. (Complex tier) Planning → structured plan
6. Primary Reasoning → draft response
7. Reflection → self-eval, up to 2 revision cycles (Phase 2)
8. Return response
9. ASYNC: Memory write + session state update
```

Key design:
- `async def process_request(user_message: str, session_id: str) -> PipelineResult`
- Each stage wrapped in `StageTimer` for observability
- Wall-clock latency tracking per tier
- Failure mode handling per spec (fallbacks, never silent failures)

### 9. CLI Interface
**Files:** `src/cli/main.py`

- Rich-based TUI with session management
- Commands: `/new` (new session), `/memory clear`, `/status` (latency stats)
- Display tier classification, latency breakdown per request
- Transparency notes when reflection fails

### 10. Evaluation Suite
**Files:** `tests/fixtures/test_cases.json`, `eval/runner.py`

20 test cases:
- 5 Simple (factual, no history)
- 5 Standard (multi-hop, prior context)
- 5 Complex (multi-step planning)
- 5 Edge cases (empty memory, tool failure, near-threshold scores)

Each test: input, expected tier, expected chunks, expected plan steps, pass/fail criteria.

`eval/runner.py`:
- Run all tests through pipeline
- Measure: latency p50/p95 per tier, retrieval precision@5, plan adherence, reflection pass rate
- Output structured report

## Key Implementation Details

### llama.cpp Integration
```python
from llama_cpp import Llama

llm = Llama(
    model_path=model_path,
    n_gpu_layers=-1,        # Full GPU offload for reasoning
    n_ctx=8192,
    n_threads=8,
    verbose=False,
)

# Generation with token cap
output = llm(
    prompt=context,
    max_tokens=max_tokens,
    temperature=0.7,
    stop=["\n[ASSISTANT]"],
)
```

### RRF Fusion Formula
```python
def rrf_fuse(vec_ranks: dict[str, int], bm25_ranks: dict[str, int], k=60):
    all_ids = set(vec_ranks) | set(bm25_ranks)
    scores = {}
    for doc_id in all_ids:
        score = 0
        if doc_id in vec_ranks:
            score += 1 / (k + vec_ranks[doc_id])
        if doc_id in bm25_ranks:
            score += 1 / (k + bm25_ranks[doc_id])
        scores[doc_id] = score
    return scores
```

### Hybrid Truncation Score
```python
def hybrid_score(chunk, query_embedding, goal_embedding, config):
    ce_score = cross_encoder_score(chunk, query)
    recency = exp(-days_since / config.recency_decay_days)
    goal_rel = cosine(chunk_embedding, goal_embedding)
    return (config.alpha * ce_score +
            config.beta * recency +
            config.gamma * goal_rel)
```

### Context Package Template
```
[SYSTEM]
You are a reasoning agent... Your response must not exceed {cap} tokens.

[SESSION]
Goal: {active_goal}
Turn: {turn_count}

[CONTEXT PACKAGE]
Task: {task}
Tier: {tier}
Plan: {plan_json}
Graph: {graph_text}
Memories:
  [1] {chunk_1}
  [2] {chunk_2}
Tool Results: {tool_blocks}
Skills: {skills}

[USER MESSAGE]
{user_request}
```

## Phase 1 Success Criteria Checklist
- [ ] End-to-end request completes for all three tiers
- [ ] Latency measured and baselined per tier (p50/p95)
- [ ] Retrieval precision@5 > 0.65 on test suite
- [ ] All pipeline stages emit structured JSON logs with trace_id
- [ ] 20 test cases pass with defined criteria
- [ ] Failure modes handled gracefully (no crashes on malformed input)
- [ ] Session state persists across turns
- [ ] Token output caps enforced per tier
