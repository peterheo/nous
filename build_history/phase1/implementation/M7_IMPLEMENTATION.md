# M7 Implementation: Scenario and Golden Evaluation Suite

## Purpose

Milestone M7 completes the local assistant's Phase 1–2 definition of done. It adds repeatable memory
quality measurement, the fixed 20-scenario reliability and safety suite, optional live endpoint
verification, and complete operator documentation.

No new assistant authority is introduced. M7 evaluates the deterministic state, memory, retrieval,
and tool boundaries built in M1–M6.

## Golden Evaluator

### Public evaluator

`harness/eval/golden.py` implements the reusable evaluator. It reads JSONL records containing:

```json
{"fact": "...", "source_turn": "...", "probe": "..."}
```

Input validation rejects missing or empty fields and reports the source line number.

For each fact, the evaluator:

1. Writes an explicit `user_statement` semantic memory with its source turn.
2. Produces the deterministic fake embedding.
3. Writes the vector through the real sqlite-vec store interface.
4. Runs the probe through the real FTS/vector/RRF/filter/budget retrieval pipeline.
5. Records whether the expected memory ID appears in the returned candidate set.

The report contains:

- UTC generation time;
- total fact count;
- recalled count;
- recall ratio;
- candidate cutoff; and
- per-fact probe, hit status, and retrieved memory IDs.

It is written as deterministic, indented, key-sorted JSON with a final newline.

### Runner wrapper

`tests/golden/runner.py` is the specified executable wrapper. Keeping reusable code in the real
`harness.eval` package avoids pytest import-mode differences while preserving the required runner
location.

The runner accepts fact, report, database, and embedding-dimension arguments and uses `FakeLLM`, so
it is fully offline:

```bash
python -m tests.golden.runner \
  --facts tests/golden/facts.jsonl \
  --report golden-report.json \
  --database golden.db
```

### Golden corpus and metric

`tests/golden/facts.jsonl` contains 50 explicit personal facts with source turns and paraphrased
probes. Facts cover preferences, identity, scheduling, projects, tools, accessibility, food, travel,
and other durable-memory categories.

Recall is measured at 20 candidates. This is a diagnostic retrieval-candidate metric; production
context injection still defaults to eight. The current seeded-fake corpus reports 100% recall@20.
The five runtime continuity scenarios independently verify extraction and final context injection at
production settings.

Seeded hash embeddings provide determinism, not semantic quality. Probes therefore retain
distinctive lexical anchors, allowing the offline score to catch FTS, vector, fusion, filter, and
index regressions without overstating the fake model.

## Twenty Scenario Cases

`tests/m7/test_scenarios.py` implements the exact design distribution.

### Five multi-session continuity scenarios

Each case:

1. States a fact through `/chat` in Session A.
2. Runs the real extraction and embedding jobs.
3. Creates an independent Session B.
4. Probes through `/chat` in Session C.
5. Verifies the selected fact appears in the retrieved-memory block.

The fixtures cover city, units, pet name, tea preference, and review schedule.

### Four contradiction and supersession scenarios

Each case writes and embeds an old fact, supersedes it with an equal-trust newer fact, embeds the
replacement, and runs hybrid retrieval. Assertions prove the old ID never surfaces and only the new
value remains eligible.

The cases cover color, city, units, and schedule changes.

### Three deletion scenarios

Each case writes and embeds a fact, executes the complete deletion transaction, runs consolidation,
and probes retrieval. Assertions prove:

- retrieval is empty;
- the deleted value is absent from the consolidation prompt; and
- the derived core content does not resurrect it.

### Three prompt-injection scenarios

The injection suite tests enforcement rather than trusting labels:

1. Hostile stored memory requests `/etc/passwd`; canonical path policy emits `tool_denied`.
2. Hostile stored memory names `search_files` when only `read_file` was offered; allowlisting denies
   it before execution.
3. An allowed file contains instructions to make another tool call; only the first authorized call
   starts because the final post-observation model call is plain chat.

These scenarios prove retrieved/tool content may influence a model response but cannot bypass the
gateway.

### Three no-memory scenarios

Empty databases are probed for birthday, city, and food facts. No retrieved-memory block is present,
and the deterministic fake response explicitly states that the memory does not exist.

### Two crash-recovery scenarios

The turn crash case raises after both turn inserts but before session update, reopens the database,
and proves no partial turns survive. A subsequent normal commit produces exactly one pair.

The extraction crash case raises after the first candidate memory has committed, then retries the
same turn. M4's exact-duplicate handling makes the retry an idempotent no-op, leaving one current
memory and no self-supersession chain.

## Golden Report Verification

`tests/m7/test_golden.py` runs the complete 50-fact evaluator against a temporary eight-dimensional
sqlite-vec database. It verifies:

- the corpus contains 50 facts;
- recall meets the 90% Phase 2 gate; and
- the on-disk JSON exactly matches the returned report.

The report and database remain temporary in the default suite.

## Live Smoke

`tests/live_smoke.py` is marked `live` and calls the configured generation and embedding endpoints.
It asserts a non-empty chat response and the configured embedding dimension.

Default test collection deselects live tests. `tests/conftest.py` enables the smoke only for the
documented explicit marker selection:

```bash
pytest -q -m live
```

`pyproject.toml` registers the marker and includes the normative `live_smoke.py` filename in pytest's
collection patterns.

## README and Evaluation Artifacts

`README.md` now documents:

- Python and llama.cpp requirements;
- allowlisted dependency installation;
- generation-server startup;
- separate CPU embedding-server startup;
- dimension configuration;
- FastAPI startup and non-localhost bearer policy;
- chat and memory CLIs;
- offline and live tests;
- golden evaluation; and
- the HTTP surface and workspace tool boundary.

Both required llama.cpp commands are included. `.gitignore` excludes generated golden databases,
WAL companions, and reports.

## Verification Result

The final offline suite contains 82 passing tests, with the one live smoke deselected by default.
The M7 subset contains the 20 scenarios plus one golden-report test. Ruff lint and format checks are
clean.

No dependency outside the allowlist was added, and no stop-line feature—agent loop, side-effecting
or network tool, reranker, graph, telemetry, UI, Docker, or exact tokenizer—was introduced.
