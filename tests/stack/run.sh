#!/usr/bin/env bash
# The whole installation in Docker, as in the README. Use an empty machine: it creates .env and deletes the volumes at the end.
# Claude is a small stand-in here, so no key is needed.
set -euo pipefail
cd "$(dirname "$0")/../.."
[ -f .env ] && { echo "Not here: there is already an .env."; exit 1; }
step() { echo "== $*"; }
check() { python tests/stack/check.py "$@"; }
office() { docker compose exec -T app python -m office.cli "$@" < /dev/null; }
step setup; bash deploy/setup.sh
sed -i 's/^DOMAIN=.*/DOMAIN=localhost/; s/^ANTHROPIC_API_KEY=.*/ANTHROPIC_API_KEY=stand-in/' .env
echo "ANTHROPIC_BASE_URL=http://$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}'):9911" >> .env
python tests/stack/claude.py &
trap 'code=$?; kill %1; [ $code = 0 ] || docker compose logs --tail 60; docker compose down -v >/dev/null 2>&1; rm -f .env; exit $code' EXIT
docker compose up -d --build --quiet-pull --wait app caddy
office add-user dana@cobblewick.example "Dana Whitlock" all | tee out.txt
export PASSWORD=$(sed -n 's/^Password: //p' out.txt); rm out.txt
for _ in $(seq 30); do curl -sk https://localhost/healthz | grep -q ok && break; sleep 1; done
step "upload, read, approve, download"; check all
step "the password is not in the logs"; ! docker compose logs app | grep -F "$PASSWORD"
step "database restarts"; docker compose restart db; sleep 3; check read
step "backup and restore"; bash deploy/backup.sh; docker compose exec -T db psql -qU postgres office -c "delete from office.documents"; check empty
bash deploy/restore.sh "$(ls backups/*.dump | tail -1)"; docker compose up -d --wait app; check read
step "start again from nothing but the volumes"; docker compose down; docker compose up -d --wait app caddy; check read
step "a blocked person is out at once"; office block dana@cobblewick.example; check blocked
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}'
echo "ALL STACK CHECKS PASSED"
