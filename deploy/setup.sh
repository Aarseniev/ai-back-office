#!/usr/bin/env bash
# Creates .env with fresh random passwords. Safe to run twice: it never overwrites an .env.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && { echo ".env already exists, nothing changed."; exit 0; }
umask 077
cp .env.example .env
for name in POSTGRES_PASSWORD OFFICE_PASSWORD; do
  sed -i "s/^$name=.*/$name=$(openssl rand -hex 24)/" .env
done
mkdir -p secrets && chmod 755 secrets
echo "Created .env with new passwords. Now open it and fill in DOMAIN, COMPANY and ANTHROPIC_API_KEY."
