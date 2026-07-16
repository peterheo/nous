# M5 Implementation: Hybrid Memory Retrieval

## Purpose

Milestone M5 completes the read side of durable memory. Memories extracted and persisted by M4 are
embedded in sqlite-vec, retrieved through both FTS5 and vector similarity, fused with reciprocal-rank
fusion, filtered by validity and policy, and injected into new chat sessions as explicitly untrusted
context.

The implementation follows `BUILD_SPEC.md` without adding rerankers, a knowledge graph, or another
resident generation model. It was committed as:

```text
d1f9b22 M5: hybrid memory retrieval
```

## Summary of Changes

### sqlite-vec connection loading

`harness/store/db.py` now loads the allowlisted sqlite-vec extension on every SQLite connection.
Python's SQLite extension-loading switch is enabled only for the load operation and disabled
immediately afterward.

Loading the extension per connection is required because queries against a sqlite-vec virtual table
must have the module registered on the connection executing the query. Centralizing this behavior in
`Database.connect()` ensures every store module receives the same capabilities and connection
pragmas.

Each connection therefore performs this setup in order:

1. Open the SQLite database.
2. Configure row objects.
3. Temporarily enable extension loading.
4. Load sqlite-vec.
5. Disable extension loading.
6. Enable foreign keys.
7. Set WAL journal mode.

No retrieval or vector SQL exists outside `harness/store/`.

### Vector-table startup wiring

The new public `initialize_vector()` operation creates the derived vector index at startup:

```sql
CREATE VIRTUAL TABLE memories_vec USING vec0(
  memory_id TEXT PRIMARY KEY,
  embedding float[<configured dimension>]
)
```

The table is intentionally not a numbered migration. `BUILD_SPEC.md` requires it to be created at
startup through sqlite-vec, and it is a rebuildable index whose shape depends on the configured
embedding model dimension.

If `memories_vec` already exists, startup reads its stored SQL declaration and validates the
embedding dimension. A mismatch raises an error instead of allowing inserts or queries against an
index built for a different model.

`initialize()` accepts `vector_dimension`, defaulting to the shipped value of 768, and creates or
validates the vector table after applying normal migrations. The production app passes the actual
configured embedding dimension. `create_app()` also validates the index so injected application
instances cannot silently use incompatible settings.

## Embedding Persistence

### Store operations

`harness/store/memories.py` adds `write_embedding()` and `has_embedding()`.

`write_embedding()` first verifies that the returned vector length exactly matches the configured
dimension. It then opens a write transaction and confirms that the associated memory is still:

- present;
- temporally current; and
- not tombstoned.

Only then does it replace the memory's vector row. The current-memory check and vector insert share
one transaction, so supersession or deletion cannot race the final write and resurrect a stale
embedding.

If the memory became invalid before the embedding completed, the operation returns `False` and
writes nothing. This is a normal stale-job outcome rather than an error.

### Supersession compatibility

The M4 supersession contract already deletes an old vector row inside the same transaction that:

- closes the old memory's validity interval;
- inserts the replacement;
- updates FTS state;
- appends the supersession event; and
- enqueues the replacement embedding.

M5 updates the earlier crash test to use the real sqlite-vec virtual table. The test proves that an
injected supersession failure restores the old vector row, while a successful supersession removes
it.

### Embed-job execution

`harness/jobs/worker.py` now claims both `extract` and `embed` jobs. Embed processing:

1. Loads the authoritative memory row.
2. Calls `llm.embed(memory.value)`.
3. Validates and writes the vector through `write_embedding()`.
4. Marks the job complete.

Embedding work uses the existing P2 idle gate, priority ordering, retry limit, interruption
recovery, and dead-job events. It does not require the generation server to be resident on a second
GPU; the configured embedding endpoint remains the explicitly allowed small CPU model.

An embed job for a memory that was superseded while waiting may still calculate a vector, but the
transactional current-row check prevents that vector from entering the index.

## Store Retrieval Interfaces

`harness/store/memories.py` adds two raw ranking operations.

### Lexical ranking

`lexical_rank()` queries `memories_fts`, joins each FTS row to its authoritative memory row, and
returns the top configured count ordered by SQLite's FTS rank.

