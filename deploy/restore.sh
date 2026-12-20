#!/usr/bin/env bash
# Puts a backup back: bash deploy/restore.sh backups/FILE.dump
set -euo pipefail
cd "$(dirname "$0")/.."
[ -s "${1:-}" ] || { echo "Which file? For example: bash deploy/restore.sh backups/2026-12-20-031500.dump"; exit 1; }
docker compose exec -T db pg_restore --list < "$1" > /dev/null
docker compose stop app
docker compose exec -T db pg_restore -U postgres -d office --clean --if-exists --single-transaction < "$1"
docker compose up -d
echo "Restored $1"
