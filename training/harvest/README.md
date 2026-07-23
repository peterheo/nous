# training/harvest/ — live-session harvesting

Governed by `../../docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md` (ratified
2026-07-23) and the parent `../../docs/design/DESIGN_LORA_ADAPTER_TUNING.md`.
Imports `harness/` **read-only**; never imports the training/GPU stack; the
harness never imports this.

## Status

- **`redact.py` — built and tested** (`tests/test_redact.py`, 11 cases). This is
  the §3 pipeline core: the two hard gates plus the entity-abstraction floor.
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

1. **Session reader** — read opt-in sessions via `harness.store.sessions`
   (`list_turns` / `load_with_turns`); consent scope is step 1 of §3 and is not
   yet enforced here.
2. **Real-assembly capture** — run seed/harvested turns through
   `harness.agent.context.assemble_agent_context` and the extraction/relevance/
   control builders so training inputs match the inference distribution.
   Synthetic and harvested examples share one validated writer.
3. **Corrected-target labeling** — deterministic where derivable, else a stronger
   labeler or hand-gold. The failing production model never labels its own
   failures.
4. **Exclusion set + rebuild controls** — deleted memories/sessions append to a
   persistent harvest-exclusion set; the adapter is rebuilt from the
   post-deletion corpus and is detachable to scale 0.0 at any time.
5. **Schema + secrets + dedup gate** on the final JSONL (reuse the gate the
   `shape_v*` generators already apply).

## Tests

```
.venv/bin/python -m pytest training/harvest/tests -q
```
