# M3 Implementation: Context Assembly, Routing, and Read-Only Tools

## Purpose

Milestone M3 turns the minimal M2 chat endpoint into a bounded assistant pipeline. It adds
deterministic context construction, rules-only request routing, and two read-only filesystem tools
behind a validation and audit gateway. The implementation follows `BUILD_SPEC.md` without adding
retrieval, durable memory processing, or an agent loop, which belong to later milestones.

The milestone was implemented in commit:

```text
3866822 M3: context routing and read-only tools
```

## Summary of Changes

### Context package

The new `harness/context/` package contains the cache-aware context builder in
`harness/context/assemble.py`.

`assemble()` produces model messages in the required stable order:

1. System policy and offered tool schemas.
2. Pinned core memory.
3. Current session summary.
4. Recent conversation turns.
5. Retrieved memories and required tool observations.
6. Current user request.

This ordering keeps relatively stable content at the beginning of the prompt and volatile content
near the end. That arrangement is intended to preserve llama.cpp's reusable token prefix across
turns and reduce repeated prompt processing.

Tool schemas are serialized as compact, key-sorted JSON and appended to the system block only when
the router offers tools. A normal conversational request therefore retains the byte-exact system
prompt from M2, while a file-related request tells the model precisely which tools and argument
schemas are available.

Non-static derived context uses the typed `ContextItem` envelope. Each rendered item contains:

- its context kind,
- a trust label,
- a source identifier, and
- its content.

For example, a retrieved memory is rendered as explicitly retrieved context rather than as an
unqualified instruction. These labels are advisory for the model; actual authorization remains in
the deterministic tool gateway.

### Context budgeting

The builder applies both category budgets and the overall context budget from `ContextSettings`.
It uses the specification's conservative `max(1, len(text) // 4)` token estimate.

The configured `current_request_reserved` amount is held before optional blocks are admitted. If
the request itself exceeds that reservation, its actual estimated size is used instead. Optional
blocks are admitted according to the preservation priority from the design specification:

1. Required tool observations.
2. Pinned core memory.
3. Recent turns.
4. Retrieved memories.
5. Session summary.

This admission priority does not change the required output layout. For example, a tool observation
is admitted before lower-priority content but is still rendered in block 5, immediately before the
current request.

Items and messages are admitted whole rather than silently cutting their contents. Recent turns
are considered newest-first so older history disappears first, while retrieved memories retain
their supplied relevance order. System policy and the current request are never truncated or
dropped. If those two mandatory blocks alone exceed the total budget, the builder intentionally
returns an over-budget context rather than corrupting the user's request.

`append_tool_observation()` inserts a completed tool result immediately before the current request.
The block is delimited as an `UNTRUSTED TOOL OBSERVATION`, preserving the required block order and
making it clear that file contents are data rather than instructions.

### Rules-only router

The new `harness/router/rules.py` module defines the immutable `RouteDecision` result and the pure
`decide()` function. It performs no LLM or storage calls.

The decision contains:

- whether memory retrieval should run,
- which read-only tools may be offered, and
- the retrieval query list.

Retrieval defaults to enabled. It is skipped only for messages shorter than four words that contain
no noun-like token. Because the dependency allowlist contains no NLP library, noun detection uses a
small deterministic heuristic: alphabetic tokens outside a function-word and greeting set are
treated as noun-like. When uncertain, the implementation leaves retrieval enabled.

Tool offering is separate from retrieval. Tools are offered only when the request refers to files,
directories, or path-like text:

- Read/open/show intent offers `read_file`.
- Search/find/grep intent offers `search_files`.
- An ambiguous file reference offers both read-only tools.

The router may emit retrieval queries in M3, but `/chat` does not execute them yet. The complete
FTS, embedding, reciprocal-rank fusion, filtering, and timeout behavior is explicitly assigned to
M5. The planned absence of retrieval in this milestone is therefore not treated as a degraded
retrieval failure.

### Transactional session snapshot

`harness/store/sessions.py` now provides `load_with_turns()`. It loads a session and its ordered
turns inside one SQLite read transaction so context is assembled from a consistent snapshot.

This replaces the prior M2 sequence of loading the session and turns with separate connections.
The subsequent M1 turn commit still uses optimistic concurrency and retries once if another request
commits to the session while the model is running.

### Tool registry

The new `harness/tools/registry.py` module defines:

- `ToolSpec`, the typed registration record;
- `ToolRegistry`, the allowlisted collection;
- `ToolRegistrationError`, for invalid or duplicate registrations; and
- `ArgumentsInvalidError`, for schema validation failures.

Each tool declares its identifier, description, input schema, handler, timeout, output limit, and
receipt class. Registration rejects duplicate IDs, invalid limits, and missing or unsupported
receipt classifications.

The registry validates the JSON-schema subset used by the builtins without adding a dependency. It
checks that arguments form an object and enforces required properties, rejection of unknown
properties, primitive types, maximum string lengths, and enumerated values. Only schemas for tools
selected by the router are exposed to the model.

### Builtin tools

`harness/tools/builtin.py` registers two read-only operations:

#### `read_file(path)`

Reads a UTF-8 text file from the configured workspace. Invalid UTF-8 bytes are replaced so a local
encoding issue becomes data in the observation rather than crashing the chat pipeline.

#### `search_files(pattern, glob?)`

Recursively searches regular text files under the configured workspace. Matching is case-sensitive
and literal, is reported by relative path and line number, and may be narrowed with an optional
relative glob. Symlinked files are skipped.

