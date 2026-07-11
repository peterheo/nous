# HTTP API Implementation Plan

## Decisions
- **Framework:** FastAPI + uvicorn (add as deps; auto OpenAPI docs, Pydantic integration)
- **API:** OpenAI-compatible (`/v1/chat/completions`, `/v1/models`)
- **Sessions:** `X-Session-Id` header (client sends, server returns in response)
- **Modes:** JSON + SSE streaming (`stream: true` in request body)
- **CLI:** Drop REPL; `cogagent` becomes `cogagent server` entry point only

## API Surface

### `POST /v1/chat/completions`
**Request body** (OpenAI-compatible):
```json
{
  "model": "cognitive-agent",
  "messages": [
    {"role": "user", "content": "What is the capital of France?"}
  ],
  "stream": false,
  "temperature": 0.7,
  "max_tokens": 800
}
```

**Header:** `X-Session-Id: sess_20260422_a3f9` (optional; omitted = new session)

**JSON Response:**
```json
{
  "id": "chatcmpl-tr_abc123",
  "object": "chat.completion",
  "created": 1713781653,
  "model": "cognitive-agent",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "Paris"
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 450,
    "completion_tokens": 12,
    "total_tokens": 462
  },
  "metadata": {
    "tier": "simple",
    "latency_ms": 3200,
    "memories_injected": 0,
    "trace_id": "tr_abc123"
  }
}
```

**SSE Response** (`stream: true`):
```
data: {"id":"chatcmpl-tr_abc","object":"chat.completion.chunk","choices":[{"delta":{"role":"assistant"},"finish_reason":null}]}

data: {"id":"chatcmpl-tr_abc","object":"chat.completion.chunk","choices":[{"delta":{"content":"Paris"},"finish_reason":null}]}

data: {"id":"chatcmpl-tr_abc","object":"chat.completion.chunk","choices":[{"delta":{},"finish_reason":"stop"}]}

data: [DONE]
```

### `GET /v1/models`
```json
{
  "object": "list",
  "data": [
    {
      "id": "cognitive-agent",
      "object": "model",
      "owned_by": "local",
      "metadata": {
        "reasoning_model": "Qwen3.6-27B-Q4_K_M",
        "executive_model": "Qwen3-8B-Instruct-Q4_K_M"
      }
    }
  ]
}
```

### `GET /health`
```json
{"status": "ok", "models_loaded": true, "uptime_sec": 3600}
```

### `GET /metrics`
Returns metrics report from `observability.metrics`.

## File Changes

### New Files
| File | Purpose |
|---|---|
| `src/server/__init__.py` | Package |
| `src/server/app.py` | FastAPI app, routes, lifecycle |
| `src/server/schemas.py` | Pydantic request/response models |
| `src/server/streaming.py` | SSE generator wrapper |
| `tests/test_api.py` | API endpoint tests |

### Modified Files
| File | Change |
|---|---|
| `pyproject.toml` | Add `fastapi`, `uvicorn` deps; change entry point to `src.server.app:start_server` |
| `src/cli/main.py` | Replace REPL with `uvicorn.run()` bootstrap |
| `src/pipeline.py` | Add `process_stream()` async generator method for SSE token streaming |

### Deleted Files
| File | Reason |
|---|---|
| `src/cli/main.py` REPL | Replaced by HTTP server |

## Pipeline Streaming

The current `pipeline.process()` returns the full response at once. For SSE streaming we need `pipeline.process_stream()` that yields tokens as the reasoning model generates them. This requires:

1. `src/reasoning/model.py` — `generate_stream()` method that yields tokens from llama.cpp's streaming callback
2. `src/pipeline.py` — `process_stream()` that runs steps 1-4 (session, executive, retrieval, context) normally, then streams step 5 (reasoning), then wraps up steps 6-7 (session update, memory write) after stream completes
3. `src/server/streaming.py` — Converts raw token chunks to OpenAI SSE format

The non-streaming path stays unchanged for simple JSON responses.

## Server Lifecycle

```
cogagent server --host 0.0.0.0 --port 8000
    │
    ├── Load models (executive 7B, reasoning 27B, embedding)
    ├── Initialize Qdrant + SQLite stores
    ├── Start thermal monitor thread
    └── Start uvicorn on asyncio event loop
```

Graceful shutdown: drain in-flight requests, flush memory write queue, close model handles.

## Config Additions (config.yaml)
```yaml
server:
  host: "0.0.0.0"
  port: 8000
  workers: 1          # Single worker (GPU models aren't multi-process safe)
  timeout_keep_alive: 30
```

## Dependency Changes (pyproject.toml)
```diff
+   "fastapi>=0.110.0",
+   "uvicorn[standard]>=0.30.0",
```

Remove `rich` from main deps (move to dev-only since CLI REPL is dropped).

## Implementation Order
1. Add `fastapi` + `uvicorn` to `pyproject.toml`
2. Create `src/server/schemas.py` — Pydantic models matching OpenAI format
3. Create `src/server/streaming.py` — SSE helper
4. Add `generate_stream()` to `src/reasoning/model.py`
5. Add `process_stream()` to `src/pipeline.py`
6. Create `src/server/app.py` — FastAPI app with routes
7. Replace `src/cli/main.py` with server bootstrap
8. Add server config to `config.yaml`
9. Write `tests/test_api.py`
10. Run tests, verify with `curl`
