# training/datagen/ — dataset generators (source of truth)

These scripts are the **tracked source of truth** for the synthetic shape
datasets. The generated JSONL lives under `training/data/`, which is **git-ignored**
(the repo's `data/` convention) because it is a **regenerable build output** of
these deterministic, schema-validated generators.

## Regenerate

```
.venv/bin/python training/datagen/gen_shape_v0.py
.venv/bin/python training/datagen/gen_shape_v1.py
```

Run from the repo root with the project venv (they import `harness/` for the
**real** schemas and fail closed on any nonconformant payload or duplicate id).
Both use `training.harvest.writer`, so synthetic and harvested examples pass
the same secret, near-duplicate, provenance, and deterministic split gates.

## What they encode

Hand-authored, synthetic, format-only examples (personas invented; no user
knowledge). Each structured assistant payload is validated at generation time
against the exact harness schema it targets — `memory_extraction`, `control`,
`memory_relevance`, `agent_plan`, `agent_decision`. `v1` adds real variety plus
injection/untrusted-content, `decision` `fail`/`revise_plan`, secret-handling,
and authentic planner evidence paths.

## Note for later

`v0`/`v1` are fully regenerable, so tracking the generators captures them
completely. **Harvested and hand-gold data will not be regenerable** — when that
arrives, decide then whether to track those artifacts directly (e.g. a scoped
`!training/data/` un-ignore) rather than relying on regeneration.
