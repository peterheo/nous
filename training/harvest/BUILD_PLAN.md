# Harvest build plan — implementation record

Documentation for the staged work listed in `README.md`, in build order.
Governed by `../../docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md` (ratified
2026-07-23) and the parent `../../docs/design/DESIGN_LORA_ADAPTER_TUNING.md`.
House discipline applies to every part: acceptance tests first, harness imported
read-only, `ruff` clean, no live session read outside the opt-in reader.

Implementation status: Parts A–F are built. The current-DB source and offline
failure-mining workflow live in `source.py` and `pipeline.py`; the operator
entry points are `build-queue` and `harvest` in `cli.py`. The sections below
remain the normative acceptance record.

Consent is enforced independently of a supplied session ID: `consent.py`
reconstructs current state from an append-only, id-only grant/revoke ledger,
with missing state defaulting to opt-out. Every reader, queue, harvest, and
legacy rebuild path requires that current grant.

---

## Part A — capture for `control` (chat route)

**Assembly:** `harness.context.assemble.assemble(...)` — already a pure
function, so **no harness refactor is needed** (unlike extraction/relevance,
which had inline builders). Capture calls the real `assemble` with redacted
inputs; the fidelity rule stands: never re-hardcode the message shape.

**Input taxonomy** (the heart of this part — each `assemble` parameter is
classified once, here, and the code must follow it):

| parameter | class | treatment |
|---|---|---|
| `system_prompt` (`SYSTEM_PROMPT` + tool clause + grounding block) | harness-authored template + runtime clock | preserve; **regenerate the grounding block at capture time** via `harness.temporal.grounding_block` rather than copying the session's — shape fidelity without leaking the session's real timestamp pattern |
| `current_request` | user-derived | §3 `process()`: sensitive/secret ⇒ drop whole example; else abstract |
| `tool_schemas` | harness-authored | preserve verbatim |
| `core_memory` (ContextItem) | user-derived (distilled user facts) | redact content; sensitive/secret ⇒ **drop whole example** |
| `session_summary` (ContextItem) | user-derived | same as core memory |
| `recent_turns` | user-derived (both roles) | redact each turn; any sensitive/secret turn ⇒ drop whole example — a hole in the conversation would change the decision the example teaches (same rationale as relevance's fail-closed rule) |
| `retrieved_memories` (ContextItems) | user-derived content, id labels | redact `content`; preserve `source_id` |
| `tool_observations` (ContextItems) | untrusted external data | redact + secrets re-scan (observations were live-redacted in place, but harvest re-scans; belt over braces) |

**Acceptance tests (write first):**
- system prompt byte-identical to `SYSTEM_PROMPT` + clause + a valid grounding
  block; grounding block parses as the real `grounding_block()` shape.
- a name in `current_request` and in a retrieved memory is abstracted in the
  assembled output; `source_id`s survive.
- sensitive recent turn ⇒ whole example dropped with `sensitive:*` reason.
- secret in a tool observation ⇒ dropped with `secret:*` reason.
- empty optionals (no core memory, no retrieved) still assemble — matches the
  real route's minimal case.

## Part B — capture for `plan` and `decision` (agent loop)

**Assembly:** `harness.agent.context.assemble_agent_context(...)` remains the
shared pure assembler. The inline production instruction construction was
extracted, without changing its text, into `build_plan_instruction(...)` and
`build_decision_instruction(...)`. Production and harvest now call those same
builders, so all five call sites share their real message and instruction
construction rather than copied templates.

**Input taxonomy:**

| parameter | class | treatment |
|---|---|---|
| `task` (goal text) | user-derived | redact; sensitive/secret goal ⇒ drop |
| `steps` (descriptions, criteria text) | model-derived **from** the user goal | treat as user-derived: redact text fields; preserve structure, verification enums, evidence paths (`latest.*` are harness vocabulary, not user content) |
| `tool_schemas`, `capability_catalog` | harness-authored | preserve verbatim (canonical JSON) |
| `core_memory`, `retrieved_memories` | user-derived | as Part A |
| `prior_tasks` | user-derived | redact text fields; drop-whole on sensitive/secret |
| `observations` | untrusted external | redact + secrets re-scan |
| `instruction` | harness-authored template | preserve — **except** the plan-rejection variant interpolates `last_detail`, which can quote plan text derived from the user goal; that interpolation must pass `process()` too |

**Acceptance tests:** template preservation (instruction + contract text
byte-identical), redaction of goal/steps/prior-task text, `latest.*` evidence
paths preserved verbatim, rejection-variant `last_detail` redacted, drop-whole
propagation from every user-derived field.

**Explicit non-goal for A and B:** no attempt to reproduce a specific live
session's context byte-for-byte. Capture fidelity means *the same assembler,
the same template text, the same shape* — the user-derived content inside it is
abstracted by design.

## Part C — corrected-target labeling

The input side (Parts A/B + done captures) produces `messages`. This part
produces the **target** — the corrected ideal output — under the ratified rule:
**the failing production model never labels its own failures.**

Three tiers, chosen per example in this order:

1. **Deterministic** — compute the target from the input. Covers: temporal
   answers (from the grounding block), relevance selections with an
   unambiguous single supplier, extraction `source_span`s (verbatim from the
   abstracted input).
2. **Hand-gold** — a human authors the target. Mandatory for: injection
   handling, sensitivity labeling, `finish.result` discipline, `fail` /
   `revise_plan` judgment calls.
3. **Stronger labeler** — a model stronger than the production one drafts the
   target; every draft still passes the schema gate, and a sample gets human
   review. For bulk variety only, never for tier-2 categories.

**Ordering constraint (easy to get wrong):** targets are computed **after**
abstraction, against the abstracted input. An extraction `source_span` must be
verbatim text of the *abstracted* user message (`<NAME>` placeholders and all),
or the harness's own non-verbatim rejection contract would reject the example
shape we're teaching.

**Failure mining loop (the point of the whole harvester):** run the production
model (served GGUF, adapter at scale 0) over captured inputs offline; where its
output diverges from the labeled target or fails the schema gate, that example
enters the training set with the *corrected* target. Where it already succeeds,
keep a sampled subset (self-distillation of good behavior is allowed — the
never-self-label rule applies to failures only).

**Acceptance tests:** deterministic labeler correctness on known inputs;
span-after-abstraction verbatim property; a failure-mined example never carries
the production model's own failing output as target.

## Part D — exclusion set and rebuild controls

Implements amendment §2's third layer (rebuild-and-exclude) and §5 Q3's
ownership answer (harvester-owned, operator-run rebuild).

- **Exclusion store:** append-only `training/harvest/exclusions.jsonl` holding
  **opaque ids only** (session_id / memory_id / event_id, reason, ISO
  timestamp) — never content, so the exclusion record cannot itself retain what
  deletion removed.
- **Sourcing:** read the store's existing `memory_deleted` events (they are
  already emitted inside the deletion contract — verified; **zero harness
  change**, the contract stays untouched). A CLI also lets the operator exclude
  a session or memory id directly.
