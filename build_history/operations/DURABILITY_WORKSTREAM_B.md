# Durability Fixes — Findings, Implementation, Remaining Steps

- **Date:** 2026-07-20, on peter-sys
- **Trigger:** the project assessment named durability the single
  largest risk: every governance mechanism protected a database with
  zero off-disk copies.
- **Status:** repo durability fixed and verified; database backup
  tooling implemented and shipped; completion blocked on three
  operator acts (§4). Workstream B of `OPERATIONS_DURABILITY.md` is
  *tooled*, not yet *done* — done means the first restore drill has
  passed.

## 1. Findings (audit of 2026-07-20)

| Finding | Detail |
|---|---|
| Production DB | `/var/lib/docker/volumes/nous_nous_data/_data/harness.db`, 5.0 MB, live WAL. The repo-root `harness.db` is a 4 KB stray from a local run, not the database. |
| Existing "backup" | Only the pre-merge migration copy — same file system, same disk (`sdb`). Protects against nothing that kills the disk. |
| Repo state | 41 commits unpushed to `github.com:peterheo/nous.git` — every spec, DECISIONS entry, and build record since the first Phase 5 attach existed only on this machine. |
| Host tooling | `gpg` and `rsync` present; no `sqlite3` CLI, no `age` — which drove the in-container snapshot design (§3). |
| Second disk | `sda1` is NTFS, label "New Volume", contents unknown — deliberately untouched; repurposing it is a separate operator decision after inspection. |

## 2. Fix 1 — repo durability (done, verified)

All 41 backlogged commits plus this session's three (Phase 8–12
drafts, voice/mobile designs and spec, backup tooling) pushed to
`origin/main` (`8b03b3e..076cd3b`, 2026-07-20). Working tree clean at
push time.

**Discipline going forward:** push at the end of every working
session. The paper half of durable state — specs, DECISIONS,
build_history — is now protected only as long as pushing stays
habitual.

## 3. Fix 2 — database backups (tooled, in `deploy/backup/`)

Shipped in commit `076cd3b`: `nous-backup.sh`, `nous-backup.service`,
`nous-backup.timer`, `nous-restore-drill.sh`, `README.md`.

Design decisions, recorded with their reasons:

- **Snapshot inside the container** via Python's sqlite backup API:
  WAL-safe against the live writer, and it uses the exact SQLite
  build that writes the database (the host has no `sqlite3` CLI, and
  installing one would add a second SQLite version to the trust
  chain). A snapshot failing `PRAGMA integrity_check` is deleted and
  the run fails loudly — a corrupt backup is worse than a missing one.
- **Encryption is mandatory, public-key, with the private key
  off-machine**: the script refuses to run without a recipient; the
  keypair is generated on the MacBook with the private key in
  Bitwarden and only the public key imported on peter-sys. peter-sys
  produces backups it cannot read — host compromise does not read the
  archive. Consequence, accepted: restore drills run where the
  private key lives.
- **Off-machine replication is pull-based** (MacBook `rsync` over
  tailscale): peter-sys holds no credential toward the MacBook, and
  only encrypted bytes cross the tailnet — satisfying the
  `OPERATIONS_DURABILITY.md` governance note ("leaves the machine
  only encrypted, and only by an explicit recorded decision"; the
  enabling `DECISIONS.md` entry is operator step 3 below).
- **Retention 14 daily + 8 weekly; daily 03:30 UTC;
  `Persistent=true`** so downtime produces a catch-up run, not a gap.
- **Freshness marker** `/var/backups/nous/last-success` for the
  `check.sh` wiring the durability draft calls for (alert > 26 h).
- **Excluded, with reasons:** `/secrets` (Bitwarden is the source of
  truth; re-materialization is the recovery path), `config.toml` and
  compose files (in the pushed repo), the NTFS disk (unknown
  contents).

## 4. Remaining operator steps (the fix is not done until §5 passes)

1. **Key ceremony:** generate `nous-backup` keypair on the MacBook;
   private key → Bitwarden; import the public key on peter-sys
   (commands in `deploy/backup/README.md`).
2. **Enable:** copy units to `/etc/systemd/system`, `systemctl enable
   --now nous-backup.timer`, run one backup immediately and confirm
   the encrypted file and `last-success` marker.
3. **Off-machine leg:** MacBook daily `rsync` pull; record the
   encrypted-off-machine decision in `DECISIONS.md`.
4. **First restore drill** (§5) — on passing, mark Workstream B done
   in `OPERATIONS_DURABILITY.md` and record the drill here.

## 5. Restore procedures

**Drill (quarterly, and before each phase gate):**
`nous-restore-drill.sh` on the machine holding the private key —
decrypts the newest snapshot, requires `integrity_check = ok`, prints
per-table row counts for comparison against live. First drill's output
belongs in this file; later drills are a `PROGRESS.md` line.

**Production restore (disk death or corruption):**

1. Provision the host; install Docker; clone the repo (config and
   compose come with it); re-materialize `/secrets` from Bitwarden.
2. Decrypt the newest surviving snapshot (MacBook holds both the
   copies and the key): `gpg -o harness.db -d <snapshot>.gpg`.
3. Place as `harness.db` in the `nous_nous_data` volume; start the
   container; run `pytest -q` offline suite and a live smoke; compare
   table counts against the drill record.
4. Recovery point: ≤ 24 h of conversation/memory (the accepted RPO at
   daily cadence); recovery time: however long host provisioning
   takes — the data path itself is minutes.

## 6. Out of scope here

Workstream C (model-upgrade gating) is untouched. `check.sh`
freshness wiring is follow-up. A Phase 12 `governance_watch` row for
backup freshness is a natural fit if that draft is ever ratified —
noted so the thought is not lost, binding nothing.
