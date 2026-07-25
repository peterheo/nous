# training/ — LoRA output-shape adapter (sibling tool)

**Status: harvester built; GPU training remains a stub** — see
`../docs/design/DESIGN_LORA_ADAPTER_TUNING.md` and the DECISIONS.md entry of
2026-07-23.

This directory is a **sibling tool**, deliberately outside `harness/`. Its
dependencies (unsloth, peft, trl, torch) live only here, in their own
environment. They are **never** added to the harness `pyproject.toml` and are
**never** importable from `harness/`. Nothing in `harness/` imports anything
here. The offline `pytest -q` suite does not collect this directory.

## What this produces

A single detachable LoRA adapter GGUF, served as a runtime overlay over the
untouched base generation model on `peter-sys`. Scale `0.0` = fully detached.

## Non-negotiable rules (from the ratification)

1. **Shape, not knowledge.** Tune only for schema fidelity
   (`response_format json_schema`, `strict: true`), house tone, and the
   temporal-grounding discipline. No user facts, ever.
2. **Shape-only dataset.** Synthetic examples and explicitly opted-in live
   examples may be used. Live examples must pass the mandatory pipeline in
   `harvest/`: sensitive and secret drop, entity abstraction, corrected target,
   exclusion, real-schema validation, final secret scan, and dedup.
3. **Never merge.** Keep the adapter separate from the base. Merging is
   irreversible and hits llama.cpp Issue #7062 (random training-data loss).
4. **Serving-layer ownership.** systemd (`llama-gen.service`) owns the live
   adapter and its scale; the harness stays unaware (Phase A).

## Pipeline

1. Build a writer-validated synthetic/harvested corpus. `train_adapter.py` now
   validates provenance, schema metadata, exclusions, secrets, and the
   deterministic train/validation split while loading.
2. `pip install -r requirements.txt` (in an isolated GPU environment — **not**
   the harness venv).
3. `python train_adapter.py` → PEFT adapter (`adapter_model.safetensors` +
   `adapter_config.json`) under `out/`.
4. Convert + serve: see `convert_and_serve.md`.

## Acceptance gate (from design §5)

The adapter ships only when, on one running server: the full structured-output
contract suite passes at adapter scale `1.0`; an A/B at scale `0.0` proves the
adapter is the delta; and the `temporal.py` grounding regression holds under
the adapter. Only then does the MINOR version bump land.
