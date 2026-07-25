# training/harvest/ — live-session harvesting

Governed by `../../docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md` (ratified
2026-07-23) and the parent `../../docs/design/DESIGN_LORA_ADAPTER_TUNING.md`.
Imports `harness/` **read-only**; never imports the training/GPU stack; the
harness never imports this.

## Status

Parts A–F in `BUILD_PLAN.md` are implemented:

- `capture.py` uses the real extraction, relevance, control, planner, and
  decision assemblers. All user-derived and untrusted fields are processed
  before assembly; one rejected field drops the whole example.
- `labeling.py` owns deterministic, hand-gold, and stronger-labeler targets and
  offline failure mining. A production failure is never copied into a target.
- `exclusions.py`, `rebuild.py`, and `cli.py` provide the append-only id store,
  deletion-event synchronization, direct operator exclusions, and current-DB
  corpus rebuild.
- `writer.py` is the only publication path for synthetic and harvested
  examples: exclusion, real schema, final secret scan, near-dedup, provenance,
  and deterministic train/validation split.
- `ner.py` adds loopback-only structured NER. Invalid output or downtime logs a
  warning and falls back to the deterministic floor.
- `source.py` reconstructs extraction, relevance, control, plan, and decision
  inputs from current rows belonging only to explicitly named, currently
  opted-in sessions.
- `consent.py` owns an append-only, id-only consent ledger. Missing state is
  opt-out; grant and revoke transitions are explicit and durable.
- `pipeline.py` runs the detached production model, applies corrected labels,
  mines every failure plus a stable success sample, and writes an id-only audit
  manifest alongside the corpus.

Implementation does not mean shipment: the harvester and adapter remain
MAJOR-tier gated by the parent design's §5 acceptance procedure.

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

## Operator commands

For the normal interactive workflow, use the wrapper once per harvest batch:

```bash
training/harvest/run_live_harvest.sh \
  --database /path/to/harness.db \
  --session-id sess_...
```

Pass every consenting session that should be represented in the rebuilt
corpus, repeating `--session-id`. The script grants consent, builds the
abstracted queue, opens the queue and corrected-label file in `$EDITOR`,
verifies the served model and live LoRA state, then publishes the corpus and
audit manifest. Use `--skip-editor` only when the corrected-label file is
already complete. The output is a current rebuild, so omitting a previously
included session removes its examples from that output.

The equivalent individual commands are:

```bash
# Consent is default-off. Grant it before a session can be read.
python -m training.harvest.cli consent --database harness.db \
  --session-id sess_... --grant

python -m training.harvest.cli exclude --session-id sess_... --reason user_request
python -m training.harvest.cli sync-deletions --database harness.db

# 1. Create an abstracted operator-labeling queue. NER is required by default.
python -m training.harvest.cli build-queue --database harness.db \
  --output training/harvest/work/label_queue.jsonl \
  --session-id sess_... \
  --ner-url http://127.0.0.1:11235 \
  --ner-model Qwen3.6-27B-UD-Q4_K_XL.gguf

# 2. Add corrected label rows to corrected_labels.jsonl.
# 3. Point --production-url at the local server with adapter scale 0.
python -m training.harvest.cli harvest --database harness.db \
  --labels corrected_labels.jsonl \
  --output training/data/harvested.jsonl \
  --audit training/data/harvested.audit.jsonl \
  --session-id sess_... \
  --ner-url http://127.0.0.1:11235 \
  --ner-model Qwen3.6-27B-UD-Q4_K_XL.gguf \
  --production-url http://127.0.0.1:11235 \
  --production-model Qwen3.6-27B-UD-Q4_K_XL.gguf \
  --production-scale-zero-confirmed
```

Use the same consent command with `--revoke` to prevent that session from
entering later queue builds or corpus rebuilds. Consent revocation is
reversible; a deletion request should additionally use `exclude`, whose ledger
is intentionally append-only. Both ledgers contain opaque IDs and timestamps,
never session content. Custom ledger paths use the global `--consents` and
`--exclusions` options before the subcommand.

The label file has one JSON object per queue id. `tier` is `deterministic`,
`hand_gold`, or `stronger_labeler`; hand-gold rows require
`"human_reviewed":true`. Copy the queue's `input_sha256` into each label row;
harvest refuses stale labels when current rebuilt input has changed.
Deterministic extraction rows contain
`target.memories`; unambiguous relevance rows use
`"kind":"single_supplier"` and `supplier_id`; temporal control rows use
`"kind":"temporal"`. A stronger-labeler row can omit `target` when a distinct
local stronger endpoint is supplied to `harvest`.

Both commands re-read current rows. They synchronize deletion events first and
apply session, memory, and event exclusions before labeling or production
evaluation. `--allow-ner-fallback` exists for development diagnostics; trusted
real corpus generation should retain the strict default.

## Hardening

- **Sensitive gate — done.** `redact.py`'s gate is now the **union** of the
  local category floor and the harness's own
  `harness.memory.sensitivity.contains_sensitive_topic` (authoritative
  catch-all, reason `"harness"`). The harvester can no longer keep a turn the
  harness treats as sensitive.
- **Entity abstraction — hardened locally.** `LocalNERClient` accepts only a
  loopback endpoint and requests exact spans under a JSON schema. The
  deterministic abstractor remains the floor and owns overlapping matches.
  Operator queue and harvest commands fail closed on NER downtime by default.

## Tests

```
.venv/bin/python -m pytest training/harvest/tests -q
.venv/bin/ruff check training/harvest training/datagen
.venv/bin/ruff format --check training/harvest training/datagen
```
