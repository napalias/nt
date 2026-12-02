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
#   bash scripts/wt.sh e2e [unittest args]                end-to-end suite (e2e/) against the private
#                                                         app: reseeds its database, then runs every
#                                                         test in a headless Chromium, exits non-zero
#                                                         on a failure. `e2e -v test_scans` runs one
#                                                         module; failure screenshots: .shots/e2e/
#   bash scripts/wt.sh e2e seed                           only reseed the private database (e2e/seed.py)
#   bash scripts/wt.sh down                               stop the private servers
#   bash scripts/wt.sh db                                 create (or check) this checkout's database
#   bash scripts/wt.sh clean                              this checkout is finished: stop its
#                                                         containers, drop its two databases and
#                                                         remove its node_modules volume; prints
#                                                         what it removed
#
# Each checkout gets its own database name (realestate_<slug>), so pytest's test database is
# test_realestate_<slug> and worktrees never share one. The real `realestate` database is
# never used here, and the AI keys, the Telegram token and chat and the e-mail recipient from
# .env are blanked, so no test or private app can make a paid call or message the owner.
# Needs only postgres and redis up: `docker compose up -d postgres redis`.
#
# The slug is the folder name with punctuation flattened (feat-x and feat_x are both feat_x),
# so two checkouts can ask for the same names. Everything this script makes carries the
# checkout's absolute path (a label on each container and volume, the comment on each database)
# and it refuses, naming both paths, when a name it needs belongs to another path. A database,
# container or volume with no path (made before this check) is adopted by the first checkout
# that asks for it.
#
# After a branch adds a migration the reused test database has the old schema: run
#   bash scripts/wt.sh backend pytest -q --create-db
# once (it rebuilds test_realestate_<slug>), then --reuse-db again.
#
# The backend tests see two repo files that sit outside backend/ (`/` is the repo root in the
# container): .claude/commands/evaluate.md and sites.yml, each mounted read-only on its own.
# The repository root as a whole and .env are never mounted into a test container.
#
# WT_PIP="rapidfuzz>=3.10 other" installs extra packages for that one run (a dependency added
# to pyproject.toml that the shared image does not have yet). Never rebuild the shared images
# from a worktree: other checkouts are using them.
#
# WT_CPUS=0.8 caps each container this script starts at that many cores (the machine has 12).
# Unset means no cap. Set it when the machine must stay cool and quiet.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
main="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
slug="$(basename "$root" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9\n' '_' | cut -c1-40)"
# Container names double as hostnames, and Django rejects a Host with an underscore.
host="$(printf %s "$slug" | tr _ -)"
network="nt_default"
db_url="postgis://postgres:postgres@postgres:5432/realestate_${slug}"
db_main="realestate_${slug}"          # the private app's database
db_test="test_realestate_${slug}"     # pytest-django's test database for this checkout
node_volume="nt_wt_node_modules_${slug}"
pg="${NT_PG_CONTAINER:-re_postgres}"  # container_name in docker-compose.yml
label_key="nt.wt.root"                # label on every container and volume started here
me_comment="nt-wt-root: $root"        # comment on every database created here

suite="${1:-}"
[ -n "$suite" ] && shift

if ! docker network inspect "$network" >/dev/null 2>&1; then
  echo "Network $network is missing: run 'docker compose up -d postgres redis' in $main" >&2
  exit 1
fi

# ---- Ownership: which checkout a name belongs to -------------------------------------------

clash() { # clash "<what>" <owner path>
  {
    echo "Refusing: $1 belongs to the checkout $2, not to this one ($root)."
    echo "wt.sh names things after the folder (punctuation flattened: feat-x and feat_x are both"
    echo "feat_x), so two folders can ask for the same names. Rename one of the folders, or run"
    echo "'bash scripts/wt.sh clean' in the checkout that owns it once it is finished."
  } >&2
  exit 1
}

protected_db() { # the owner's databases and the restore drills' scratch databases: never ours
  case "$1" in
    realestate | realestate_restored* | realestate_restorecheck* | realestate_drilltest*) return 0 ;;
  esac
  return 1
}

psql_q() { docker exec -i "$pg" psql -U postgres -X -qtA -v ON_ERROR_STOP=1 "$@"; }
sql_lit() { printf %s "$1" | sed "s/'/''/g"; }

db_state() { # db_state <name>: sets db_exists (0|1) and db_owner (a path, or empty: none stored)
  local row
  row=$(psql_q -d postgres -c "SELECT 'x' || coalesce(shobj_description(oid, 'pg_database'), '')
    FROM pg_database WHERE datname = '$(sql_lit "$1")'") || {
    echo "Cannot ask Postgres ($pg): is it up? docker compose up -d postgres redis" >&2
    exit 1
  }
  if [ -z "$row" ]; then
    db_exists=0
    db_owner=""
  else
    db_exists=1
    db_owner="${row#x}"
    db_owner="${db_owner#nt-wt-root: }"
  fi
}

