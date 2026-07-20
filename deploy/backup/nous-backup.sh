#!/usr/bin/env bash
# Nous database backup — OPERATIONS_DURABILITY.md Workstream B.
# WAL-safe snapshot via the sqlite backup API inside the container,
# integrity-checked before it counts, GPG-encrypted at rest, pruned
# retention. Refuses to run without an encryption recipient: no
# plaintext copy of the database ever persists outside the live volume.
set -euo pipefail

RECIPIENT="${NOUS_BACKUP_GPG_RECIPIENT:?set NOUS_BACKUP_GPG_RECIPIENT to the backup key id (private key lives off-machine)}"
DEST="${NOUS_BACKUP_DIR:-/var/backups/nous}"
CONTAINER="${NOUS_CONTAINER:-nous}"
VOLUME="${NOUS_VOLUME:-nous_nous_data}"
KEEP_DAILY="${NOUS_KEEP_DAILY:-14}"
KEEP_WEEKLY="${NOUS_KEEP_WEEKLY:-8}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
mkdir -p "$DEST/daily" "$DEST/weekly"

# Snapshot + integrity check inside the container: the backup API is safe
# against a live WAL writer, and this uses the exact sqlite build that
# writes the database. A snapshot that fails integrity_check is deleted
# and the run fails loudly.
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
OUT="$DEST/daily/harness-$STAMP.db.gpg"
gpg --batch --yes --trust-model always -r "$RECIPIENT" -o "$OUT" \
  --encrypt "$VOL_PATH/backup.tmp"
rm -f "$VOL_PATH/backup.tmp"

# Sunday's snapshot also joins the weekly series.
if [ "$(date -u +%u)" = "7" ]; then
  cp -p "$OUT" "$DEST/weekly/"
fi

# Retention: newest KEEP_DAILY dailies, KEEP_WEEKLY weeklies.
ls -1t "$DEST"/daily/*.gpg 2>/dev/null | tail -n +$((KEEP_DAILY + 1)) | xargs -r rm -f
ls -1t "$DEST"/weekly/*.gpg 2>/dev/null | tail -n +$((KEEP_WEEKLY + 1)) | xargs -r rm -f

date -u +%s > "$DEST/last-success"
echo "backup ok: $OUT ($(stat -c%s "$OUT") bytes)"