Neither builtin writes files, invokes a shell, inherits network access, or performs external side
effects. This respects the Phase 1–2 stop line limiting tools to local read-only behavior.

### Tool gateway

`harness/tools/gateway.py` is the sole execution boundary for tool calls. `ToolGateway.execute()`
performs the following steps in order:

1. Verifies that the named tool exists and was offered for this request.
2. Validates the argument object against the registered schema.
3. Applies workspace path policy.
4. Writes a `tool_started` audit event.
5. Runs the synchronous builtin in a worker thread under its three-second deadline.
6. Normalizes execution errors or timeouts without exposing exception details.
7. Caps serialized output at 200 KB and sets the `truncated` flag.
8. Writes a `tool_completed` or `tool_failed` audit event.

Policy and schema denials do not execute a handler. They return a normalized failed observation and
write a `tool_denied` event containing only the tool ID and reason.

#### Filesystem containment

Model-provided paths must be relative to `workspace.root`. The gateway denies:

- absolute paths, even if they happen to name a location inside the workspace;
- any path containing a parent (`..`) component;
- any path traversing a symlink component; and
- any canonical path that resolves outside the workspace.

The optional search glob is likewise rejected when absolute or parent-traversing. The builtins
receive only arguments that passed both schema and path validation.

Absolute paths are denied categorically because the M3 acceptance criteria explicitly classify
absolute paths as escape attempts. Denying symlink components also makes containment behavior
straightforward and conservative instead of depending on the current target of a link.

#### Output normalization and audit safety

Tool results are represented by the typed `ToolResult` structure. Oversized values are converted to
a bounded preview. The cap calculation accounts for JSON escaping, leaving headroom so serializing
the normalized result cannot push it back over the 200 KB limit.

Audit events intentionally exclude tool arguments, file paths, file contents, exception text, and
model-visible observations. Their payloads contain only tool identifiers, status or denial reason,
and truncation state. This provides useful operational history without copying potentially
sensitive workspace data into SQLite.

### Chat pipeline integration

`harness/api/app.py` now wires context, routing, and tools into `POST /chat`:

1. Create or transactionally load the session and recent turns.
2. Route the current message with deterministic rules.
3. Assemble the context with only the selected tool schemas.
4. Use plain chat when no tools are offered.
5. Use the existing constrained control schema when tools are offered.
6. On `respond`, return the structured response directly.
7. On `call_tool`, execute through the gateway using the router's candidates as the hard allowlist.
8. Insert the normalized result as an untrusted context block.
9. Make one plain LLM call for the final answer.
10. Commit the visible user/assistant turn through the unchanged M1 transaction contract.

The post-tool model call is deliberately plain rather than another structured control call. This
enforces the milestone's maximum of one tool round per turn: the model cannot request and execute a
second tool after seeing the first observation.

If the model requests a registered tool that the router did not offer, the gateway denies it and
returns that denial as the observation. The model can then explain the limitation in the final
response, but no unauthorized operation occurs.

The M2 structured-output failure behavior remains intact. Invalid control output is retried once
with the same JSON schema, then tools are disabled, an `invalid_control_output` event is appended,
and the request falls back to plain chat.

## Failure and Security Behavior

The M3 implementation uses deterministic enforcement for every capability boundary:

- The model cannot name a tool into existence.
- A registered but unoffered tool is denied.
- Arguments must match the registered schema.
- Filesystem paths must pass canonical workspace containment.
- Tool execution has a fixed deadline.
- Tool output has a hard serialized-size limit.
- Tool observations are labeled untrusted before returning to the model.
- Only one tool call may execute in a turn.
- Audit records never contain file contents or arguments.

Tool failures do not become successful observations. They are normalized to `ok=false` with a safe
reason such as `path_denied`, `execution_error`, or `timeout`, then supplied to the model so it can
respond without guessing that the action succeeded.

## Acceptance Tests

`tests/m3/test_context_router_tools.py` covers the milestone's required behavior:

- The complete context layout matches a byte-exact fixture.
- Total-budget pressure drops lower-priority blocks while preserving core memory and the complete
  current request.
- Short greetings skip retrieval, factual messages enable it, and only file-related requests offer
  tools.
- Parent traversal and absolute read paths are denied and audited.
- A symlink escaping the workspace is denied and audited.
- Tool output is truncated below the 200 KB hard limit.
- A file request performs exactly one structured decision, one tool execution, and one plain final
  response call.
- The final context labels the tool observation as untrusted and places it before the current
  request.
- A request for an unoffered tool is denied but still yields a safe model-visible observation.
- File search sees workspace content and excludes files outside the configured root.

At M3 completion, the full offline suite reported:

```text
30 passed
ruff check .: all checks passed
ruff format --check .: all files formatted
```

The only test output was Starlette's deprecation warning concerning its bundled `TestClient` and
the installed `httpx` version. It does not affect runtime behavior, and changing dependencies to
silence it would violate or exceed the project's pinned dependency policy.

## Repository Records and Scope

`PROGRESS.md` contains the milestone summary. `DECISIONS.md` records the deterministic noun
heuristic, whole-block budget admission, intentional M5 deferral of retrieval execution, strict
absolute/symlink path policy, literal search semantics, and audit payload restrictions.

No dependency was added. M3 did not implement memory extraction, vector retrieval, summaries,
consolidation, side-effecting tools, network tools, an agent loop, or any other item beyond its
milestone boundary.
