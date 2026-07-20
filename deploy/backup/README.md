# Nous backups — Workstream B of OPERATIONS_DURABILITY.md

What this protects: `/var/lib/docker/volumes/nous_nous_data/_data/harness.db`
— the single file holding every memory, turn, receipt, and audit event.
Until this is enabled and drilled, that file has zero off-disk copies.

Design: daily WAL-safe snapshot via the sqlite backup API inside the
container (same sqlite build that writes the DB), `PRAGMA
integrity_check` before the snapshot counts, GPG public-key encryption
at rest (no plaintext ever persists), 14 daily + 8 weekly retention,
`Persistent=true` catch-up after downtime.

**Key split (recommended):** generate the keypair on the MacBook, store
the private key in Bitwarden, import only the *public* key on
peter-sys. peter-sys can then produce backups it cannot read — a
compromise of the host does not decrypt the archive. Consequence:
restore drills run on the MacBook.

## Setup (one time)

```sh
# 1. On the MacBook: generate and split the key.
#    Use "default" — it makes a signing primary plus an encryption subkey.
#    (ed25519 alone is sign-only and cannot be an encryption recipient.)
gpg --quick-generate-key "nous-backup" default default never
gpg --export-secret-keys --armor nous-backup   # -> Bitwarden, then wipe shell history
gpg --export --armor nous-backup > nous-backup.pub

# 2. On peter-sys: import the public key, set the recipient.
gpg --import nous-backup.pub
#    (edit Environment=NOUS_BACKUP_GPG_RECIPIENT in nous-backup.service
#     if you used a different key name)

# 3. Install and enable.
cp /root/nous/deploy/backup/nous-backup.{service,timer} /etc/systemd/system/
chmod +x /root/nous/deploy/backup/*.sh
systemctl daemon-reload
systemctl enable --now nous-backup.timer

# 4. Prove it immediately.
systemctl start nous-backup.service && ls -la /var/backups/nous/daily/
```

## Off-machine leg (MacBook pull, over tailscale only)

On the MacBook, daily (launchd or cron):

```sh
rsync -a --delete peter-sys:/var/backups/nous/ ~/nous-backups/
```

Pull-based on purpose: peter-sys holds no credential for the MacBook.
Encrypted bytes only cross the tailnet, satisfying the "leaves the
machine only encrypted, by recorded decision" rule — record the
decision in `DECISIONS.md` when enabling this leg.

## Restore drill — quarterly and before each phase gate

On the machine holding the private key:

```sh
NOUS_BACKUP_DIR=~/nous-backups ./nous-restore-drill.sh
```

Compare the printed row counts against the live DB; record the first
drill in `build_history/`, subsequent drills as a `PROGRESS.md` line.
A backup that has never been restored is a hypothesis.

## Freshness monitoring

`/var/backups/nous/last-success` holds the epoch of the last good run.
Alert (or just check) when it is older than 26 h. Wire into `check.sh`
per the durability draft.

## Also part of durability (not this script's job)

- **Push the git repo.** Specs, DECISIONS, and build_history are half
  the project's durable state; unpushed commits exist only on this
  disk. Push after every working session at minimum.
- The `sda` disk ("New Volume", NTFS) is untouched by this setup —
  inspect its contents before repurposing it as a third copy target.
- Secrets under `/secrets` are deliberately excluded: Bitwarden is
  their source of truth and re-materialization is the recovery path.
- `config.toml` and `docker-compose.yml` live in the repo; the
  pre-merge DB copy in the volume is historical, not a backup.
