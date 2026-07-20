# Durability Fixes — Findings, Implementation, Remaining Steps

- **Date:** 2026-07-20, on peter-sys
- **Trigger:** the project assessment named durability the single
  largest risk: every governance mechanism protected a database with
  zero off-disk copies.
- **Status: DONE (2026-07-20).** Repo durability fixed and verified;
  backup tooling validated against the live database (§6) after fixing
  three defects; then the operator changed the architecture — everything
  on peter-sys, internal second disk as the durable target, plaintext and
  on-machine only (DECISIONS.md 2026-07-20) — and the ceremony completed:
  timer enabled, two-disk copies verified, mount-guard verified, and the
  first restore drill passed on peter-sys (§7). Workstream B of
  `OPERATIONS_DURABILITY.md` is *done*. Note: §4's "remaining operator
  steps" and §6's closing residual both assumed the superseded MacBook
  key-split and no longer apply; §7 is the authoritative completion record.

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

## 6. Tooling validation (2026-07-20) — three defects found and fixed

Ran the full backup→restore path against the live 5.3 MB database using a
**disposable throwaway GPG key generated and destroyed on peter-sys** (no
production backup was ever encrypted to it, so the key-split security
property is unaffected). This was a tooling proof, not the production
ceremony. It exposed three defects that each made the shipped scripts
non-functional as written:

1. **README key command was invalid.** `gpg --quick-generate-key
   "nous-backup" ed25519 cert,encrypt` fails with "Wrong key usage":
   ed25519 is sign-only and cannot be an encryption recipient. Fixed to
   `default default never` (signing primary + `cv25519` encryption
   subkey). Without this, operator step 1 could not be completed.
2. **`nous-backup.sh` snapshot was a silent no-op.** The snapshot ran
   `docker exec "$CONTAINER" python3 - <<'PY'` with no `-i`, so the
   heredoc never reached the container's stdin; `python3 -` read EOF, did
   nothing, exited 0, and the script then failed encrypting a
   `backup.tmp` that was never created. The script as shipped **could not
   produce a backup at all.** Fixed by adding `-i` to the `docker exec`.
3. **`nous-restore-drill.sh` crashed on the vec0 virtual table.** Its
   row-count loop did `SELECT count(*)` over every table including the
   `memories_vec` sqlite-vec virtual table, which needs the extension
   registered. Drills run on the MacBook (no `sqlite-vec`), so the drill
   would always crash with `no such module: vec0`. Fixed to catch
   `OperationalError` per table and print `n/a (...)`; the virtual
   table's real rows live in plain shadow tables that are counted, and
   `integrity_check` already validates the whole file.

After the fixes: backup produced a 397 KB encrypted archive (confirmed
not plaintext — no SQLite header in the ciphertext); the restore drill
decrypted it, reported `integrity_check: ok`, and printed row counts that
matched the live database (turns 14, memories 57, events 1646, actions
81), with `memories_vec` correctly shown as `n/a`. The disposable key was
deleted and all scratch artifacts removed; no `/var/backups/nous` and no
systemd timer were created, since installing them carries the production
key and is operator step 2.

**Residual for the operator ceremony:** the fixes are verified only on
peter-sys with a local key. The genuinely-untested leg is decryption with
the *real* private key on the MacBook (GPG interop is standard, but the
first real drill is still the acceptance criterion in §5). The MacBook
must have a `python3` with `sqlite3` for the drill script; `sqlite-vec` is
not required (fix #3).

## 7. Completed on peter-sys — architecture change, ceremony, drill (2026-07-20)

The operator directed that the whole ceremony run on peter-sys (no MacBook)
with the internal second disk as the durable target. Setting up the key
surfaced the crux: a decryption key on peter-sys dies with the root disk it
protects, and its only durable home would be the second disk next to the
ciphertext — where encryption protects nothing against physical theft. Put to
the operator, who chose **plaintext, on-machine only** (DECISIONS.md
2026-07-20). The scripts were reworked accordingly and the throwaway/real GPG
keys deleted.

**Fourth defect found and fixed during the ceremony:** the retention step
(`ls -1t .../*.db | tail | xargs rm`) aborts under `set -euo pipefail` when a
series is empty (the glob matches nothing, `ls` exits non-zero). This killed
the run *after* writing the snapshot but *before* the freshness marker and
mirror — latent in the original too (§6's validation created the archive but
never wrote `last-success`); as a systemd unit it became a hard failure. Fixed
by wrapping both retention pipelines in `{ …; } || true`.

**As-built and verified:**

- **Second disk:** `sda` (Seagate 1TB, NTFS "New Volume") holds ~750 GB of
  unrelated personal data (a 411 GB PCTransImage, games, videos), 183 GB free.
  Mounted read-only first to inspect; then added to `/etc/fstab` by UUID
  (`4002AC5E02AC5AA4`, `ntfs-3g,nofail,x-systemd.device-timeout=10`) at
  `/mnt/backup-disk`. Backups live in a dedicated `nous-backups/` subdir; the
  existing data was never touched and no reformat was done.
- **Two copies, two physical disks:** primary `/var/backups/nous` on `sdb`,
  mirror `/mnt/backup-disk/nous-backups` on `sda`, kept identical by
  `rsync -a --delete`. `df` confirmed the mirror resolves to `/dev/sda1` and
  the primary to `/dev/sdb4`.
- **Mount guard:** the mirror step refuses (`exit 1`) if `/mnt/backup-disk`
  is not a mountpoint. Verified by running the script directly while
  unmounted: it refused with a clear message and wrote no copy onto the bare
  `sdb` mountpoint. `RequiresMountsFor=/mnt/backup-disk` on the service makes
  systemd auto-mount the disk for the scheduled run (defense in depth), so the
  guard is the backstop for manual runs.
- **Timer:** `nous-backup.timer` enabled, `03:30 UTC`, `Persistent=true`.
- **First restore drill (acceptance criterion):** ran on peter-sys against the
  second-disk copy — `integrity_check: ok`, row counts matching live at drill
  time (turns 14, memories 57, events 1790, actions 87, tasks 41, plans 42);
  `memories_vec` shown `n/a` (vec0 not loaded), its rows present in the counted
  shadow tables.

**Residuals accepted (RISKS.md sensitivity row, updated 2026-07-20):**
whole-machine loss destroys both copies (no off-site copy); plaintext at rest
(physical theft/disposal exposure); both copies locally writable (a root
compromise can delete both — the superseded MacBook pull model resisted this).
Moving to any off-machine target re-imposes encryption.

## 8. Out of scope here

Workstream C (model-upgrade gating) is untouched. `check.sh`
freshness wiring is follow-up. A Phase 12 `governance_watch` row for
backup freshness is a natural fit if that draft is ever ratified —
noted so the thought is not lost, binding nothing.
