# training/harvest/ — live-session harvesting

Governed by `../../docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md` (ratified
2026-07-23) and the parent `../../docs/design/DESIGN_LORA_ADAPTER_TUNING.md`.
Imports `harness/` **read-only**; never imports the training/GPU stack; the
harness never imports this.

## Status

- **`redact.py` — built and tested** (`tests/test_redact.py`, 11 cases). The §3
  pipeline core: two hard gates plus the entity-abstraction floor.
- **`reader.py` — built and tested** (`tests/test_reader.py`, 3 cases). Opt-in
  session reader; consent by construction (only named session IDs are read).
- **`capture.py` — built and tested** (`tests/test_capture.py`, 8 cases).
  Real-assembly capture for the **extraction** and **relevance** call sites:
  redact-then-assemble through the harness's own `build_extraction_messages` /
  `build_relevance_messages`, so inputs are byte-identical to inference.
  Relevance redacts each query and each candidate's `subject_key`/`value` (ids
  and labels preserved), fail-closed if any part is sensitive/secret. `control`,
  `plan`, `decision` are staged.
- **Everything else — staged, not built** (see below). The harvester as a whole
  is **ratified but unbuilt**; it ships (MAJOR-tier) only when the parent doc's
  §5 acceptance gate passes.

## The §3 pipeline (`redact.py`)

Two **hard gates** (never relax — they are why the amendment was ratifiable):
1. **Sensitive-tier turns dropped whole** — a conservative keyword floor across
   the `sensitivity="sensitive"` classes (health, mental-health, financial,
   intimate, authentication). It over-drops benign turns on purpose; that is the
   safe failure direction.
2. **Detected secrets drop the example whole** — via `harness/memory/secrets.py`
   `check()`, matching the harness fail-closed posture.

One **best-effort floor**:
3. **Entity abstraction** — typed placeholders (`<NAME>`, `<PLACE>`, `<EMAIL>`,
   `<DATE>`, `<PHONE>`, `<NUM>`, `<URL>`). **This is a deterministic FLOOR, not a
   guarantee.** It will miss identifiers in free text. A model-based NER pass is
   the intended enhancement before any real harvest is trusted. Ratification
   accepted the abstracted-residual risk only *alongside* detachability and
   rebuild-and-exclude (amendment §2), not on the strength of this floor.

## Staged (build next, in order)

Documented in full in **`BUILD_PLAN.md`** (input taxonomies, fail-closed rules,
acceptance tests, and governance checkpoints per part):

- **Part A** — `control` capture through the real `assemble()` (already pure;
  no harness refactor needed).
- **Part B** — `plan`/`decision` capture through `assemble_agent_context()`
  (also pure).
- **Part C** — corrected-target labeling (deterministic / hand-gold / stronger
  labeler; targets computed *after* abstraction; failure-mining loop).
- **Part D** — exclusion set + operator-run rebuild, sourced read-only from the
  store's existing `memory_deleted` events (zero harness change).
- **Part E** — one validated writer for synthetic + harvested paths (exclusion →
  schema → secrets re-scan → dedup → provenance tag → val split).
- **Part F** — NER hardening of the abstraction floor (may only add
  abstractions; degrade to floor, never below).

## Hardening

- **Sensitive gate — done.** `redact.py`'s gate is now the **union** of the
  local category floor and the harness's own
  `harness.memory.sensitivity.contains_sensitive_topic` (authoritative
  catch-all, reason `"harness"`). The harvester can no longer keep a turn the
  harness treats as sensitive.
- **Entity abstraction — still a floor.** The remaining, larger safety item: the
  deterministic abstractor (`abstract_entities`) misses identifiers in free
  text. A model-based NER pass is the intended enhancement before real harvests
  are trusted; the accepted-residual argument (amendment §2) leans on
  detachability + rebuild-and-exclude, not on this floor.

## Tests

```
.venv/bin/python -m pytest training/harvest/tests -q
```
