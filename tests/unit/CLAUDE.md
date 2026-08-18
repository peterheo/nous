# CLAUDE.md — `tests/unit/`

Deterministic components with no I/O: context assembly, routing rules, tool
registration policy, the secret detector, the observation normalizer, the
receipt envelope, and the model boundary. Fast, numerous, and the place where a
guarantee is stated *once* so higher layers do not have to restate it.

## Invariants

1. **Context: system policy and the complete current request are never
   truncated.** Everything else drops in a fixed preservation order —
   observations, core, recent turns, retrieval, summary.
2. **Context: exactly one system message, at index 0.** Chat templates
   silently drop later system messages; the deployed Qwen3.6 template renders
   only the first two, which once made every retrieved memory invisible.
3. **Context: every injected item carries source, authority, and
   provenance.** Nothing arrives in the prompt anonymous.
4. **Context: the stable prefix is byte-identical across neighboring turns
   when the stable state has not changed.** This is what makes KV-cache reuse
   possible. Per-turn content must never ride in the system message.
5. **Context: if no tools are available this turn, the prompt does not imply
   any are.** Permanent regression test.
6. **Router: it decides retrieval and read-only builtins from text alone.**
   It never calls a model, and no phrasing adds a tool to its candidate set.
7. **Registry: an unsafe combination cannot be registered at all.** The
   gateway can only execute what the registry holds, so the registry is where
   closure is proven — reserved namespaces, disclosure completeness, host
   allowlisting, fire-and-forget confirmation, parallel-safety grants, the
   memory-distillation allowlist. Phase 9 argument shapes obey the same
   principle: every parameter is bound by an exact value, closed enum, or
   bounded range, and matching is total and type-strict.
8. **Secrets: `check` names the pattern, never the value.**
9. **Model boundary: structured output comes from `response_format
   json_schema` with a strict schema.** JSON is never parsed out of free
   text. Decisions decode greedily. Truncation is distinguishable from
   malformation, because the remedies differ. And **every schema the harness
   sends uses only keywords a real engine has accepted** — the allowlist in
   `harness/llm/schemas.py` is evidence from the live sweep, not a reading of
   the JSON Schema spec, because `uniqueItems` was legal, accepted by
   llama.cpp, and answered with an empty HTTP 500 by vLLM (DECISIONS.md
   2026-08-17). Widening it is a live-sweep act.
10. **Receipts: the envelope's six keys are always present**, `ok` is the
    only authority on success, and `truncated` is orthogonal to failure.
    `reconciliation` joined them on 2026-07-28 and is `null` wherever no
    verifier ran; because stored receipts keep the shape they were written
    with, one reader must reach the tool payload and the evidence in both
    generations.
11. **Observations: the cap bounds size without destroying shape.** An
    over-limit body sheds whole results — survivors unaltered, the loss stated
    as `items_omitted` — and only falls back to a text preview when no single
    item fits. Whatever the path, the result is under the limit and marked
    truncated. Redaction runs first, so the density cutoff counts the hits in
    results the cap is about to drop and a mostly-secret body still fails
    closed.
12. **Answer claims cite a receipt value, never prose.** Only numbers,
    booleans, and timestamps are citable; a string is citable only when it
    parses as a timestamp. A claim is checked against the *value* in the
    receipt, not against the presence of a citation, and two integers are
    compared as integers because above 2**53 distinct integers share one
    float. The proposal schema has no free-text field, so the stored sentence
    is rendered from the receipt and never carries model text.
13. **A tool failure names what the caller can change.** An input fault comes
    back as `invalid_input:<reason>` drawn from a closed vocabulary
    (`registry.TOOL_INPUT_REASONS`); everything unclassified stays
    `execution_error`, because an exception message can carry a path or a
    provider body and the reason is model-visible. Both halves are the
    invariant: naming the fault, and never naming it with arbitrary text.
14. **A workspace read is requestable and resumable, and a file can be found
    by name.** A window states `total_lines` and, while more remains,
    `next_start_line`; a truncation the caller cannot act on is the flag that
    turns "I saw part of it" into a confident wrong answer. `search_files`
    without a pattern answers "where is X" without needing a string from
    inside X.
