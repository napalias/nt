#!/usr/bin/env bash
# Run tests and tools against THIS checkout (the main repo or a git worktree of it), without
# touching the long-running containers, which only ever mount the main checkout.
#
#   bash scripts/wt.sh backend pytest -q --reuse-db apps/x/tests/test_y.py
#   bash scripts/wt.sh backend ruff check .               any command in the backend image
#   bash scripts/wt.sh backend python manage.py makemigrations --check --dry-run
#   bash scripts/wt.sh scrapers python -m unittest tests.test_pipelines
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
#   bash scripts/wt.sh down                               stop the private servers, free the slot
#
# CPU BUDGET. The owner wants the machine cool and quiet: about 20% CPU for everything. So
# only ONE checkout runs containers at a time (a lock shared by every worktree), and every
# container has a hard --cpus limit. A command waits up to 9 minutes for the slot, then
# exits 75: call it again. `up` keeps the slot until `down`, so take your screenshots in one
# batch and run `down` straight away. A slot held for 15 minutes is taken away.
#
# Each checkout gets its own database name (realestate_<slug>), so pytest's test database is
# test_realestate_<slug> and worktrees never share one. The real `realestate` database is
# never used here, and the AI keys from .env are blanked, so no test can make a paid call.
# Needs only postgres and redis up: `docker compose up -d postgres redis`.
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

# Hard limits, in cores (the machine has 12). One slot at a time: the run container, or the
# two app servers plus a screenshot. With Postgres (0.5, set below) that tops out near 1.7.
CPUS_RUN="0.8"
CPUS_APP_BACKEND="0.3"
CPUS_APP_FRONTEND="0.5"
CPUS_SHOT="0.4"
CPUS_POSTGRES="0.5"

lock="$main/.git/wt-slot"
LOCK_WAIT_S=540
LOCK_MAX_AGE_S=900

suite="${1:-}"
[ -n "$suite" ] && shift

if ! docker network inspect "$network" >/dev/null 2>&1; then
  echo "Network $network is missing: run 'docker compose up -d postgres redis' in $main" >&2
  exit 1
fi

lock_owner() { cat "$lock/owner" 2>/dev/null || true; }
lock_age() { echo $(($(date +%s) - $(cat "$lock/since" 2>/dev/null || echo 0))); }

evict() {
  # Take the slot away from a holder that died or overstayed: stop whatever it left running.
  local owner
  owner="$(lock_owner)"
  if [ -n "$owner" ]; then
    docker rm -f "nt-wt-${owner}-run" "nt-wt-${owner}-backend" "nt-wt-${owner}-frontend" \
      "nt-wt-${owner}-shot" >/dev/null 2>&1 || true
  fi
  rm -rf "$lock"
}

acquire() {
  # $1 = "run" (released when this script exits) or "app" (kept until `down`).
  local waited=0 pid
  while ! mkdir "$lock" 2>/dev/null; do
    if [ "$(lock_owner)" = "$host" ] && [ "$(cat "$lock/kind" 2>/dev/null)" = "app" ]; then
      return 0 # this checkout's own `up` session holds the slot: commands may run inside it
    fi
    pid="$(cat "$lock/pid" 2>/dev/null || true)"
    stale=0
    if [ "$(cat "$lock/kind" 2>/dev/null)" = "run" ] && [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
      stale=1
    elif [ -n "$pid" ] && [ "$(lock_age)" -gt "$LOCK_MAX_AGE_S" ]; then
      stale=1
    fi
    if [ "$stale" = 1 ]; then
      # Two waiters can both see a dead holder. Stagger them, and evict only if the slot
      # still belongs to that same holder (not to the other waiter, who got there first).
      sleep "0.$((RANDOM % 9))"
      if [ "$(cat "$lock/pid" 2>/dev/null || true)" = "$pid" ]; then evict; fi
      continue
    fi
    if [ "$waited" -ge "$LOCK_WAIT_S" ]; then
      echo "The CPU slot is busy (held by $(lock_owner)). Nothing ran. Call this again." >&2
      exit 75
    fi
    sleep 4
    waited=$((waited + 4))
  done
  printf %s "$host" >"$lock/owner"
  printf %s "$1" >"$lock/kind"
  printf %s "$$" >"$lock/pid"
  date +%s >"$lock/since"
  owns_lock=1
  # Postgres does half the work of a test run; keep it inside the budget too.
  docker update --cpus "$CPUS_POSTGRES" re_postgres >/dev/null 2>&1 || true
}

owns_lock=0
release() {
  if [ "$owns_lock" = 1 ] && [ "$(lock_owner)" = "$host" ] && [ "$(cat "$lock/kind" 2>/dev/null)" = "run" ]; then
    docker rm -f "nt-wt-${host}-run" >/dev/null 2>&1 || true
    rm -rf "$lock"
  fi
}
trap release EXIT

# Common: the main checkout's .env (its values are never printed), AI keys blanked.
common=(--network "$network" --env-file "$main/.env"
  -e "DATABASE_URL=$db_url" -e ANTHROPIC_API_KEY= -e TYPESAFE_API_KEY= -e JEV_MODE=off)

with_pip() {
  # Prefix the command with a pip install when WT_PIP is set.
  if [ -n "${WT_PIP:-}" ]; then
    printf 'pip install -q %s && ' "$WT_PIP"
  fi
}

run_backend() {
  docker run --rm --name "nt-wt-${host}-run" --cpus "$CPUS_RUN" "${common[@]}" \
    -v "$root/backend:/app" -w /app nt-backend sh -c "$(with_pip)exec \"\$@\"" sh "$@"
}

run_frontend() {
  # node_modules lives in a per-checkout volume, so installs never collide.
  docker run --rm --name "nt-wt-${host}-run" --cpus "$CPUS_RUN" -e CI=1 \
    -v "$root/frontend:/app" -v "nt_wt_node_modules_${slug}:/app/node_modules" -w /app node:20-alpine \
    sh -c 'corepack enable >/dev/null 2>&1 && pnpm install --frozen-lockfile --silent && exec "$@"' sh "$@"
}

case "$suite" in
  backend)
    [ $# -gt 0 ] || set -- pytest -q --reuse-db
    acquire run
    run_backend "$@"
    ;;
  scrapers)
    [ $# -gt 0 ] || set -- python -m unittest discover -s tests
    acquire run
    docker run --rm --name "nt-wt-${host}-run" --cpus "$CPUS_RUN" "${common[@]}" -e PYTHONPATH=/backend \
      -v "$root/scrapers:/app" -v "$root/backend:/backend" -w /app nt-scraper_worker \
      sh -c "$(with_pip)exec \"\$@\"" sh "$@"
    ;;
  openapi)
    # The API schema straight from Django (no running server), then the generated types.
    acquire run
    run_backend python -c "
