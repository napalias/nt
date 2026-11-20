#!/usr/bin/env bash
# Run tests and tools against THIS checkout (the main repo or a git worktree of it), without
# touching the long-running containers, which only ever mount the main checkout.
#
#   bash scripts/wt.sh backend pytest -q                  backend tests (own throwaway test DB)
#   bash scripts/wt.sh backend ruff check .               any command in the backend image
#   bash scripts/wt.sh backend python manage.py makemigrations --check --dry-run
#   bash scripts/wt.sh scrapers python -m unittest discover -s tests
#   bash scripts/wt.sh openapi                            regenerate frontend/src/lib/api/schema.d.ts
#   bash scripts/wt.sh frontend pnpm check                any command in the frontend (node) image
#   bash scripts/wt.sh frontend pnpm build
#
#   bash scripts/wt.sh up                                 private copy of the app for this checkout:
#                                                         throwaway DB (migrated), backend and
#                                                         frontend dev servers, no host ports
#   bash scripts/wt.sh app python manage.py shell -c ...  run a command in that private backend
#   bash scripts/wt.sh shot /listings out.png [--mobile] [--tablet] [--full] [--wait MS]
#                                                         screenshot a page of the private frontend
#                                                         into .shots/out.png (read the PNG to see it)
#   bash scripts/wt.sh logs backend|frontend              last lines of a private server's log
#   bash scripts/wt.sh down                               stop the private servers
#
# Each checkout gets its own database name (realestate_<slug>), so pytest's test database is
# test_realestate_<slug> and parallel worktrees never share one. The real `realestate`
# database is never used here, and the AI keys from .env are blanked, so no test can make a
# paid call. Needs only postgres and redis up: `docker compose up -d postgres redis`.
#
# WT_PIP="rapidfuzz>=3.10 other" installs extra packages for that one run (a dependency added
# to pyproject.toml that the shared image does not have yet). Never rebuild the shared images
# from a worktree: other checkouts are using them.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
main="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
slug="$(basename "$root" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9\n' '_' | cut -c1-40)"
# Container names double as hostnames, and Django rejects a Host with an underscore.
host="$(printf %s "$slug" | tr _ -)"
network="nt_default"
db_url="postgis://postgres:postgres@postgres:5432/realestate_${slug}"

suite="${1:-}"
[ -n "$suite" ] && shift

if ! docker network inspect "$network" >/dev/null 2>&1; then
  echo "Network $network is missing: run 'docker compose up -d postgres redis' in $main" >&2
  exit 1
fi

# Common: the main checkout's .env (its values are never printed), AI keys blanked.
common=(--rm --network "$network" --env-file "$main/.env"
  -e "DATABASE_URL=$db_url" -e ANTHROPIC_API_KEY= -e TYPESAFE_API_KEY= -e JEV_MODE=off)

with_pip() {
  # Prefix the command with a pip install when WT_PIP is set.
  if [ -n "${WT_PIP:-}" ]; then
    printf 'pip install -q %s && ' "$WT_PIP"
  fi
}

case "$suite" in
  backend)
    [ $# -gt 0 ] || set -- pytest -q
    docker run "${common[@]}" -v "$root/backend:/app" -w /app nt-backend \
      sh -c "$(with_pip)exec \"\$@\"" sh "$@"
    ;;
  scrapers)
    [ $# -gt 0 ] || set -- python -m unittest discover -s tests
    docker run "${common[@]}" -e PYTHONPATH=/backend \
      -v "$root/scrapers:/app" -v "$root/backend:/backend" -w /app nt-scraper_worker \
      sh -c "$(with_pip)exec \"\$@\"" sh "$@"
    ;;
  openapi)
    # The API schema straight from Django (no running server), then the generated types.
    docker run "${common[@]}" -v "$root/backend:/app" -w /app nt-backend \
      sh -c "$(with_pip)python -c \"
import json, django
django.setup()
from config.urls import api
print(json.dumps(api.get_openapi_schema()))
\"" >"$root/frontend/.openapi.json"
    "$0" frontend pnpm exec openapi-typescript .openapi.json -o src/lib/api/schema.d.ts
    rm -f "$root/frontend/.openapi.json"
    ;;
  frontend)
    [ $# -gt 0 ] || set -- pnpm check
    # node_modules lives in a per-checkout volume, so installs never collide.
    docker run --rm -e CI=1 -v "$root/frontend:/app" -v "nt_wt_node_modules_${slug}:/app/node_modules" \
      -w /app node:20-alpine \
      sh -c 'corepack enable >/dev/null 2>&1 && pnpm install --frozen-lockfile --silent && exec "$@"' sh "$@"
    ;;
  up)
    db="realestate_${slug}"
    docker exec re_postgres psql -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='${db}'" \
      | grep -q 1 || docker exec re_postgres psql -U postgres -qc "CREATE DATABASE ${db}"
    docker rm -f "nt-wt-${host}-backend" "nt-wt-${host}-frontend" >/dev/null 2>&1 || true
    docker run -d --name "nt-wt-${host}-backend" "${common[@]}" -v "$root/backend:/app" -w /app \
      nt-backend sh -c "$(with_pip)python manage.py migrate --noinput && exec python manage.py runserver 0.0.0.0:8000" \
      >/dev/null
    docker run -d --rm --name "nt-wt-${host}-frontend" --network "$network" \
      -e "API_PROXY_TARGET=http://nt-wt-${host}-backend:8000" \
      -v "$root/frontend:/app" -v "nt_wt_node_modules_${slug}:/app/node_modules" -w /app node:20-alpine \
      sh -c 'corepack enable >/dev/null 2>&1 && pnpm install --frozen-lockfile --silent && exec pnpm dev --host 0.0.0.0' \
      >/dev/null
    printf 'Waiting for the private app'
    for _ in $(seq 1 90); do
      # Same network namespace as the frontend. /health/ goes through the dev proxy to the
      # backend, so one answer means both servers are up (and the database is migrated).
      if docker run --rm --network "container:nt-wt-${host}-frontend" node:20-alpine \
        wget -q -O /dev/null http://127.0.0.1:5173/health/ 2>/dev/null; then
        printf ' up\n'
        exit 0
      fi
      printf '.'
      sleep 2
    done
    printf '\nNot up after 3 min. Check: bash scripts/wt.sh logs backend (or frontend)\n' >&2
    exit 1
    ;;
  app)
    docker exec "nt-wt-${host}-backend" "$@"
    ;;
  shot)
    mkdir -p "$root/.shots"
    docker run --rm --network "container:nt-wt-${host}-frontend" -v "$root:/work" -w /work \
      nt-scraper_worker python scripts/wt_shot.py "$@"
    ;;
  logs)
    docker logs --tail "${2:-60}" "nt-wt-${host}-${1:-backend}"
    ;;
  down)
    docker rm -f "nt-wt-${host}-backend" "nt-wt-${host}-frontend" >/dev/null 2>&1 || true
    ;;
  *)
    sed -n '2,31p' "$0"
    exit 2
    ;;
esac
