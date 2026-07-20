#!/usr/bin/env bash
# Nous database backup — OPERATIONS_DURABILITY.md Workstream B.
# WAL-safe snapshot via the sqlite backup API inside the container,
# integrity-checked before it counts, written as a plaintext snapshot to a
# primary dir on the root disk and mirrored to a second physical disk.
#
# Plaintext by recorded operator decision (2026-07-20, DECISIONS.md): the
# key ceremony and everything else run on peter-sys, the durable copy lives
# on the internal second disk, and the copies never leave the machine — so
# encryption bought no confidentiality (the key would have to sit on the
# same disk to stay restorable after a root-disk failure). Accepted
# exposure: physical theft or undestroyed disposal of a disk.
set -euo pipefail

DEST="${NOUS_BACKUP_DIR:-/var/backups/nous}"
MIRROR_MNT="${NOUS_BACKUP_MIRROR_MNT:-/mnt/backup-disk}"
MIRROR="$MIRROR_MNT/nous-backups"
CONTAINER="${NOUS_CONTAINER:-nous}"
VOLUME="${NOUS_VOLUME:-nous_nous_data}"
KEEP_DAILY="${NOUS_KEEP_DAILY:-14}"
KEEP_WEEKLY="${NOUS_KEEP_WEEKLY:-8}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
mkdir -p "$DEST/daily" "$DEST/weekly"

# Snapshot + integrity check inside the container: the backup API is safe
# against a live WAL writer, and this uses the exact sqlite build that
# writes the database. -i is required so the heredoc reaches the
# container's stdin. A snapshot that fails integrity_check is deleted and
# the run fails loudly — a corrupt backup is worse than a missing one.
docker exec -i "$CONTAINER" python3 - <<'PY'
import os
import sqlite3
import sys

src = sqlite3.connect("file:/data/harness.db?mode=ro", uri=True)
dst = sqlite3.connect("/data/backup.tmp")
try:
    src.backup(dst)
    row = dst.execute("PRAGMA integrity_check").fetchone()
finally:
    dst.close()
    src.close()
if row != ("ok",):
    os.unlink("/data/backup.tmp")
    print(f"integrity_check failed: {row}", file=sys.stderr)
    sys.exit(1)
PY

VOL_PATH="$(docker volume inspect "$VOLUME" --format '{{.Mountpoint}}')"
OUT="$DEST/daily/harness-$STAMP.db"
mv "$VOL_PATH/backup.tmp" "$OUT"

# Sunday's snapshot also joins the weekly series.
if [ "$(date -u +%u)" = "7" ]; then
  cp -p "$OUT" "$DEST/weekly/"
fi

# Retention on the primary: newest KEEP_DAILY dailies, KEEP_WEEKLY weeklies.
# `|| true` so an empty series (glob matches nothing -> ls exits non-zero
# under pipefail) does not abort the run before the mirror and freshness
# marker.
{ ls -1t "$DEST"/daily/*.db 2>/dev/null | tail -n +$((KEEP_DAILY + 1)) | xargs -r rm -f; } || true
{ ls -1t "$DEST"/weekly/*.db 2>/dev/null | tail -n +$((KEEP_WEEKLY + 1)) | xargs -r rm -f; } || true

# Mirror to the second physical disk — the copy that survives the root disk
# dying. Refuse if the disk is not actually mounted, so a missing mount can
# never make us write the "durable" copy back onto the root disk under an
# empty mountpoint (a silent single-disk-of-failure regression).
if ! mountpoint -q "$MIRROR_MNT"; then
  echo "second-disk mirror target $MIRROR_MNT is not mounted — refusing to write a fake durable copy" >&2
  exit 1
fi
mkdir -p "$MIRROR"
rsync -a --delete "$DEST"/ "$MIRROR"/

date -u +%s > "$DEST/last-success"
echo "backup ok: $OUT ($(stat -c%s "$OUT") bytes); mirrored to $MIRROR"