import json, django
django.setup()
from config.urls import api
print(json.dumps(api.get_openapi_schema()))
" >"$root/frontend/.openapi.json"
    run_frontend pnpm exec openapi-typescript .openapi.json -o src/lib/api/schema.d.ts
    rm -f "$root/frontend/.openapi.json"
    ;;
  frontend)
    [ $# -gt 0 ] || set -- pnpm check
    acquire run
    run_frontend "$@"
    ;;
  up)
    acquire app
    db="realestate_${slug}"
    docker exec re_postgres psql -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='${db}'" \
      | grep -q 1 || docker exec re_postgres psql -U postgres -qc "CREATE DATABASE ${db}"
    docker rm -f "nt-wt-${host}-backend" "nt-wt-${host}-frontend" >/dev/null 2>&1 || true
    docker run -d --rm --name "nt-wt-${host}-backend" --cpus "$CPUS_APP_BACKEND" "${common[@]}" \
      -v "$root/backend:/app" -w /app nt-backend \
      sh -c "$(with_pip)python manage.py migrate --noinput && exec python manage.py runserver 0.0.0.0:8000" \
      >/dev/null
    docker run -d --rm --name "nt-wt-${host}-frontend" --cpus "$CPUS_APP_FRONTEND" --network "$network" \
      -e "API_PROXY_TARGET=http://nt-wt-${host}-backend:8000" \
      -v "$root/frontend:/app" -v "nt_wt_node_modules_${slug}:/app/node_modules" -w /app node:20-alpine \
      sh -c 'corepack enable >/dev/null 2>&1 && pnpm install --frozen-lockfile --silent && exec pnpm dev --host 0.0.0.0' \
      >/dev/null
    printf 'Waiting for the private app'
    for _ in $(seq 1 100); do
      # /health/ goes through the dev proxy to the backend, so one answer means both servers
      # are up and the database is migrated. Asked from inside the frontend container.
      if docker exec "nt-wt-${host}-frontend" wget -q -O /dev/null http://127.0.0.1:5173/health/ \
        2>/dev/null; then
        printf ' up\n'
        exit 0
      fi
      printf '.'
      sleep 3
    done
    printf '\nNot up after 5 min. Check: bash scripts/wt.sh logs backend (or frontend)\n' >&2
    exit 1
    ;;
  app)
    docker exec "nt-wt-${host}-backend" "$@"
    ;;
  shot)
    mkdir -p "$root/.shots"
    docker run --rm --name "nt-wt-${host}-shot" --cpus "$CPUS_SHOT" \
      --network "container:nt-wt-${host}-frontend" -v "$root:/work" -w /work \
      nt-scraper_worker python scripts/wt_shot.py "$@"
    ;;
  logs)
    docker logs --tail "${2:-60}" "nt-wt-${host}-${1:-backend}"
    ;;
  down)
    docker rm -f "nt-wt-${host}-backend" "nt-wt-${host}-frontend" "nt-wt-${host}-shot" \
      >/dev/null 2>&1 || true
    if [ "$(lock_owner)" = "$host" ]; then rm -rf "$lock"; fi
    ;;
  *)
    sed -n '2,37p' "$0"
    exit 2
    ;;
esac
