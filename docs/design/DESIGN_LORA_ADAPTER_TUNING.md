# Design: LoRA Adapter Fine-Tuning for Output Shape

**Status: ratified 2026-07-23** by the `DECISIONS.md` entry of that date (the
M17 pattern), with the §7 stop-line questions answered as proposed.
`BUILD_SPEC_PHASE4.md` §548 now carries the amended non-goal (a detachable
LoRA output-shape adapter is a narrow permitted exception), and the
`CLAUDE.md` dependency-allowlist hard rule now carries the sibling-`training/`
boundary. This document remains rationale. The capability is **ratified but
unbuilt**: nothing ships until its §5 acceptance gate passes, and the dataset
stays synthetic/format-only by the §7 hard rule.

## 1. Problem and scope

The harness depends on one llama.cpp-served generation model producing
schema-conformant structured output — `response_format json_schema` with
`strict: true` and `temperature: 0` — across every extraction and judgment
path. Prompting carries the full weight of three behaviors today:

- schema adherence (the control plane assumes valid JSON, every turn),
- house tone and conventions in plain `chat`,
- the temporal-grounding discipline (`harness/temporal.py`: never infer the
  current date/year from training data).

This proposal prices exactly one intervention: a **detachable LoRA adapter,
trained with Unsloth, tuned only for output *shape* (schema fidelity, tone,
temporal discipline) and never for *knowledge*.** Everything the user knows
or that changes over time stays in durable memory, where it can be
superseded and deleted. A weight cannot honor a deletion; that boundary is
the spine of this design.

Explicitly out of scope: tuning on user turns or memory content; tuning the
embedding model (see §6); any capability that changes external-action
posture.

## 2. Why LoRA adapters specifically fit this architecture

llama.cpp serves LoRA adapters as an overlay over an **untouched base
GGUF**, applied at a runtime scale coefficient. This maps directly onto the
project's reversibility and deny-by-default norms:

- The base model stays byte-for-byte identical. The adapter is a separate
  small GGUF.
- `POST /lora-adapters` sets a per-adapter float scale at runtime. Scale
  `0.0` = fully detached; no service restart, no base redeploy.
- This makes the eval gate (§5) a clean A/B on one running server: same
  base, flip the scale, compare.

The known failure mode — merging the adapter into the base before GGUF
conversion — is avoided entirely by keeping the adapter separate. That merge
path has a long-standing bug where training data is dropped at random
(llama.cpp Issue #7062). Not merging is both safer and more reversible.

## 3. Pipeline (external to the harness)

1. **Train** on an external GPU box (not `peter-sys`, not this repo).
   Unsloth produces a standard PEFT adapter (`adapter_model.safetensors` +
   `adapter_config.json`). The `unsloth`/`peft`/`trl`/torch stack lives in a
   **sibling tool** (`training/` or a separate repo) — never in
   `pyproject.toml`, never importable from `harness/`. The dependency
   allowlist is unchanged (hard rule, `CLAUDE.md`).
2. **Convert, never merge:**
   `python convert_lora_to_gguf.py --base <base-gguf> --outtype q8_0 <adapter-dir>`
   → a small `adapter.gguf`. The base is not touched.
3. **Serve on `peter-sys`:** `llama-gen.service` gains
   `--lora adapter.gguf` (repeatable) plus `--lora-init-without-apply` so
   adapters load deferred and apply on first relevant request. Rebuilding the
   `nous` image is not required for a base/serving-only change, but the
   systemd unit change is part of the deploy.

## 4. Harness integration

Minimal by construction. `harness/llm/client.py` already posts
`model=self._llm.model` and nothing else; the adapter lives at the serving
layer.

**Recommended (Phase A): serving-layer only.** systemd owns which adapter is
live and at what scale. The harness is unaware; no code change. This keeps
tuning entirely outside the transaction-contract blast radius.

**Optional (Phase B, only if needed):** a config field such as
`[llm].lora_scale` and a startup `POST /lora-adapters` call so the harness
owns adapter selection. Deferred until Phase A demonstrates a need; it adds a
moving part for no contract benefit initially.

## 5. Acceptance gate

The risk that justifies a hard gate: LoRA tuning can degrade
instruction-following and schema adherence on tasks it was not tuned for —
and the model most tempting to tune is the one every control-plane path
depends on. So "sounds better" is not the bar.

The adapter is accepted only when, on one running server:

- the **full structured-output contract suite** passes at adapter scale
  `1.0` (the same offline `pytest -q` contract families that guard
  extraction and judgment), and
- a comparison run at scale `0.0` proves the adapter is the delta, not
  server drift, and
- `temporal.py`'s grounding behavior holds under the adapter (regression:
  the model must still refuse to infer the date from training data).

