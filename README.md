# Local Assistant Harness

A local-first personal assistant with durable SQLite memory, hybrid FTS/vector retrieval, bounded
agent tasks, rolling session summaries, and a reviewable core digest. The runtime is single-user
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

Bounded agent tasks are disabled by default. Set `agent.enabled = true` in `config.toml`, restart
the service, and open the interactive agent shell:

```bash
nous shell
```

The shell accepts natural-language tasks one after another and renders plan progress, tool calls,
questions, overwrite approvals, and final results as they happen. Slash commands provide durable
task control:

```text
/tasks
/watch task_1234abcd
/cancel task_1234abcd
/help
/quit
```

For a single Codex-style run, or to reattach from another terminal:

```bash
nous run "Read notes/today.txt and write a summary to out.txt"
nous watch task_1234abcd
```

The original script-friendly commands continue to return JSON:

```bash
nous create "Read notes/today.txt and write a summary to out.txt"
nous list
nous status task_1234abcd
nous confirm task_1234abcd action_1234abcd
nous reply task_1234abcd "Use the shorter format"
nous cancel task_1234abcd
```

Pressing Ctrl-C during an interactive run offers to cancel or safely detach. Detaching never loses
progress: the task continues durably and can be resumed with `watch`. File contents are not printed
in tool activity or confirmation summaries. The equivalent module invocation remains available as
`python -m harness.cli.task`.

Tasks have snapshotted step, tool-call, failure, revision, and deadline budgets. They checkpoint
durably and resume after restart. `write_file` can create files under `[workspace].root`; overwriting
an existing file pauses for confirmation bound to that exact action and arguments. Absolute paths,
parent traversal, symlinks, file deletion, network access, and writes outside the workspace remain
denied.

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

Build an agent gate report from JSONL scenario measurements:

```bash
python -m harness.eval.agent_gates measurements.jsonl \
  --output data/phase3_agent_report.json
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
- `POST /task`; `GET /task/{id}`; `GET /tasks?status=`
- `POST /task/{id}/confirm`, `/reply`, `/cancel`
- `GET /health`
- `GET`, `POST`, `PATCH`, `DELETE /memory`
- `GET`, `PUT /core-memory`
- `GET /core-memory/pending`
- `POST /core-memory/approve`

All memory, event, session, task, plan, action, checkpoint, core, and job state lives in one SQLite
database. File tools are restricted to `[workspace].root`; the only side effect is a reversible
local `write_file`, and the harness has no network-enabled tools.