- **Rebuild:** operator-run command that re-harvests from the *current* DB with
  the exclusion set applied, regenerates the corpus, and reports what was
  excluded. Rebuild is manual by ratified answer (§5 Q3); the automatic lever
  remains adapter detach (scale 0.0).
- **Invariant, tested:** an id in the exclusion set can never appear in a
  harvest output again — enforced in the shared writer (Part E), not by
  convention.

## Part E — one validated writer for both paths

Synthetic (datagen) and harvested examples converge on a single writer that
enforces, in order: exclusion check (Part D) → schema validation against the
real harness schemas (fail closed) → secrets re-scan of the *final* serialized
example → near-duplicate drop → provenance tag (`synthetic` | `harvested`) →
deterministic train/val split (~10–15% held out; the §5 contract gate remains
the shipping arbiter). The datagen scripts then call this writer instead of
their private copies of the validate-and-write logic.

## Part F — entity-abstraction hardening (NER pass)

The deterministic abstractor stays as the **floor**; a model-based NER pass
runs before it and may only **add** abstractions, never remove or weaken one.
Local-first: the resident model (or any local model) does NER via
`response_format json_schema` (entity spans out, nothing else), so no content
leaves the machine. Acceptance: floor-only output is a subset of
floor-plus-NER output on every test case. The reusable processor can degrade to
the floor with a warning, but the operator `build-queue` and `harvest` commands
fail closed by default; fallback requires the explicit
`--allow-ner-fallback` flag.

---

## Order and governance checkpoints

Build order: **A → B → C → D → E → F**, tests first per part, one commit per
part (harness changes, if any ever arise, split into their own commit as
before).

- After **C**: first end-to-end corpus from a consenting session is possible —
  gate it behind D landing; do not harvest at scale with no exclusion
  mechanism.
- After **E**: corpus generation is reproducible and auditable; this is the
  earliest point a real training run (train_adapter.py, 3090, QLoRA) makes
  sense, followed by the tensor-count conversion check
  (`convert_and_serve.md` §2) and the §5 A/B gate.
- **Shipping the harvester + adapter is MAJOR-tier** (stop-line amendment,
  recorded 2026-07-23): full offline `pytest -q`, `ruff check` +
  `ruff format --check`, and green regeneration of every phase-gate posture
  report at the version bump. Nothing in Parts A–F changes that; nothing ships
  before the parent doc's §5 acceptance gate passes.