Because the adapter is detachable, this A/B is exact. Ship at MINOR version
(§6) only with all three green.

## 6. What this replaces, and what it must not

- **Does not replace durable memory.** Personalization, recency, and
  correctable facts stay in the store. Fine-tuning and memory are not
  substitutes: memory is facts (deletable, superseded, provenance-tracked);
  the adapter is behavior (format, tone, discipline).
- **Improves:** output-shape priors, so prompting carries less of the schema
  and tone load, and structured output is more reliable under pressure.
- **Embedding model: explicitly excluded.** Tuning it would invalidate every
  stored vector and force a full re-embed — a durable-contract, MAJOR-version
  event. Not in scope and not recommended.

**Versioning.** A format/tone adapter that passes §5 is a **MINOR** version
(new backward-compatible capability, no durable-contract break, no
external-action change). It escalates toward MAJOR only if an adapter ever
changes external-action posture — which a shape-only adapter must not. The
version bump triggers the full offline `pytest -q` + `ruff` + green
phase-gate regeneration per `CLAUDE.md` §Versioning.

## 7. Stop-line questions (must be answered in the amendment)

1. **Does an adapter count as "storing user content" that the deletion
   contract must reach?** **Amended 2026-07-23** by
   `DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md` — the original "synthetic and
   format-only, never binds" answer is superseded. Live-session harvesting is
   now permitted only through that amendment's §3 redaction-and-abstraction
   pipeline (sensitive-tier turns excluded whole, secrets drop the example,
   entities abstracted); the deletion question is answered by its §2 layered
   mechanism (no verbatim fact enters, detachable to scale 0,
   rebuild-and-exclude), with the abstracted-residual-between-rebuilds risk
   explicitly accepted at ratification.
2. **Where does the training dataset come from, and who reviews it?**
   Proposed answer: hand-curated / synthetic schema, tone, and temporal
   examples, committed to the sibling `training/` tool under review — never
   auto-harvested from the store.
3. **Who owns the live adapter/scale in production — systemd or the
   harness?** Proposed answer: systemd (Phase A); revisit only if Phase B is
   justified.
4. **Does adopting this amend any stop line?** Proposed answer: no. It adds a
   reversible, additive capability; the three inviolable transaction
   contracts, the secrets rules, and every external-action stop line remain
   in force unchanged.

## 8. References

- llama.cpp GGUF-my-LoRA: runtime `--lora`, `--lora-init-without-apply`,
  `POST /lora-adapters` with per-adapter scale
  (github.com/ggml-org/llama.cpp discussion #10123;
  huggingface.co/blog/ngxson/gguf-my-lora).
- `convert_lora_to_gguf.py` (github.com/ggml-org/llama.cpp).
- Merge-then-convert data-loss bug: llama.cpp Issue #7062 — motivates the
  never-merge rule in §2/§3.
- `BUILD_SPEC_PHASE4.md` §548 (model fine-tuning listed as a non-goal —
  amended by ratifying this doc).
- `CLAUDE.md` — dependency allowlist, versioning, hard rules.
