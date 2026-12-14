#!/usr/bin/env bash
# Consistent backup of the SeedReflections data into /var/backups/seedreflections.
# Full mode (default, nightly cron): databases + uploaded source files & blobs (fast gzip level 1).
# Fast mode (--db-only, pre-deploy): consistent SQLite databases only (finishes in seconds).
# Keeps 30 days.
set -euo pipefail
APP=/opt/seedreflections
OUT=/var/backups/seedreflections
DB_ONLY=0
if [ "${1:-}" = "--db-only" ]; then
  DB_ONLY=1
fi
mkdir -p "$OUT"; chmod 700 "$OUT"
if [ "$DB_ONLY" -eq 1 ]; then
  FILE="$OUT/seedreflections-db-$(date +%Y%m%d-%H%M%S).tar.gz"
  SNAP_ARGS=(/data --db-only --compresslevel 1)
else
  FILE="$OUT/seedreflections-$(date +%Y%m%d-%H%M%S).tar.gz"
  SNAP_ARGS=(/data --compresslevel 1)
fi
trap 'rm -f "$FILE.partial"' ERR INT TERM
cd "$APP"
docker compose -f docker-compose.prod.yml exec -T seed-reflections python deploy/backup_snapshot.py "${SNAP_ARGS[@]}" > "$FILE.partial"
gzip -t "$FILE.partial"
mv "$FILE.partial" "$FILE"
trap - ERR INT TERM
find "$OUT" -name 'seedreflections-*.tar.gz' -mtime +30 -delete
echo "Backup written: $FILE ($(du -h "$FILE" | cut -f1))"
