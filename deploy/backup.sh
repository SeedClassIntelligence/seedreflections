#!/usr/bin/env bash
# Consistent backup of the SeedReflections data into /var/backups/seedreflections.
# Full mode (default, nightly cron): databases + uploaded source files & blobs (fast gzip level 1).
# Fast mode (--db-only, pre-deploy): consistent SQLite databases only.
# Optional --if-stale-hours N: skip duplicate backup if a verified backup newer than N hours exists.
# Keeps 30 days.
set -euo pipefail
APP=/opt/seedreflections
# Explicit opt-in only. Never fill a small disk or prune old snapshots when
# the configured remote backup fails. Pre-deploy checks take a full set too.
if [ -f /opt/sr-r2/enabled ]; then
  umask 077
  cd /opt/sr-r2
  /usr/bin/python3 -B /opt/sr-r2/r2_nightly.py nightly | tee -a /var/backups/seedreflections/r2-receipts.jsonl
  exit 0
fi
OUT=/var/backups/seedreflections
DB_ONLY=0
STALE_HOURS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --db-only) DB_ONLY=1; shift ;;
    --if-stale-hours) STALE_HOURS="${2:-0}"; shift 2 ;;
    *) shift ;;
  esac
done
mkdir -p "$OUT"; chmod 700 "$OUT"
if [ "$STALE_HOURS" -gt 0 ] 2>/dev/null; then
  RECENT="$(find "$OUT" -maxdepth 1 -name 'seedreflections-*.tar.gz' -mmin "-$((STALE_HOURS * 60))" -size +0c | sort | tail -n 1 || true)"
  if [ -n "$RECENT" ]; then
    echo "Recent verified backup (<${STALE_HOURS}h) already present: $RECENT ($(du -h "$RECENT" | cut -f1)) — skipping duplicate pre-deploy backup."
    exit 0
  fi
fi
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
