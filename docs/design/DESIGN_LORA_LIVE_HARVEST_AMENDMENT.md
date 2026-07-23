# Design: Amendment — Live-Session Harvesting for the LoRA Adapter

**Status: ratified 2026-07-23** by the DECISIONS.md entry of that date (the M17
pattern), with the §5 stop-line questions answered as proposed and the §2
residual explicitly accepted. It overturns the synthetic-only hard rule of
`DESIGN_LORA_ADAPTER_TUNING.md` §7 Q1: live-session harvesting is now permitted
**only** through the §3 redaction-and-abstraction pipeline. The §6 text is
carried into `DESIGN_LORA_ADAPTER_TUNING.md` §7 Q1, `BUILD_SPEC_PHASE4.md` §548,
and the `CLAUDE.md` hard rule; this document remains rationale. The capability
is **ratified but unbuilt** — the harvester ships (MAJOR-tier) only when the
parent doc's §5 acceptance gate passes.

## 1. What changes

The synthetic-only hard rule becomes a **conditional harvest rule**: live
sessions may seed training data **only** after passing a mandatory
redaction-and-abstraction pipeline (§3) that strips user content down to
*shape*, with sensitive-tier turns excluded outright. Verbatim user content
never enters the adapter. What is retained is structural: the assembled context
shape, the schema-conformance signal, and — most valuably — real failure cases
paired with **corrected** targets (per the failure-mining method, a stronger
labeler supplies the correction, never the failing model).

This is narrower than "harvest live sessions." It is: *observe live sessions,
extract shape and corrected-target signal, abstract away the content, then
train.*

## 2. The deletion stop-line question — answered

**Q: A user deletes a memory. Weights can't honor a deletion. Does deletion
reach the adapter?**

Answered in three layers, honestly including the residual:

1. **No verbatim fact enters the weights (primary).** The §3 pipeline redacts
   secrets (≥ `harness/memory/secrets.py`) and **abstracts named entities and
   PII** — personal names, places, employers, account/ID strings, dates tied to
   a person — replacing them with synthetic placeholders *before* training.
   Sensitive-tier turns (the `sensitivity="sensitive"` class: health,
   mental-health, financial, intimate, authentication) are **excluded
   entirely**, not abstracted. So the adapter is trained on de-identified shape,
   not retrievable user facts — the deletion has little to reach because the
   fact was never stored verbatim.

2. **The adapter is detachable — the instant off-switch (backstop).** At any
   moment `POST /lora-adapters` scale `0.0` fully detaches the adapter, reverting
   to the base model with no adapter influence. This is the same reversibility
   the never-merge rule preserves, and it bounds worst-case exposure to zero on
   demand.

3. **Rebuild-and-exclude honors deletion at rebuild granularity
   (mechanism).** A deleted memory or session joins a persistent
   **harvest-exclusion set** and never re-enters any future harvest. The adapter
   is fully rebuildable from the current (post-deletion) corpus; deletion of
   sensitive scope or an explicit user request triggers a rebuild without the
   excluded data.

**Residual risk, stated plainly:** between rebuilds, an *abstracted*
representation derived from a since-deleted turn may persist in the weights.
This is judged acceptable **only** because (a) the representation is abstracted,
not verbatim-recoverable, and (b) the adapter is detachable and rebuildable. If
that residual is not acceptable, the correct decision is to **not harvest
content** — use the synthetic-via-real-assembly path instead, which carries no
such residual. Ratification is an explicit acceptance of this residual.

## 3. Mandatory redaction-and-abstraction pipeline

Every harvested example passes, in order, or is dropped:

1. **Consent scope.** Only sessions under an explicit opt-in
   (`[ingest]`/harvest flag, default off). No session is harvested silently.
2. **Sensitive exclusion.** Any turn that the extractor would label
   `sensitivity="sensitive"` is dropped whole — never abstracted, never kept.
3. **Secret redaction.** Run `harness/memory/secrets.py` over input *and* target;
   any hit drops the example (not just redacts), matching the fail-closed posture.
4. **Entity abstraction.** Replace personal names, locations, employers,
   account/ID strings, and person-linked dates with stable synthetic
   placeholders. The *shape* (schema, phrasing structure, failure/correction)
   survives; the *identity* does not.
5. **Target correction.** The target output is the corrected ideal —
   deterministic where derivable, else a stronger labeler or hand-gold. The
   failing production model never labels its own failures (thread rule).
6. **Schema + dedup gate.** Validate every structured target against the real
   harness schema (fail closed) and drop near-duplicates.

Steps 2–4 are the new privacy surface this amendment introduces; they are the
reason it is a stop-line amendment, not a patch.

## 4. Version and governance posture

- **Stop-line amendment.** This changes the external-data posture (live user
  content now feeds a training pipeline) and reopens a stop-line question. Under
  `CLAUDE.md` §Versioning that is **MAJOR-tier** — the version bump that ships
  the harvester requires the full offline suite green and every phase-gate
  posture report regenerated.
- **No version bump at ratification.** Ratification builds nothing; like the
  parent doc, the capability stays unbuilt until its gate passes.
- The three inviolable transaction contracts are untouched. This does **not**
  amend any external-*egress* stop line — no new network path is opened;
  harvesting reads local session data already on the machine.

## 5. Stop-line questions (answer in the ratifying DECISIONS.md entry)

1. **Does deletion reach the adapter?** Proposed: as §2 — no verbatim fact
   enters; detachable + rebuild-and-exclude honor deletion at rebuild
   granularity; the abstracted-residual-between-rebuilds risk is explicitly
   accepted.
2. **What may be harvested?** Proposed: opt-in sessions only; sensitive-tier
   turns excluded whole; secrets drop the example; entities abstracted; targets
   are corrected ideals, never self-labeled failures.
3. **Who owns the exclusion set and rebuild trigger?** Proposed: the harvester
   tool in `training/`, with deletion/sensitive events appending to a persistent
   exclusion set; rebuild is operator-run, not automatic.
4. **Does this open an egress stop line?** Proposed: no — local read only; no
   new off-machine path.

## 6. Exact text ratification will carry (M17 pattern)

On ratification, these replace the corresponding synthetic-only text:

- **`DESIGN_LORA_ADAPTER_TUNING.md` §7 Q1** — replace "dataset is synthetic and
  format-only by hard rule, so the question never binds" with a pointer to this
  amendment's §2 layered answer and the accepted residual.
- **`BUILD_SPEC_PHASE4.md` §548** — the LoRA exception line gains: "Training
  data may be harvested from opt-in live sessions only through the mandatory
  redaction-and-abstraction pipeline of `DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md`
  §3; sensitive-tier turns are excluded whole and verbatim user content never
  enters the weights."
- **`CLAUDE.md` hard rule** (the training-stack clause / §7 zero-amendment note)
  — record that live-session harvest is permitted only under the §3 pipeline and
  that this reopened and answered the deletion question.
- **DECISIONS.md** — new 2026-07-23 entry naming this amendment, answering §5 as
  proposed, and recording the accepted residual and MAJOR-tier version posture.

## 7. Build sequence (gated on ratification)

Only after the DECISIONS.md entry lands:

1. `training/harvest/` — session reader (local, opt-in), the §3 pipeline
   (sensitive-exclude → secrets-drop → entity-abstract), and the exclusion set.
2. Wire the §3 output into the existing schema + secrets + dedup gates and the
   `assemble_agent_context` capture path (synthetic and harvested share one
   validated writer).
3. The corrected-target labeling (deterministic / stronger-labeler / hand-gold).
4. Rebuild + detach controls, then the §5 acceptance gate of the parent doc.
