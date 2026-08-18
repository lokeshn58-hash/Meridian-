#!/usr/bin/env bash
# Back up everything that is not reproducible from the repo: the SQLite
# database (runs, evidence, scores, OTA captures), the config overrides and the
# generated reports.
#
#   ./deploy/backup.sh [destination-dir]
set -euo pipefail

cd "$(dirname "$0")/.."
DEST="${1:-backups}"
DATA_DIR="${PROPERTYAUDIT_DATA_DIR:-backend/var}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST"

[ -d "$DATA_DIR" ] || { echo "No data directory at $DATA_DIR"; exit 1; }

ARCHIVE="$DEST/propertyaudit-$STAMP.tar.gz"

# Checkpoint the WAL first so the copied .db is complete on its own.
if [ -f "$DATA_DIR/propertyaudit.db" ] && command -v sqlite3 >/dev/null; then
    sqlite3 "$DATA_DIR/propertyaudit.db" "PRAGMA wal_checkpoint(TRUNCATE);" >/dev/null || true
fi

tar -czf "$ARCHIVE" -C "$(dirname "$DATA_DIR")" "$(basename "$DATA_DIR")"
echo "wrote $ARCHIVE ($(du -h "$ARCHIVE" | cut -f1))"
echo "restore with:  tar -xzf $ARCHIVE -C $(dirname "$DATA_DIR")"

# For a Docker deployment the same data lives in the named volume:
#   docker run --rm -v propertyaudit_audit-data:/data -v "$PWD/backups":/backup \
#       alpine tar -czf /backup/propertyaudit-$STAMP.tar.gz -C /data .
