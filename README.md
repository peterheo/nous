# Local Assistant Harness

A local-first personal assistant with durable SQLite memory, hybrid FTS/vector retrieval, bounded
read-only tools, rolling session summaries, and a reviewable core digest. The runtime is single-user
and uses existing llama.cpp servers for generation and embeddings.

## Requirements

- Python 3.12
- A llama.cpp build providing `llama-server`
- One generation GGUF and one embedding GGUF

Install the allowlisted Python dependencies in a virtual environment:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
```

## Start llama.cpp

Start the generation server on localhost:

```bash
llama-server \
  --model /path/to/generation-model.gguf \
  --host 127.0.0.1 \
  --port 11434 \
  --n-gpu-layers 999
```

Start a separate small CPU embedding server:

```bash
llama-server \
  --model /path/to/embedding-model.gguf \
  --host 127.0.0.1 \
  --port 11435 \
  --embedding \
  --pooling mean \
  --n-gpu-layers 0
```

The embedding model's output dimension must match `[embeddings].dimension` in `config.toml`.

## Run the service

```bash
uvicorn harness.api.app:app --host 127.0.0.1 --port 8321
```

The default configuration binds locally without authentication. If `[server].host` is changed from
`127.0.0.1`, set the environment variable named by `server.bearer_token_env` before startup:

```bash
export HARNESS_TOKEN='choose-a-local-secret'
```

Never put the token itself in `config.toml`.

## Use the CLIs

Interactive chat:

```bash
python -m harness.cli.chat
```

Memory and core-digest management:

```bash
python -m harness.cli.memory --help
python -m harness.cli.memory list
python -m harness.cli.memory search timezone
python -m harness.cli.memory core-pending
```

## Test

The default suite is fully offline and uses the deterministic fake LLM:

```bash
pytest -q
ruff check .
ruff format --check .
```

Run the optional live smoke against the configured llama.cpp servers:

```bash
pytest -q -m live
```

## Golden memory evaluation

Run the 50-fact deterministic retrieval golden set and write a JSON report:

```bash
python -m tests.golden.runner \
  --facts tests/golden/facts.jsonl \
  --report golden-report.json \
  --database golden.db
```

The generated database and report are local evaluation artifacts and should not be committed.

## HTTP surface

- `POST /chat`
- `GET /health`
- `GET`, `POST`, `PATCH`, `DELETE /memory`
- `GET`, `PUT /core-memory`
- `GET /core-memory/pending`
- `POST /core-memory/approve`

All memory, event, session, summary, core, and job state lives in one SQLite database. Read-only file
tools are restricted to `[workspace].root`; the harness has no network-enabled or side-effecting
tools.