claim_db() { # comment this checkout's path on database $1
  psql_q -d postgres -c "COMMENT ON DATABASE \"$1\" IS '$(sql_lit "$me_comment")'" >/dev/null
}

check_db() { # check_db <name>: refuse on another checkout's database, adopt one with no path
  if protected_db "$1"; then
    echo "Refusing: $1 is a protected database name (the owner's data or a restore drill)." >&2
    exit 1
  fi
  db_state "$1"
  [ "$db_exists" = 1 ] || return 0
  if [ -z "$db_owner" ]; then
    claim_db "$1"
  elif [ "$db_owner" != "$root" ]; then
    clash "database $1" "$db_owner"
  fi
}

make_db() { # make_db <name>: create it with this checkout's path, or check the one that exists
  check_db "$1"
  [ "$db_exists" = 1 ] && return 0
  psql_q -d postgres -c "CREATE DATABASE \"$1\"" >/dev/null
  claim_db "$1"
}

check_container() { # check_container <name>: refuse on a container labelled with another path
  local owner
  owner=$(docker inspect -f "{{ index .Config.Labels \"$label_key\" }}" "$1" 2>/dev/null) \
    || return 0 # no such container
  if [ -n "$owner" ] && [ "$owner" != "$root" ]; then clash "container $1" "$owner"; fi
}

check_volume() { # check_volume <name>
  local owner
  owner=$(docker volume inspect -f "{{ index .Labels \"$label_key\" }}" "$1" 2>/dev/null) \
    || return 0
  if [ -n "$owner" ] && [ "$owner" != "$root" ]; then clash "volume $1" "$owner"; fi
}

ensure_volume() { # the node_modules volume, labelled with this checkout's path when new
  check_volume "$1"
  docker volume inspect "$1" >/dev/null 2>&1 \
    || docker volume create --label "$label_key=$root" "$1" >/dev/null
}

private_containers=("nt-wt-${host}-lan" "nt-wt-${host}-backend" "nt-wt-${host}-frontend")
check_private_containers() {
  local c
  for c in "${private_containers[@]}"; do check_container "$c"; done
}

# What the test suites need to find outside backend/ and scrapers/. The container sees only
# ./backend as /app, so the repo root is `/` there: each file is mounted on its own, read-only,
# at the path the tests compute. Never the repository root, never .env.
repo_files=()
if [ -f "$root/.claude/commands/evaluate.md" ]; then
  repo_files+=(-v "$root/.claude/commands/evaluate.md:/.claude/commands/evaluate.md:ro")
fi
if [ -f "$root/sites.yml" ]; then # a link to backend/sites.yml; Docker mounts what it leads to
  repo_files+=(-v "$root/sites.yml:/sites.yml:ro")
fi

# Optional CPU cap for every container started here.
cpus=()
if [ -n "${WT_CPUS:-}" ]; then cpus=(--cpus "$WT_CPUS"); fi

