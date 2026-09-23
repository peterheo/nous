# CLAUDE.md — `tests/unit/`

Deterministic components with no I/O: context assembly, routing rules, tool
registration policy, the secret detector, the observation normalizer, the
receipt envelope, and the model boundary. A guarantee is stated *once* here so
higher layers need not restate it.

## Invariants

1. **Context: system policy and the complete current request are never
   truncated.** Everything else drops in a fixed preservation order —
   observations, core, recent turns, retrieval, summary.
2. **Context: exactly one system message, at index 0.** Chat templates silently
   drop later system messages.
3. **Context: every injected item carries source, authority, and provenance.**
4. **Context: the stable prefix is byte-identical across neighboring turns when
   the stable state has not changed.** Per-turn content never rides in the
   system message.
5. **Context: if no tools are available this turn, the prompt does not imply
   any are.**
6. **Router: it decides retrieval and read-only builtins from text alone.** It
   never calls a model, and no phrasing adds a tool to its candidate set.
7. **Registry: an unsafe combination cannot be registered at all** — reserved
   namespaces, disclosure completeness, host allowlisting, fire-and-forget
   confirmation, parallel-safety grants, the memory-distillation allowlist.
   Phase 9 argument shapes: every parameter bound by an exact value, closed
   enum, or bounded range; matching total and type-strict.
8. **Secrets: `check` names the pattern, never the value.**
9. **Model boundary: structured output comes from `response_format
   json_schema` with a strict schema.** JSON is never parsed out of free text.
   Decisions decode greedily. Truncation is distinguishable from malformation.
   Every schema the harness sends uses only keywords in the live-sweep
   allowlist in `harness/llm/schemas.py`; widening it is a live-sweep act.
10. **Receipts: the envelope's six keys are always present**, `ok` is the only
    authority on success, `truncated` is orthogonal to failure, and
    `reconciliation` is `null` wherever no verifier ran. One reader must reach
    the tool payload and the evidence in both receipt generations.
11. **Observations: the cap bounds size without destroying shape.** An
    over-limit body sheds whole results — survivors unaltered, loss stated as
    `items_omitted` — falling back to a text preview only when no single item
    fits. Either way the result is under the limit and marked truncated.
    Redaction runs first, so the density cutoff counts hits in results the cap
    is about to drop.
12. **Answer claims cite a receipt value, never prose.** Only numbers,
    booleans, and timestamps are citable; a string only when it parses as a
    timestamp. Claims are checked against the *value*, and two integers are
    compared as integers. The proposal schema has no free-text field.
13. **A tool failure names what the caller can change.** Input faults return
    `invalid_input:<reason>` from the closed `registry.TOOL_INPUT_REASONS`;
    everything unclassified stays `execution_error`. Both halves are the
    invariant: name the fault, never with arbitrary text.
14. **A workspace read is requestable and resumable, and a file can be found by
    name.** A window states `total_lines` and, while more remains,
    `next_start_line`. `search_files` without a pattern answers "where is X".
15. **A formatting marker never reaches the speech engine, and no word is lost
    removing it.** `to_speech` removes emphasis, headings, bullets, fences,
    code spans, link syntax, and table scaffolding, and nothing else. An
    unbalanced marker is still a marker.
16. **CLI colour has one source**: every rendered colour resolves through a
    `Theme` token, the legacy palette aliases are exact synonyms of tokens,
    and a startup tip never names a command that does not exist — and the
    shell's verbosity modes hide rendering, never information: a suppressed
    action is counted and reported, and a confirmation gate is never
    suppressed.

## What to test

Table-driven wherever the input is data: router cases, registration
rejections, receipt shapes, model-boundary rejections.

The **secret detector needs both halves** — true positives across the
credential families, false positives across ordinary technical text (UUIDs,
URLs, hashes, JSON, tracebacks, paths). One representative case per family per
side; recorded blind spots asserted.

The **registry is security-critical**: §11's 1 happy : 5–10 denial ratio
applies here, not to the router or the receipt envelope.

The model boundary is tested by asserting the *wire payload* against a fake
transport, and by proving `harness/llm/fake.py` can force every branch the
agent loop must survive.

## What not to test

- FastAPI, pydantic, or `re`.
- Whether the model is smart. Only the boundary contract.
- Exact prompt wording, beyond the labels and fences an invariant names.
- Every budget permutation. One test per preservation-order claim.
- A separate case per secret regex when the family behaves identically.
- The gateway's execution decisions — registration policy is here, execution
  is `integration/`.

## Budget

**~120 test functions, measured per file:** answer claims 6, context 21,
decision instruction 1, edit_file 13, grants 1, model interface 12,
observation 5, policy (registry) 18, provision 2, receipts 4, router 6,
secrets 10, speech text 5, temporal 3, tool failures 4, voice bridges 3,
workspace tools 6, cli console 9.

Policy raised 16 -> 18 (2026-09-22/23): the reminder and write_file
goal-text gates are pure text-offer policy with no adversarial channel, and
`test_policy.py` already owns what a registered tool is offered for.

Fake only the network (a recording `httpx` transport) and the model. The
context assembler, router, and registry all run for real.
