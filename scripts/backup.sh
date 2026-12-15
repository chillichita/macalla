#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR=/mnt/backup/macalla-backup
RECIPIENT_FILE="$HOME/macalla-recipient.txt"
PROJECT_DIR="$HOME/apps/macalla"
KEEP=14

if ! mountpoint -q /mnt/backup; then
  echo "ERROR: /mnt/backup не примонтирован" >&2
  exit 1
fi

cd "$PROJECT_DIR"
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$BACKUP_DIR/macalla-$STAMP.dump.age"
TMP="$OUT.partial"
trap 'rm -f "$TMP"' EXIT

docker compose -f docker-compose.yml exec -T postgres \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  | age -R "$RECIPIENT_FILE" -o "$TMP"

if [ ! -s "$TMP" ]; then
  echo "ERROR: пустой файл бэкапа" >&2
  exit 1
fi

mv "$TMP" "$OUT"
echo "OK: $OUT"

ls -1t "$BACKUP_DIR"/macalla-*.dump.age | tail -n +$((KEEP+1)) | xargs -r rm --