# Common: the main checkout's .env (its values are never printed), AI keys blanked. Celery
# talks to a Redis database of its own (15) that no worker reads: a task a private app or a
# test queues (a resume scan, a live browser session) must never reach the real workers,
# which would run it against the real database and the owner's browser profiles.
# Nothing started here can message the owner either (CLAUDE.md rule 10): the Telegram token and
# chat, and the e-mail recipient are blanked (no channel is "configured"), and the SMTP settings
# are pinned to the local Mailpit, so even a recipient set by hand never reaches a real server.
# The Oxylabs credentials are blanked too: no paid fetch, and aruodas stays off the schedule.
# NT_PRIVATE_APP is blanked here and set only for the private backend in `up` (e2e/seed.py
# refuses to wipe anything without it).
common=(--network "$network" --env-file "$main/.env"
  -e "DATABASE_URL=$db_url" -e ANTHROPIC_API_KEY= -e TYPESAFE_API_KEY= -e BRAVE_SEARCH_API_KEY= -e JEV_MODE=off
  -e TELEGRAM_BOT_TOKEN= -e TELEGRAM_CHAT_ID= -e NOTIFY_EMAIL=
  -e OXYLABS_USERNAME= -e OXYLABS_PASSWORD=
  -e EMAIL_HOST=mailpit -e EMAIL_PORT=1025 -e EMAIL_HOST_USER= -e EMAIL_HOST_PASSWORD=
  -e EMAIL_USE_TLS=False -e NT_PRIVATE_APP=
  -e CELERY_BROKER_URL=redis://redis:6379/15)

with_pip() {
  # Prefix the command with a pip install when WT_PIP is set. Each package is quoted, so the
  # shell does not read a version bound (`segno>=1.6`) as a redirect into a file.
  if [ -n "${WT_PIP:-}" ]; then
    local pkg quoted=""
    for pkg in $WT_PIP; do quoted+="'${pkg}' "; done
    printf 'pip install -q %s&& ' "$quoted"
  fi
}

run_backend() {
  docker run --rm ${cpus[@]+"${cpus[@]}"} "${common[@]}" ${repo_files[@]+"${repo_files[@]}"} \
    -v "$root/backend:/app" -w /app nt-backend sh -c "$(with_pip)exec \"\$@\"" sh "$@"
}

run_scrapers() {
  docker run --rm ${cpus[@]+"${cpus[@]}"} "${common[@]}" -e PYTHONPATH=/backend \
    -v "$root/scrapers:/app" -v "$root/backend:/backend" -w /app nt-scraper_worker \
    sh -c "$(with_pip)exec \"\$@\"" sh "$@"
}

run_frontend() {
  # node_modules lives in a per-checkout volume, so installs never collide.
  ensure_volume "$node_volume"
  docker run --rm ${cpus[@]+"${cpus[@]}"} -e CI=1 \
    -v "$root/frontend:/app" -v "${node_volume}:/app/node_modules" -w /app node:20-alpine \
    sh -c 'corepack enable >/dev/null 2>&1 && pnpm install --frozen-lockfile --silent && exec "$@"' sh "$@"
}

with_own_databases() { # run a command that uses this checkout's databases, then claim the test one
  # Before: refuse when either belongs to another checkout. After: pytest-django may just have
  # made the test database, and it has no path yet.
  check_db "$db_main"
  check_db "$db_test"
  local rc=0
  "$@" || rc=$?
  check_db "$db_test"
  return "$rc"
}

case "$suite" in
  backend)
    [ $# -gt 0 ] || set -- pytest -q --reuse-db
    with_own_databases run_backend "$@"
    ;;
  scrapers)
    [ $# -gt 0 ] || set -- python -m unittest discover -s tests
    with_own_databases run_scrapers "$@"
    ;;
  openapi)
    # The API schema straight from Django (no running server), then the generated types.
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
    run_frontend "$@"
    ;;
  db)
    make_db "$db_main"
    echo "Database $db_main: this checkout's ($root)"
    ;;
  up)
    # Ownership first, before anything is started or removed: a name another checkout owns
    # stops the run here.
    check_private_containers
    check_volume "$node_volume"
    make_db "$db_main"
    docker rm -f "${private_containers[@]}" >/dev/null 2>&1 || true
    ensure_volume "$node_volume"
    # Who may call this backend (base.py, "Who may call the app"): its own container name is the
    # Host its frontend's proxy and its gateway send, and the private gateway's page origin is
    # http://localhost (the e2e suite reaches it there). Set here, so the defaults stay narrow.
    docker run -d --rm --name "nt-wt-${host}-backend" --label "$label_key=$root" \
      ${cpus[@]+"${cpus[@]}"} "${common[@]}" \
      -e "APP_HOSTS=localhost,127.0.0.1,nt-wt-${host}-backend" \
      -e "APP_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost" \
      -e NT_PRIVATE_APP=1 -v "$root/backend:/app" -w /app nt-backend \
      sh -c "$(with_pip)python manage.py migrate --noinput && exec python manage.py runserver 0.0.0.0:8000" \
      >/dev/null
    # The live browser's screen: never the stack's (it shows the owner's real profiles), only
    # a container this checkout starts itself under that name, if any.
    docker run -d --rm --name "nt-wt-${host}-frontend" --label "$label_key=$root" \
      ${cpus[@]+"${cpus[@]}"} --network "$network" \
      -e "API_PROXY_TARGET=http://nt-wt-${host}-backend:8000" \
      -e "LIVE_BROWSER_SOCKET_TARGET=ws://nt-wt-${host}-live:6080" \
      -v "$root/frontend:/app" -v "${node_volume}:/app/node_modules" -w /app node:20-alpine \
      sh -c 'corepack enable >/dev/null 2>&1 && pnpm install --frozen-lockfile --silent && exec pnpm dev --host 0.0.0.0' \
      >/dev/null
    # The LAN gateway (lan_gateway/, the image pinned in docker-compose.yml), inside the private
    # frontend's network namespace: the e2e suite reaches it as http://localhost (port 80), and
    # it reaches Vite at 127.0.0.1:5173. No host port, like the rest of the private app.
    lan_image="$(sed -n 's/^ *image: *\(nginx:[^ ]*\).*/\1/p' "$root/docker-compose.yml" | head -1)"
    docker run -d --rm --name "nt-wt-${host}-lan" --label "$label_key=$root" \
      ${cpus[@]+"${cpus[@]}"} \
      --network "container:nt-wt-${host}-frontend" \
      -v "$root/lan_gateway:/etc/nginx/nt_lan:ro" \
      -e NGINX_ENVSUBST_TEMPLATE_DIR=/etc/nginx/nt_lan/templates -e 'NGINX_ENVSUBST_FILTER=^NT_GATEWAY_' \
      -e "NT_GATEWAY_BACKEND=nt-wt-${host}-backend:8000" -e NT_GATEWAY_FRONTEND=127.0.0.1:5173 \
      "$lan_image" >/dev/null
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
    check_container "nt-wt-${host}-backend"
    docker exec "nt-wt-${host}-backend" "$@"
    ;;
  shot)
    check_container "nt-wt-${host}-frontend"
    mkdir -p "$root/.shots"
    docker run --rm ${cpus[@]+"${cpus[@]}"} --network "container:nt-wt-${host}-frontend" \
      -v "$root:/work" -w /work nt-scraper_worker python scripts/wt_shot.py "$@"
    ;;
  e2e)
    # The seed (e2e/seed.py) refuses to run unless the private backend carries NT_PRIVATE_APP=1
    # (set by `up` only) on a realestate_<slug> database. It clears the owner's tables there
    # first, so every run starts from the same data.
    backend="nt-wt-${host}-backend"
    check_private_containers # never reseed a private app that another checkout started
    docker exec "$backend" true >/dev/null 2>&1 \
      || { echo "No private app is running: bash scripts/wt.sh up" >&2; exit 1; }
    docker exec -i "$backend" python manage.py shell <"$root/e2e/seed.py"
    [ "${1:-}" = seed ] && exit 0
    [ $# -gt 0 ] || set -- discover -p 'test_*.py' -v
    mkdir -p "$root/.shots/e2e"
    docker run --rm ${cpus[@]+"${cpus[@]}"} --network "container:nt-wt-${host}-frontend" \
      -e PYTHONDONTWRITEBYTECODE=1 -e E2E_SHOTS=/work/.shots/e2e \
      -v "$root:/work" -w /work/e2e nt-scraper_worker python -m unittest "$@"
    ;;
  logs)
    check_container "nt-wt-${host}-${1:-backend}"
    docker logs --tail "${2:-60}" "nt-wt-${host}-${1:-backend}"
    ;;
  down)
    check_private_containers
    docker rm -f "${private_containers[@]}" >/dev/null 2>&1 || true
    ;;
  clean)
    # This checkout is finished. Only what carries this checkout's path (or none) is touched:
    # the two database names are built from this checkout's slug alone, a protected name
    # (the owner's `realestate`, a restore drill's scratch copy) is refused, and every
    # ownership check runs before the first removal, so a clash removes nothing.
    for db in "$db_main" "$db_test"; do
      if protected_db "$db"; then
        echo "Refusing: $db is a protected database name; rename this folder." >&2
        exit 1
      fi
    done
    check_private_containers
    check_volume "$node_volume"
    db_state "$db_main"; main_exists=$db_exists; main_owner=$db_owner
    db_state "$db_test"; test_exists=$db_exists; test_owner=$db_owner
    if [ "$main_exists" = 1 ] && [ -n "$main_owner" ] && [ "$main_owner" != "$root" ]; then
      clash "database $db_main" "$main_owner"
    fi
    if [ "$test_exists" = 1 ] && [ -n "$test_owner" ] && [ "$test_owner" != "$root" ]; then
      clash "database $db_test" "$test_owner"
    fi
    removed=0
    for c in "${private_containers[@]}"; do
      if docker inspect "$c" >/dev/null 2>&1; then
        docker rm -f "$c" >/dev/null
        echo "Removed container $c"
        removed=$((removed + 1))
      fi
    done
    for db in "$main_exists:$db_main" "$test_exists:$db_test"; do
      if [ "${db%%:*}" = 1 ]; then
        psql_q -d postgres -c "DROP DATABASE \"${db#*:}\" WITH (FORCE)" >/dev/null
        echo "Dropped database ${db#*:}"
        removed=$((removed + 1))
      fi
    done
    if docker volume inspect "$node_volume" >/dev/null 2>&1; then
      docker volume rm "$node_volume" >/dev/null
      echo "Removed volume $node_volume"
      removed=$((removed + 1))
    fi
    [ "$removed" -gt 0 ] || echo "Nothing to remove for $root"
    ;;
  *)
    sed -n '2,/^set -euo/p' "$0" | sed '$d'
    exit 2
    ;;
esac
