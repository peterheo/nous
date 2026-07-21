# OPERATIONS_DURABILITY — DB Migration, Backups, Model Upgrades (DRAFT)

**Execution status (2026-07-20):** Workstream A completed 2026-07-18
(database migrated to peter-sys and merged). **Workstream B completed
2026-07-20** — the timer is enabled and the first restore drill passed
on peter-sys. Its architecture changed by operator decision (DECISIONS.md
2026-07-20): everything runs on peter-sys with no MacBook, the internal
second disk (`sda`) is the durable target, and backups are **plaintext
and on-machine only** (primary on `sdb`, mirror on `sda`), which
supersedes the MacBook/Bitwarden key-split described in §3 below. See
`deploy/backup/README.md` for the as-built procedure and
`build_history/operations/DURABILITY_WORKSTREAM_B.md` for the ceremony
and drill record. Repo-push discipline (41 backlogged commits found and
pushed 2026-07-20) is recorded there as part of the durability posture.
Workstream C remains unstarted. **§3–§5 below are the superseded
original plan, retained as the predictive record; the DECISIONS.md
2026-07-20 entry and the README are authoritative for what was built.**

**STATUS: DRAFT.** This is an operations plan, not a spec: it proposes no
stop-line or contract changes and needs no M17-pattern ceremony. It still
touches the database that holds all durable state, so each workstream
ends with a verification record in `build_history/` and a `PROGRESS.md`
paragraph, per house convention. One governance note applies throughout:
**the database is personal data — it leaves the machine only encrypted,
and only by an explicit recorded decision.** The "autonomous egress"
stop line is about the harness, not about ops, but its spirit applies:
no cloud sync is configured here.

---

## 1. Workstream A — Migrate the database to peter-sys

The stack runs on peter-sys; the live DB still lives on the MacBook.
Until they converge, every durability property below protects the wrong
copy.

Plan:
1. Freeze writes on the MacBook: stop the harness process (worker
   drains per startup-recovery semantics — no special handling needed;
   that machinery exists and is tested).
2. Snapshot with `sqlite3 <db> ".backup '<file>'"` — a `.backup`-made
   file is consistent even against a WAL database; never copy the raw
   `*.db` + `-wal` pair of a live process.
3. Transfer over tailscale (already the trust fabric), verify with
   `PRAGMA integrity_check` and a row-count comparison per table on
   both sides.
4. Point the peter-sys harness at the migrated file; run the full
   offline suite, then the live smoke (`pytest -q -m live`) against the
   local llama.cpp units.
5. Regenerate the golden report on peter-sys and diff against the last
   MacBook-generated gates record — retrieval quality survives the
   move, proven, not assumed.
6. Rename the MacBook copy to `*.pre-migration.<date>` and stop the
   MacBook harness permanently. Two writable copies is the failure
   mode; this step is the point.
7. Record the migration (dates, checksums, gate diff) in
   `build_history/` and `PROGRESS.md`.

## 2. Workstream B — Backups with a proven restore

Backup that has never been restored is a hypothesis.

Plan:
1. A host-level script (peter-sys, systemd timer — this is ops tooling,
   not harness code, so the dependency allowlist is untouched):
   `sqlite3 ".backup"` to a dated file, `age`- or `gpg`-encrypted at
   rest, daily, retention 14 daily + 8 weekly.
2. Backups live on a second physical disk on peter-sys at minimum.
   Off-machine replication (e.g., to the MacBook, inverting today's
   direction) is the recorded-decision item flagged above — recommended,
   encrypted, over tailscale only.
3. **Restore drill, quarterly and before each phase gate**: restore the
   latest backup to a scratch path, run `PRAGMA integrity_check`, the
   offline suite, and the golden report against it. First drill's
   procedure and output recorded in `build_history/`; subsequent drills
   are a line in `PROGRESS.md`.
4. `check.sh` (the existing ops surface) gains: backup freshness
   (< 26 h), last-drill age, and encryption presence on every backup
   file.

## 3. Workstream C — Model upgrades as measured events

A GGUF swap silently changes extraction quality, decision validity, and
retrieval (if the embedder moves, it changes the vector space). The
upgrade protocol makes that visible before the new model serves:

1. **Before**: regenerate the golden report and gate metrics on the
   incumbent model; commit the numbers as the baseline.
2. Swap the model in the systemd unit on a *non-serving* port; run the
   live smoke suite and the golden/gates generation against it.
3. **Gate**: within agreed deltas of baseline (start with the §7 keep-
   threshold spirit: no gate regresses past its recorded threshold) →
   promote to the serving port. Regression → the swap does not happen,
   and the numbers go to `DECISIONS.md` either way.
4. **Embedding model swaps are heavier**: the vector index must be
   rebuilt (re-embed all memories — the embed job machinery already
   exists) and recall re-proven before serving. Never mix two embedders'
   vectors in one index.
5. Roll back by pointing the unit at the prior GGUF — kept on disk until
   the *next* upgrade completes its gate.

## 4. Sequencing

A first (everything else protects the live copy), then B immediately
after (the migrated DB gets a proven backup within days), C on the next
model-upgrade occasion. None of this waits for Phase 5 implementation
and none of it conflicts with it.
