#!/usr/bin/env bash
# Saves the database into backups/ and keeps the last 14 files. For crontab: 15 3 * * * /opt/ai-back-office/deploy/backup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
file=backups/$(date +%Y-%m-%d-%H%M%S).dump
docker compose exec -T db pg_dump -U postgres -d office -Fc > "$file.part"
[ -s "$file.part" ]
mv "$file.part" "$file"
ls -1t backups/*.dump | tail -n +15 | xargs -r rm --
echo "Saved $file"