15. **A formatting marker never reaches the speech engine, and no word is lost
    removing it.** `to_speech` is the TTS boundary's normalizer: emphasis,
    headings, bullets, fences, code spans, link syntax, and table scaffolding
    come out, and nothing else does — a listener hears what a reader sees with
    the formatting applied. Both halves are the invariant, because a stripper
    that drops content is worse than one that says "asterisk". An unbalanced
    marker is still a marker: what actually arrives is often one the model
    opened and never closed, which a pair-matching stripper would pass straight
    through.

## What to test

Table-driven wherever the input is data: router cases, registration
rejections, receipt shapes, model-boundary rejections.

The **secret detector needs both halves**. True positives across the credential
families — AWS keys, private keys, JWTs, bearer tokens, password assignments,
webhook URLs, and the high-entropy backstop. False positives across ordinary
technical text — UUIDs, URLs, hashes, calendar ids, JSON, tracebacks, file
paths, identifiers. A detector without a false-positive suite becomes too
noisy to keep on, and a detector that gets turned off protects nothing. One
representative case per family on each side; recorded blind spots asserted so
they cannot move unnoticed.

The **registry is security-critical**, so §11's 1 happy : 5–10 denial ratio
applies here. It does not apply to the router or the receipt envelope.

The model boundary is tested by asserting the *wire payload* against a fake
transport, and by proving `harness/llm/fake.py` can force every branch the
agent loop must survive: tool request, clarification, finish, malformed JSON,
unknown tool, loud exhaustion.

## What not to test

- FastAPI, pydantic, or `re`. Test your policies, not the libraries.
- Whether the model is smart. Only the boundary contract.
- Exact prompt wording, beyond the labels and fences an invariant names.
- Every budget permutation. One test per preservation-order claim.
- A separate case per secret regex when the family behaves identically —
  two AWS shapes, not eight.
- The gateway's execution decisions. Registration policy is here; execution
  is `integration/`.

## Budget

**~63 test functions.** Roughly: context 13, registry policy 12, secrets 7
(each parametrized over its corpus), router 7, model boundary 4, receipts 3,
observation 5, answer claims 6, tool failures 4, workspace tools 6, edit_file 13,
speech text 5. The speech-text set was added on 2026-08-18 with invariant 15:
one parametrized table with a member per marker family, then the properties that
a table cannot state — that an unbalanced marker still goes, that marker-only
text leaves nothing to say, that no word is dropped from a formatted reply, and
that normalizing cannot lengthen the string, which is what makes checking §5.4's
cap before it safe rather than merely conventional.
The `edit_file` set was added on 2026-08-16 with Phase 13: an ambiguous edit
must be refused rather than applied somewhere the model did not mean, and a
refused one must leave the file byte-identical, so both failure reasons assert
the file is unchanged as well as the reason raised. Five of the thirteen cover
the shadow matcher, which computes what a relaxed tier *would* have matched and
never applies it: the tier that rescues a flattened-indentation miss, the two
cases no relaxation may claim (wrong tokens, ambiguous quote), and that the
payload carries no quoted text — asserted with an AWS key in the `old_text`. The last
two sets and the extra observation and router cases were added on 2026-08-16
with invariants 13 and 14, from a sweep of the production `events` record:
`secret_detected` was 48% of all tool failures, `read_file` was 0 for 3, and
the most-called tool in the system returned what the same prompt had already
stated. None of it was visible offline, because every one of those paths had a
green test proving the mechanism it had rather than the outcome it produced.
The answer-claim set was added on 2026-08-08
with invariant 12: `harness/memory/answers.py` is named in the root CLAUDE.md
for two hard rules and no test imported it, so making arbitrary strings citable
as text — model prose entering memory as a user-trusted fact — passed the whole
suite. The observation set was added on 2026-08-07 with invariant 11:
`cap_output` and `normalize` had no test anywhere, and the cap is one of the
six paths `tests/CLAUDE.md` holds to near-exhaustive branch coverage by way of
secret handling.

Fake only the network (a recording `httpx` transport) and the model. The
context assembler, router, and registry all run for real.