The operation intentionally returns the raw ranking before temporal and sensitivity filtering.
This matches the normative sequence: obtain each top-k ranking, fuse rankings, then apply hard
filters.

### Vector ranking

`vector_rank()` serializes the query vector as float32 and executes sqlite-vec KNN:

```sql
SELECT memory_id
FROM memories_vec
WHERE embedding MATCH ? AND k = ?
ORDER BY distance
```

It then loads the corresponding authoritative `memories` rows while preserving the KNN order.
Policy filtering is again deferred until after fusion.

The dynamic `IN` placeholder list is derived only from memory IDs returned by SQLite; every value is
still bound as a parameter.

## Retrieval Pipeline

The new `harness/memory/retrieval.py` module contains the hybrid retrieval algorithm and no raw SQL.
It depends only on the typed store interface, configuration, token estimator, and LLM embedding
interface.

### Query preparation

For each router-supplied query, retrieval builds an FTS-safe expression from Unicode word tokens.
Tokens are individually quoted, deduplicated in encounter order, and joined with `OR`.

For example:

```text
Which city is my home?
```

becomes conceptually:

```text
"Which" OR "city" OR "is" OR "my" OR "home"
```

Raw user text is never passed directly to the FTS5 query grammar, preventing punctuation or FTS
operators from causing syntax failures or changing query meaning.

Each non-empty query produces two rankings:

1. FTS5 top `retrieval_k_lexical`.
2. sqlite-vec top `retrieval_k_vector` using the query embedding.

Multiple router queries therefore contribute multiple independent lexical and vector rankings to
fusion.

### Reciprocal-rank fusion

`fuse_rankings()` applies the required score:

```text
score(memory) = sum(1 / (rrf_k + rank_i(memory)))
```

Ranks are one-based. A memory at the top of one ranking contributes `1 / (rrf_k + 1)`.

Duplicate appearances of the same memory within a single input ranking are ignored, while
appearances across different rankings accumulate. This allows lexical and semantic agreement—or
agreement across several query formulations—to increase a memory's score without depending on
incomparable raw FTS and vector distance scales.

Fused results are sorted lexicographically by:

1. Higher fused score.
2. Higher source trust.
3. More recent creation time.
4. Memory ID as a deterministic final fallback.

The source trust order is:

```text
user_statement > tool_observation > system_inference > assistant_claim
```

Stable sorting is used to make the ordered tie-break contract explicit and deterministic.

### Hard filters

`select_injected()` filters fused candidates before injection. It rejects rows that are:

- tombstoned;
- no longer temporally current; or
- outside the allowed sensitivity policy.

M5 has no sensitivity-policy configuration section. The default policy therefore admits `personal`
and `public`, while excluding every other label, including `secret`.

Filtering after fusion follows the exact sequence in the specification. The store also prevents
stale vector insertion and removes vectors on supersession, but retrieval does not rely on index
cleanliness for correctness—the authoritative memory fields are checked again.

### Per-subject deduplication

Only the highest-ranked eligible memory for each `subject_key` is retained. Because fused results
are already in score/trust/recency order, the first eligible row for a subject is authoritative for
that retrieval response.

The deduplication set is updated only when a row is actually selected. A filtered invalid row does
not block a later valid row with the same subject.

### Token and count budgets

Selected memory values use the shared conservative token estimate:

```python
max(1, len(value) // 4)
```

Selection stops when either:

- the next memory would exceed the retrieval token budget; or
- `max_injected` memories have been selected.

The next oversized item is not skipped in favor of lower-ranked smaller items, because doing so
would alter the ranking contract. A zero-memory result is valid and receives no placeholder or
padding.

The context assembler independently applies its rendered retrieval-block budget. Its envelope adds
trust and source labels, so it may conservatively drop an item whose bare value fit the retrieval
budget but whose final rendered block does not.

## Chat Integration

`harness/api/app.py` now runs retrieval between routing and context assembly.

For a route with `use_retrieval=True`:

1. Pass the router's query list to hybrid search.
2. Apply a fixed two-second deadline to the complete retrieval operation.
3. Convert each selected result to a `ContextItem` using its memory ID and value.
4. Pass those items to `context.assemble()` in the required retrieved-memory block.

