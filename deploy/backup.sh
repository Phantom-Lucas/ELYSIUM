#!/bin/sh
set -eu
# Run from the project root. BACKUP_DIR must point to a protected destination on another host/mount.
: "${BACKUP_DIR:?Set BACKUP_DIR to a protected backup destination}"
umask 077
stamp=$(date -u +%Y%m%dT%H%M%SZ)
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$BACKUP_DIR/elysium-$stamp.dump"
# Transfer encrypted backups according to the operator's retention policy (maximum 30 days).
