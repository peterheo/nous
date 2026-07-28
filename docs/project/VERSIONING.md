# Versioning

A version update bumps `version` in `pyproject.toml`, committed and tagged
`vX.Y.Z`, and requires the full offline suite green plus regeneration of
every phase-gate posture report before the tag lands.

Pre-1.0 semver:

- **PATCH**: fixes, refactors, doc/test-only changes; no external-behavior or
  durable-contract change. Most commits are patch-level and don't bump.
- **MINOR**: a new backward-compatible capability reaches "done" — a phase
  completes its gate, a new tool ships, or a dormant feature is enabled
  (remaining dormant switches: `[lifecycle]`, `[grants]`).
- **MAJOR**: a breaking change to a durable contract — SQLite schema, the
  three inviolable transaction contracts, the HTTP API, or a stop-line
  amendment changing external-action posture.

Accumulate work on a branch and cut the bump at a coherent release boundary.