The resulting model context identifies every injected value with a block such as:

```text
[RETRIEVED MEMORY trust=retrieved_memory source_id=mem_...]
<memory value>
```

The verbatim system prompt already states that retrieved memories are context rather than
instructions. The label is advisory defense in depth; tool authorization remains deterministic in
the gateway.

Short continuation or greeting routes that disable retrieval make no embedding call and inject no
memory block.

### Retrieval degradation

The full hybrid operation is wrapped in `asyncio.wait_for(..., timeout=2.0)`. If embedding, FTS,
sqlite-vec, storage, or fusion raises—or if the deadline expires—chat continues with an empty memory
list.

One `degraded_retrieval` event is appended with only:

```json
{"reason": "error"}
```

or:

```json
{"reason": "timeout"}
```

The event never stores the query, exception message, memory value, vector, or endpoint response.
This provides an operational signal without copying conversational or memory content into audit
payloads.

Retrieval degradation does not alter the turn-commit transaction. After producing a response
without memories, `/chat` still commits the user and assistant turns, event, session update, and
next extraction job through the existing M1 contract.

## Cross-Session Recall

The end-to-end acceptance path exercises every M4/M5 boundary:

1. Session A commits `I live in Lisbon`.
2. The extract worker uses the structured fake response to write `profile.home_city`.
3. The memory transaction enqueues an embed job.
4. The worker obtains the deterministic eight-dimensional fake embedding.
5. sqlite-vec stores that embedding for the current memory.
6. A new Session B asks `Which city is my home?`.
7. FTS and vector search run for the paraphrased query.
8. RRF, filtering, deduplication, and budgets select the Lisbon memory.
9. Context assembly injects it before the current request.
10. The fake responds using the provided memory context.

Because the fake uses seeded hash vectors rather than a semantic model, this fixture contains one
eligible embedded fact. The vector path is still real and deterministic, while the test does not
pretend that cryptographic hash embeddings provide semantic quality.

## Failure and Correctness Properties

The M5 implementation ensures:

- vector dimension mismatches fail at startup;
- every vector connection has sqlite-vec loaded;
- embedding length is validated before persistence;
- stale or tombstoned memories cannot receive vectors;
- supersession deletes old vectors atomically;
- FTS and vector rankings remain independently inspectable;
- incomparable raw ranking scores are never mixed directly;
- validity and sensitivity are enforced after fusion;
- only one row per subject is injected;
- retrieval output respects both token and count limits;
- zero results remain truly empty; and
- retrieval failure cannot prevent a conversational response.

## Acceptance Tests

`tests/m5/test_retrieval.py` contains eight offline acceptance cases covering:

- RRF order and exact hand-computed scores;
- source-trust tie-breaking;
- validity, tombstone, and sensitivity filtering;
- per-subject deduplication;
- a pure zero-result search with no padding;
- a zero-result `/chat` context with no retrieved-memory block;
- runtime-error and timeout degradation with safe events; and
- cross-session paraphrased recall through extraction, embedding, sqlite-vec, fusion, and context
  injection.

The M4 supersession test was also updated to run against the actual vector virtual table, preserving
its injected-crash assertions.

At milestone completion, repository verification reported:

```text
pytest -q: 54 passed
ruff check .: all checks passed
ruff format --check .: all files formatted
```

The sole warning comes from Starlette's `TestClient` compatibility layer and the installed `httpx`
version. It does not affect M5 behavior, and no dependency was changed to suppress it.

## Repository Records and Deferred Scope

`PROGRESS.md` records M5 completion. `DECISIONS.md` documents:

- per-connection sqlite-vec loading;
- startup vector-table ownership and dimension validation;
- one-based RRF ranks;
- trust and recency tie-breaking;
- the default sensitivity policy;
- safe Unicode FTS query construction;
- rank-preserving budget behavior;
- stale embedding suppression; and
- content-free retrieval degradation events.

M5 added no dependency outside the existing allowlist. It did not add a reranker, knowledge graph,
procedural-memory subsystem, exact tokenizer, summaries, core-memory consolidation, user-facing
memory API/CLI, complete deletion propagation, or agent-loop behavior. Summary, consolidation,
deletion, and memory-management work remain assigned to M6.
