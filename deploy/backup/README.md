# Nous backups — Workstream B of OPERATIONS_DURABILITY.md

What this protects: `/var/lib/docker/volumes/nous_nous_data/_data/harness.db`
— the single file holding every memory, turn, receipt, and audit event.

**Status: enabled and drilled on peter-sys (2026-07-20).** Architecture set
by operator decision (DECISIONS.md 2026-07-20): everything runs on peter-sys,
the durable target is the internal second disk, and backups are plaintext and
on-machine only. This supersedes the earlier MacBook/Bitwarden key-split.

## Design

Daily WAL-safe snapshot via the sqlite backup API **inside** the container
(same sqlite build that writes the DB), `PRAGMA integrity_check` before the
snapshot counts, then two plaintext copies on two physical disks:

- **Primary:** `/var/backups/nous` on the root disk (`sdb`).
- **Mirror:** `/mnt/backup-disk/nous-backups` on the internal second disk
  (`sda`) — the copy that survives the root disk dying.

Retention 14 daily + 8 weekly; timer at 03:30 UTC with `Persistent=true`
(catch-up after downtime). The mirror step **refuses to run unless the second
disk is mounted**, so a missing mount can never write a fake "durable" copy
back onto the root disk.

**Plaintext, by recorded decision.** The copies never leave the machine, so no
encryption is used and there is no key to lose or to strand on a dead disk.
Accepted exposure: whole-machine loss (theft/fire) destroys both copies, and
physical theft or undestroyed disposal of a disk exposes personal data at rest.
Moving to any off-machine/cloud target re-imposes encryption (reopen the
RISKS.md sensitivity row).

## Setup (one time) — already done on peter-sys

```sh
# 1. Mount the second disk by UUID, read-write, non-fatal at boot.
#    (blkid /dev/sda1 -> UUID; the "New Volume" NTFS disk.)
echo 'UUID=<uuid>  /mnt/backup-disk  ntfs-3g  defaults,nofail,x-systemd.device-timeout=10  0  0' >> /etc/fstab
systemctl daemon-reload && mount /mnt/backup-disk
mkdir -p /mnt/backup-disk/nous-backups        # dedicated subdir; existing disk data untouched

# 2. Install and enable.
cp /root/nous/deploy/backup/nous-backup.{service,timer} /etc/systemd/system/
chmod +x /root/nous/deploy/backup/*.sh
systemctl daemon-reload
systemctl enable --now nous-backup.timer

# 3. Prove it immediately.
systemctl start nous-backup.service
ls -la /var/backups/nous/daily/ /mnt/backup-disk/nous-backups/daily/
```

## Restore drill — quarterly and before each phase gate

Runs on peter-sys against the second-disk copy (the one that survives a root
disk failure):

```sh
./nous-restore-drill.sh
```

It copies the newest snapshot to scratch, proves `integrity_check`, and prints
per-table row counts. Compare against the live DB; record the first drill in
`build_history/`, later drills as a `PROGRESS.md` line. The `memories_vec`
vec0 virtual table shows `n/a` without the sqlite-vec extension — expected; its
rows live in the plain shadow tables that are counted. A backup that has never
been restored is a hypothesis.

## Production restore (disk death or corruption)

1. If `sdb` died: provision/repair the host, install Docker, clone the repo
   (config and compose come with it), re-materialize `/secrets` from Bitwarden.
2. Copy the newest snapshot from the surviving disk — `/mnt/backup-disk/nous-backups/daily/`
   if `sdb` died, or `/var/backups/nous/daily/` if `sda` died — to `harness.db`
   in the `nous_nous_data` volume.
3. Start the container; run `pytest -q` offline and a live smoke; compare table
   counts against the drill record.
4. Recovery point: ≤ 24 h at daily cadence.

## Freshness monitoring

`/var/backups/nous/last-success` holds the epoch of the last good run. Alert
when older than 26 h. Wire into `check.sh` per the durability draft.

## Also part of durability (not this script's job)

- **Push the git repo.** Specs, DECISIONS, and build_history are half the
  project's durable state; push after every working session at minimum.
- Secrets under `/secrets` are excluded: Bitwarden is their source of truth and
  re-materialization is the recovery path.
- `config.toml` and `docker-compose.yml` live in the repo.
- There is no off-site copy by design — see the accepted residuals above.
