#!/usr/bin/env bash
# Restore drill — a backup that has never been restored is a hypothesis.
# Runs on peter-sys against the second-disk copy (the one that survives a
# root-disk failure). Copies the newest snapshot to scratch, proves
# integrity, and prints per-table row counts for comparison against the
# live database. Quarterly, and before each phase gate.
set -euo pipefail

DEST="${NOUS_BACKUP_DIR:-/mnt/backup-disk/nous-backups}"
LATEST="$(ls -1t "$DEST"/daily/*.db | head -1)"
SCRATCH="$(mktemp -d)"
trap 'rm -rf "$SCRATCH"' EXIT

echo "drilling: $LATEST"
cp "$LATEST" "$SCRATCH/restored.db"

python3 - "$SCRATCH/restored.db" <<'PY'
import sqlite3
import sys

db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
check = db.execute("PRAGMA integrity_check").fetchone()
if check != ("ok",):
    print(f"integrity_check FAILED: {check}", file=sys.stderr)
    sys.exit(1)
tables = [
    row[0]
    for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
]
width = max(len(t) for t in tables)
for table in tables:
    # Virtual tables (e.g. the vec0 embedding index) need their extension
    # registered to query. A bare python3 has no sqlite-vec, so count what
    # we can and mark the rest; the virtual table's real rows live in plain
    # shadow tables that are counted above. integrity_check already
    # validated the whole file.
    try:
        count = db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
    except sqlite3.OperationalError as exc:
        count = f"n/a ({exc})"
    print(f"{table:<{width}}  {count}")
print("integrity_check: ok")
PY

echo "drill ok — record the date and row counts in PROGRESS.md"
