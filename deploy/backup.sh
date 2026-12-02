#!/usr/bin/env bash
# Nightly PostgreSQL backup (cron: 15 2 * * * /opt/dualtrade/deploy/backup.sh). Keeps 14 days.
set -euo pipefail
DIR=${BACKUP_DIR:-/var/backups/dualtrade}
mkdir -p "$DIR"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
docker compose -f "$(dirname "$0")/docker-compose.yml" exec -T postgres \
  pg_dump -U dualtrade -Fc dualtrade > "$DIR/dualtrade_$STAMP.dump"
find "$DIR" -name 'dualtrade_*.dump' -mtime +14 -delete
# Copy off-site (example): aws s3 cp "$DIR/dualtrade_$STAMP.dump" s3://your-bucket/dualtrade/
echo "backup ok: $DIR/dualtrade_$STAMP.dump"
