#!/usr/bin/env bash
# Local stack control. Run through pnpm from the repo root:
#
#   pnpm start            start Docker if needed, boot all containers, migrate, print URLs
#   pnpm start --build    same, rebuilding images first (after Dockerfile / dependency changes)
#   pnpm stop             stop all containers (data volumes are kept)
#   pnpm restart          stop, then start
#   pnpm logs             follow logs of every service
#   pnpm status           list containers and their state
#   pnpm scrape           scan the main listing portals now (domoplius, skelbiu, alio, realu)
#   pnpm scrape alio 5    scan one spider, 5 pages (any spider: infostatyba, tpdris, ...). A source
#                         that scans in a browser is queued for the live browser instead (watch it
#                         on http://localhost:5173/activity); the others run here and now.
#   pnpm inspect domoplius --follow 2
#                         fetch a site with plain HTTP, curl_cffi and Playwright, give a verdict
#                         (plain | curl_cffi | playwright | blocked) and wall kind (captcha | login |
#                         cookie_wall | none), then map buttons, selectors, forms, card patterns,
#                         XHR endpoints → scrapers/recon/out/*/report.md. Presets: all NT portals
#                         (see scrapers/recon/SITES.md). Honors robots.txt, 3 s (10 s slow hosts)
#                         between requests; --document-only loads just the HTML.
#   pnpm session aruodas [url]
#                         open a source's browser profile in the live browser, shown on
#                         http://localhost:5173/activity, to log in or pass a check by hand
#                         (docs/BROWSER_SESSIONS.md)
#   pnpm session-status aruodas | pnpm session-release aruodas
#                         who holds that profile; remove a lock left by a dead process
#   pnpm sites            every site in sites.yml with its state (on, off, skip, NEW), checked
#                         against the source registry; /project:add-sites builds the NEW ones
#   pnpm sites add        add the links copied to the clipboard (one item per site, no repeats)
#   pnpm discover         search for ad sites not in sites.yml now (Brave Search API; the
#                         suggestions appear on /sites); needs BRAVE_SEARCH_API_KEY in .env
#   pnpm lan              the join link and QR code for phones on the home Wi-Fi (only while
#                         sharing is on in Nustatymai > Telefonas ir kiti įrenginiai)
#   pnpm disk             free space on Docker's disk, measured where Postgres sees it (works with
#                         the stack up or down); warns below DISK_WARN_FREE_GB (default 5). Exit 0
#                         ok, 1 low, 2 could not measure. Shows `docker system df`, never prunes.
#   pnpm backup           timestamped custom-format pg_dump of the live database into backups/
#                         (git-ignored). Never overwrites a file. Read-only towards the database.
#   pnpm restore-check backups/realestate_<time>.dump     (also backend/backups/*.sql.gz)
#                         the restore drill: restores the dump into a NEW scratch database
#                         realestate_restorecheck_<time>, compares row counts with the live
#                         database, drops only that scratch database, prints the manual steps for
#                         a real restore. It never restores over the live database, and no
#                         command here can.
#
# Scheduled scans run by themselves: in the scraper_worker container, and those of browser
# sources in the live_browser container (see config/celery.py, apps/listings/routing.py).
#
# Safety rules for the three database commands (the only code here that creates or drops a database):
#   - the live database (NT_LIVE_DB, default "realestate") is only ever read: pg_dump, and counts
#     through a connection forced read-only;
#   - the only database anything is created in, written to or dropped is a scratch copy whose
#     name matches realestate_restorecheck_<YYYYmmdd>_<HHMMSS>, was created by this very run and
#     carries our marker comment; every write is re-checked against that name first;
#   - nothing prunes, deletes or overwrites: backups never replace a file, a failed restore
#     leaves its scratch copy in place.
# Test overrides: NT_PG_CONTAINER (default re_postgres), NT_LIVE_DB (default realestate: the one
# database that is only read), NT_BACKUP_DIR (default backups). scripts/test_stack.sh uses them.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

step() { printf '\n\033[1;34m▶ %s\033[0m\n' "$1"; }

# Wait until a URL answers with any HTTP status. Args: url, label, timeout seconds.
wait_for_http() {
  local url=$1 label=$2 timeout=$3 waited=0
  until [ "$(curl -s -o /dev/null -w '%{http_code}' "$url" || true)" != "000" ]; do
    if [ "$waited" -ge "$timeout" ]; then
      echo "  $label did not answer within ${timeout}s. Check: docker compose logs $label"
      return 1
    fi
    sleep 2; waited=$((waited + 2))
  done
  echo "  $label is up"
}

# The Mac's address on the home Wi-Fi (en0, else en1), for the LAN join link on /settings and
# `pnpm lan`. A container cannot see it, so it is read here. Prints nothing when there is none.
lan_host() {
  local iface ip
  for iface in en0 en1; do
    ip="$(ipconfig getifaddr "$iface" 2>/dev/null || true)"
    if [ -n "$ip" ]; then printf '%s' "$ip"; return; fi
  done
}

ensure_docker() {
  if docker info >/dev/null 2>&1; then return; fi
  step "Starting Docker Desktop"
  open -a Docker
  local waited=0
  until docker info >/dev/null 2>&1; do
    if [ "$waited" -ge 120 ]; then echo "  Docker did not start within 120s."; exit 1; fi
    sleep 2; waited=$((waited + 2))
  done
  echo "  Docker is running"
}

start() {
  local build=""
  [ "${1:-}" = "--build" ] && build="--build"

  if [ ! -f .env ]; then
    step "No .env found, copying .env.example"
    cp .env.example .env
  fi

  ensure_docker

  # Nominatim's first import gets OOM-killed below ~6 GB (osm2pgsql "server closed the connection").
  local mem_gb
  mem_gb=$(docker info --format '{{.MemTotal}}' | awk '{printf "%d", $1/1073741824}')
  if [ "$mem_gb" -lt 6 ]; then
    printf '\n\033[1;33m! Docker has only %s GB memory. Nominatim import needs ~8 GB:\n' "$mem_gb"
    printf '  Docker Desktop > Settings > Resources > Memory, then pnpm restart.\033[0m\n'
  fi

  # A database on a full disk stops accepting writes (it happened once). Warn, never refuse.
  disk_report || true

  # The backend's LAN_HOST (docker-compose.yml): the address in the join link for phones.
  local lan_ip
  lan_ip="$(lan_host)"
  if [ -n "$lan_ip" ]; then export LAN_HOST="$lan_ip"; fi

  step "Starting containers"
  docker compose up -d $build

  step "Applying migrations"
  local attempt
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if docker compose exec -T backend python manage.py migrate --noinput; then break; fi
    if [ "$attempt" -eq 10 ]; then echo "  Migrations failed. Check: docker compose logs backend"; exit 1; fi
    sleep 3
  done

  step "Waiting for services"
  wait_for_http http://localhost:8000/api/docs backend 90 || true
  wait_for_http http://localhost:5173 frontend 180 || true
  if curl -sf http://localhost:7070/status >/dev/null 2>&1; then
    echo "  nominatim is up"
  else
    echo "  nominatim is still importing (first boot takes 5-10 min): docker compose logs -f nominatim"
  fi

  cat <<'EOF'

✅ Stack is up
  Frontend   http://localhost:5173
  API docs   http://localhost:8000/api/docs
  Admin      http://localhost:8000/admin
  Activity   http://localhost:5173/activity  (the live browser: what scans do, what needs you)
  Mailpit    http://localhost:8025

  pnpm logs | pnpm status | pnpm restart | pnpm stop
EOF
  echo "  Phones     http://${lan_ip:-<Mac address>}:${LAN_PORT:-5180} once sharing is on" \
    "(Nustatymai > Telefonas ir kiti įrenginiai; link and QR: pnpm lan)"
}

stop() {
  if ! docker info >/dev/null 2>&1; then echo "Docker is not running, nothing to stop."; return; fi
  step "Stopping containers"
  docker compose down
}

scrape() {
  local spiders=("domoplius" "skelbiu" "alio" "realu") pages=2 failed=()
  if [ $# -ge 1 ]; then spiders=("$1"); fi
  if [ $# -ge 2 ]; then pages=$2; fi
  ensure_docker
  # Reuse the long-running scraper_worker container (same image, mounts and env as
  # the `scrapers` service) instead of building/starting a second container.
  docker compose up -d scraper_worker backend >/dev/null
  local queue
  for spider in "${spiders[@]}"; do
    step "Scanning $spider (max $pages pages)"
    # A source that scans in a browser runs in the live browser, one task at a time with the
    # scheduled ones there: queue it (apps/listings/routing.py) instead of a second browser here.
    if ! queue=$(docker compose exec -T backend python manage.py live_browser queue "$spider"); then
      failed+=("$spider")
      continue
    fi
    if [ "$(printf %s "$queue" | tr -d '[:space:]')" = browser ]; then
      docker compose exec -T backend python manage.py live_browser scan "$spider" \
        --max-pages "$pages" || failed+=("$spider")
      continue
    fi
    if ! docker compose exec -T scraper_worker scrapy crawl "$spider" -a max_pages="$pages" \
      -s LOG_LEVEL=INFO; then
      failed+=("$spider")
    fi
  done
  step "Listings in database"
  docker compose exec -T postgres psql -U postgres -d realestate -Atc \
    "select source, count(*) from listings_listing group by source order by 2 desc"
  if [ ${#failed[@]} -gt 0 ]; then echo "Failed: ${failed[*]}"; return 1; fi
}

# ---------------------------------------------------------------------------------------------
# Database safety: disk check, backup, restore drill. See the safety rules in the header.
# ---------------------------------------------------------------------------------------------

PG_CONTAINER=${NT_PG_CONTAINER:-re_postgres}   # container_name in docker-compose.yml
LIVE_DB=${NT_LIVE_DB:-realestate}
PG_USER=postgres
PG_DATA_DIR=/var/lib/postgresql/data
SCRATCH_PREFIX=realestate_restorecheck_
SCRATCH_MARK='nt restore-check scratch copy (safe to drop)'
BACKUP_DIR=${NT_BACKUP_DIR:-backups}   # only tests change this
WARN_GB=${DISK_WARN_FREE_GB:-5}
if ! awk -v v="$WARN_GB" 'BEGIN { exit !(v ~ /^[0-9]+(\.[0-9]+)?$/) }'; then
  printf 'DISK_WARN_FREE_GB="%s" is not a number, using 5.\n' "$WARN_GB" >&2
  WARN_GB=5
fi
# The tables worth reading in a restore drill (the owner's own data first). Every table is
# compared; only these are listed one by one.
MAIN_TABLES="listings_listing listings_scraperun listings_sourcestate listings_attentionitem \
listings_pricechange listings_excludedlisting personal_listingmark personal_dislikedlocation \
personal_keywordrule personal_usersettings search_savedsearch classifier_userfeedback \
classifier_listingevaluation classifier_listingcluster classifier_deduppair"

warn() { printf '\033[1;33m%s\033[0m\n' "$*"; }
die() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

# Kilobytes as gigabytes with one decimal (1 GB = 1024^2 KB, what `df -h` calls G).
gb() { awk -v k="$1" 'BEGIN { printf "%.1f", k / 1048576 }'; }

pg_running() {
  [ "$(docker inspect -f '{{.State.Running}}' "$PG_CONTAINER" 2>/dev/null || true)" = true ]
}

require_postgres() {
  pg_running || die "The Postgres container ($PG_CONTAINER) is not running. Start it with: pnpm start"
}

# psql against one database in the shared Postgres container. Reads SQL from stdin or -c.
psql_in() { local db=$1; shift; docker exec -i "$PG_CONTAINER" psql -U "$PG_USER" -d "$db" -X -v ON_ERROR_STOP=1 "$@"; }

# The live database is only ever read, and the connection itself is forced read-only.
psql_live() {
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG_CONTAINER" \
    psql -U "$PG_USER" -d "$LIVE_DB" -X -v ON_ERROR_STOP=1 "$@"
}

# --- Disk ---------------------------------------------------------------------------------------

# Measures the disk Docker's volumes live on, from where Postgres sees it: df on the Postgres data
# directory. Docker Desktop keeps every volume and image in one virtual disk, so this is the
# number that runs out; the Mac's own disk is a different figure. Method, in order:
#   1. the Postgres container is running: df inside it (its data directory);
#   2. the container exists but is stopped: a throwaway container from the same local image with
#      the same data volume mounted read-only (no pull, nothing written);
#   3. no container yet: df on the root filesystem of a throwaway container from the compose
#      file's Postgres image (same Docker disk; no pull).
# Sets DISK_TOTAL_KB, DISK_AVAIL_KB and DISK_METHOD. Returns 1 when none of them works.
disk_measure() {
  local line="" image="" volume=""
  DISK_METHOD=""
  if pg_running; then
    DISK_METHOD="df in the running Postgres container ($PG_DATA_DIR)"
    line=$(docker exec "$PG_CONTAINER" df -Pk "$PG_DATA_DIR" 2>/dev/null | awk 'NR == 2 { print $2, $4 }') || line=""
  elif image=$(docker inspect -f '{{.Config.Image}}' "$PG_CONTAINER" 2>/dev/null); then
    volume=$(docker inspect -f \
      '{{range .Mounts}}{{if eq .Destination "'"$PG_DATA_DIR"'"}}{{.Name}}{{end}}{{end}}' \
      "$PG_CONTAINER" 2>/dev/null || true)
    if [ -n "$volume" ]; then
      DISK_METHOD="df on the Postgres data volume, read-only, in a throwaway container (stack is down)"
      line=$(docker run --rm --pull=never --entrypoint df -v "$volume:/data:ro" "$image" -Pk /data \
        2>/dev/null | awk 'NR == 2 { print $2, $4 }') || line=""
    fi
  fi
  if [ -z "$line" ]; then
    image=$(awk '/^  postgres:/ { f = 1; next } f && /^    image:/ { print $2; exit }' docker-compose.yml)
    if [ -n "$image" ]; then
      DISK_METHOD="df on a throwaway container's root filesystem (same Docker disk; stack never created)"
      line=$(docker run --rm --pull=never --entrypoint df "$image" -Pk / 2>/dev/null \
        | awk 'NR == 2 { print $2, $4 }') || line=""
    fi
  fi
  [ -n "$line" ] || return 1
  DISK_TOTAL_KB=${line%% *}
  DISK_AVAIL_KB=${line##* }
}

# True when KB is below the warning threshold (DISK_WARN_FREE_GB).
disk_low() { awk -v k="$1" -v t="$WARN_GB" 'BEGIN { exit !(k / 1048576 < t) }'; }

# Prints the free space; below the threshold also says what it means and shows `docker system df`.
# Exit 0 ok, 1 low, 2 could not measure. Never deletes or prunes anything.
disk_report() {
  if ! disk_measure; then
    warn "! Could not measure Docker's free disk space (is the Docker daemon up and the Postgres image present?)."
    return 2
  fi
  local free total
  free=$(gb "$DISK_AVAIL_KB"); total=$(gb "$DISK_TOTAL_KB")
  if disk_low "$DISK_AVAIL_KB"; then
    printf '\n\033[1;33m! Docker disk: only %s GB free of %s GB (warning below %s GB).\n' "$free" "$total" "$WARN_GB"
    printf '  A database on a full disk stops accepting writes: Postgres refuses every insert and\n'
    printf '  update until space is freed (this has happened once already).\033[0m\n'
    printf '  Measured with: %s\n\n' "$DISK_METHOD"
    docker system df 2>/dev/null | sed 's/^/  /' || true
    printf '\n  Nothing is deleted by this command. What to free, or raising the disk limit in\n'
    printf '  Docker Desktop (Settings > Resources), is your choice. Change the threshold with\n'
    printf '  DISK_WARN_FREE_GB.\n'
    return 1
  fi
  printf '  Docker disk: %s GB free of %s GB (warns below %s GB)\n' "$free" "$total" "$WARN_GB"
}

disk() {
  [ $# -eq 0 ] || die "usage: pnpm disk (no arguments)"
  ensure_docker
  local rc=0
  disk_report || rc=$?
  if [ "$rc" -eq 0 ]; then
    printf '\n  Measured with: %s\n\n' "$DISK_METHOD"
    docker system df 2>/dev/null | sed 's/^/  /' || true
    printf '\n  (Information only. Nothing is pruned or deleted.)\n'
  fi
  return "$rc"
}

# --- Backup -------------------------------------------------------------------------------------

backup() {
  [ $# -eq 0 ] || die "usage: pnpm backup (no arguments)"
  ensure_docker
  require_postgres
  mkdir -p "$BACKUP_DIR"

  local stamp base final partial n=1
  stamp=$(date +%Y%m%d_%H%M%S)
  base="$BACKUP_DIR/${LIVE_DB}_${stamp}"
  final="$base.dump"
  # Never overwrite: take the next free name.
  while [ -e "$final" ] || [ -e "$final.partial" ]; do n=$((n + 1)); final="${base}_$n.dump"; done
  partial="$final.partial"

  step "Dumping $LIVE_DB (custom format, read-only)"
  # noclobber makes the redirect fail instead of replacing a file.
  if ! (set -o noclobber; docker exec "$PG_CONTAINER" pg_dump -U "$PG_USER" -d "$LIVE_DB" -Fc >"$partial"); then
    die "pg_dump failed. The half-written file $partial was left in place (it is not a usable backup);
nothing else was touched."
  fi

  # A dump that cannot even be listed is not a backup.
  local entries
  if ! entries=$(docker exec -i "$PG_CONTAINER" pg_restore --list <"$partial" | grep -c '^[0-9]'); then
    die "The new dump could not be read back by pg_restore. It was left at $partial.
Do not rely on it."
  fi
  mv -n "$partial" "$final"
  if [ -e "$partial" ] || [ ! -s "$final" ]; then die "Could not move $partial to $final. Both left as they are."; fi

  local bytes
  bytes=$(wc -c <"$final" | tr -d ' ')
  printf '\n\033[1;32mBackup written\033[0m\n  %s\n  %s, %s objects listed by pg_restore\n' "$final" \
    "$(awk -v b="$bytes" 'BEGIN { if (b < 1048576) printf "%.0f KB", b / 1024; else printf "%.2f MB", b / 1048576 }')" \
    "$entries"
  printf '\n  Prove it restores: pnpm restore-check %s\n' "$final"
}

# --- Restore drill ------------------------------------------------------------------------------

SCRATCH_CREATED=""   # the one scratch database this run created; the only thing it may drop

# True (0) only for realestate_restorecheck_<YYYYmmdd>_<HHMMSS>, and never for the live name.
scratch_name_ok() {
  local name=$1
  [[ "$name" =~ ^realestate_restorecheck_[0-9]{8}_[0-9]{6}$ ]] || return 1
  [ "$name" != "$LIVE_DB" ] || return 1
  case "$LIVE_DB" in "$SCRATCH_PREFIX"*) return 1 ;; esac
  return 0
}

create_scratch() {
  local name=$1
  scratch_name_ok "$name" || die "Refusing: '$name' is not a restore-check scratch name."
  psql_in postgres -q -c "CREATE DATABASE \"$name\""
  SCRATCH_CREATED=$name
  psql_in postgres -q -c "COMMENT ON DATABASE \"$name\" IS '$SCRATCH_MARK'"
}

# Drops a scratch database, and only that: the name must match the pattern, must be the one this
# run created, and the database must carry our marker comment. Anything else is refused.
drop_scratch() {
  local name=$1 mark
  scratch_name_ok "$name" || { echo "Refusing to drop '$name': not a restore-check scratch name." >&2; return 1; }
  [ "$name" = "$SCRATCH_CREATED" ] || { echo "Refusing to drop '$name': this run did not create it." >&2; return 1; }
  mark=$(psql_in postgres -Atc "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '$name'")
  [ "$mark" = "$SCRATCH_MARK" ] || { echo "Refusing to drop '$name': it does not carry the scratch marker." >&2; return 1; }
  psql_in postgres -q -c "DROP DATABASE \"$name\""
}

# What a dump file is, by content: custom | plain | plaingz. Refuses everything else.
dump_kind() {
  local f=$1 magic gz
  magic=$(head -c 5 "$f" | LC_ALL=C tr -d '\0')  # C locale: the bytes of a gzip file are not text
  gz=$(head -c 2 "$f" | od -An -tx1 | tr -d ' \n')
  if [ "$magic" = PGDMP ]; then echo custom
  elif [ "$gz" = 1f8b ]; then echo plaingz
  else case "$f" in *.sql) echo plain ;; *) echo unknown ;; esac
  fi
}

# Streams a dump to stdout, decompressed when needed.
dump_stream() { case $2 in plaingz) gzip -dc "$1" ;; *) cat "$1" ;; esac; }

# Lines of a plain dump that only newer tools understand. The nightly files are written by the
# backend image's pg_dump, which is newer than the Postgres container: such a dump opens with
# `\restrict <key>` and closes with `\unrestrict <key>` (psql meta-commands of the August 2025
# releases, which the container's own psql calls invalid) and sets transaction_timeout (a
# setting PostgreSQL 16 does not have). None of them carries data: the first two tell psql to
# run no other meta-command from the file, the third lifts a time limit. The drill and the
# restore steps it prints leave out exactly these lines, so what the drill proves is what the
# printed command does. Only a whole line matches, and every table's rows start with a numeric
# id, so a row of data cannot be taken for one.
NEWER_ONLY_LINES='^(\\(un)?restrict [[:alnum:]]+|SET transaction_timeout = 0;)$'
plain_for_this_server() { grep -avE "$NEWER_ONLY_LINES" || true; }

# A plain-SQL dump is a script run by psql. Refuse one that could leave the scratch database:
# \connect, shell and file meta-commands, or CREATE/DROP/ALTER of a database, role or tablespace
# (a hand-made `pg_dump --create` would otherwise reach for the live database). A guard against
# accidents, not a sandbox for hostile files.
plain_dump_scan() {
  local f=$1 kind=$2 hit
  hit=$(dump_stream "$f" "$kind" | grep -anE '^\\(c|connect|i|ir|include|include_relative|o|out|!|cd|setenv|copy|lo_import|lo_export|g|gexec|gset|gx|e|edit|w|write)([[:space:]]|$)' | head -1 || true)
  if [ -z "$hit" ]; then
    hit=$(dump_stream "$f" "$kind" | grep -anEi '^[[:space:]]*((create|drop|alter)[[:space:]]+(database|role|user|group|tablespace|system)|copy[[:space:]].*[[:space:]]program[[:space:]])' | head -1 || true)
  fi
  if [ -n "$hit" ]; then
    die "Refusing $f: line ${hit%%:*} could leave the scratch database or change the server:
  $(printf '%s' "${hit#*:}" | cut -c1-100)
A dump like this (made with --create or --clean?) must not be replayed by a script."
  fi
}

# Row counts of every table in public, exact, as "table<TAB>count" lines.
COUNT_SQL="SELECT table_name || E'\t' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1"

# Prints the comparison; sets COUNTS_DIFFER (tables that differ) and COUNTS_DUMP_MORE (tables where
# the dump holds more rows than the live database).
compare_counts() {
  local scratch=$1 s l out
  s=$(psql_in "$scratch" -At -c "$COUNT_SQL") || return 1
  l=$(psql_live -At -c "$COUNT_SQL") || return 1
  out=$({ printf '%s\n' "$s" | awk '{ print "S\t" $0 }'; printf '%s\n' "$l" | awk '{ print "L\t" $0 }'; } | awk -F'\t' -v main="$MAIN_TABLES" '
    $1 == "S" { s[$2] = $3; seen[$2] = 1 }
    $1 == "L" { l[$2] = $3; seen[$2] = 1 }
    function status(t) {
      if (!(t in s)) return "missing in the dump"
      if (!(t in l)) return "missing in the live database"
      if (s[t] == l[t]) return "match"
      if (s[t] + 0 < l[t] + 0) return "live has " (l[t] - s[t]) " more"
      return "DUMP has " (s[t] - l[t]) " more"
    }
    END {
      n = split(main, m, " ")
      printf "  %-30s %10s %10s  %s\n", "table", "dump copy", "live", ""
      for (i = 1; i <= n; i++) if (m[i] in seen) printf "  %-30s %10s %10s  %s\n", m[i], (m[i] in s ? s[m[i]] : "-"), (m[i] in l ? l[m[i]] : "-"), status(m[i])
      for (t in seen) { total++; st = status(t); if (st != "match") { differ++; if (st ~ /^DUMP/) more++ } }
      printf "TOTAL\t%d\t%d\t%d\n", total, differ, more
    }')
  printf '%s\n' "$out" | grep -v '^TOTAL'
  local tot
  tot=$(printf '%s\n' "$out" | grep '^TOTAL')
  COUNTS_TABLES=$(printf '%s' "$tot" | cut -f2)
  COUNTS_DIFFER=$(printf '%s' "$tot" | cut -f3)
  COUNTS_DUMP_MORE=$(printf '%s' "$tot" | cut -f4)
}

restore_check() {
  [ $# -eq 1 ] || die "usage: pnpm restore-check <dump file>   (a pnpm backup .dump, or a nightly backend/backups/*.sql.gz)"
  local dump=$1 kind toc dump_bytes newer_lines=0
  case "$dump" in -*) die "Refusing '$dump': give a file path, not an option." ;; esac
  [ -e "$dump" ] || die "No such file: $dump"
  [ -f "$dump" ] || die "Not a regular file: $dump"
  [ -r "$dump" ] || die "Cannot read: $dump"
  [ -s "$dump" ] || die "The dump is empty: $dump"
  scratch_name_ok "${SCRATCH_PREFIX}00000000_000000" || die "Refusing to run: NT_LIVE_DB='$LIVE_DB' clashes with the scratch name pattern."

  kind=$(dump_kind "$dump")
  [ "$kind" != unknown ] || die "Refusing $dump: not a pg_dump custom archive (PGDMP) and not plain SQL (.sql / .sql.gz)."
  ensure_docker
  require_postgres

  if [ "$kind" = custom ]; then
    # Every pg_dump archive carries a DATABASE entry naming the database it came from. Without
    # --create (we never pass it) pg_restore ignores that entry and the database-level comment,
    # settings and grants, so the dump's own database name is never touched (see test_stack.sh).
    toc=$(docker exec -i "$PG_CONTAINER" pg_restore --list <"$dump" 2>&1) \
      || die "pg_restore cannot read $dump:
$toc"
  else
    gzip -t "$dump" 2>/dev/null || [ "$kind" = plain ] || die "Refusing $dump: damaged gzip file."
    plain_dump_scan "$dump" "$kind"
    newer_lines=$(dump_stream "$dump" "$kind" | grep -acE "$NEWER_ONLY_LINES" || true)
  fi

  # Room check: the scratch copy is about as big as the live database. Do not fill the disk
  # while practising (a full disk is what stops the live database too).
  dump_bytes=$(wc -c <"$dump" | tr -d ' ')
  local need_kb live_kb
  live_kb=$(psql_live -Atc "SELECT pg_database_size('$LIVE_DB') / 1024" 2>/dev/null || true)
  case "$live_kb" in ''|*[!0-9]*) live_kb=$((dump_bytes / 1024 * 5)) ;; esac
  need_kb=$live_kb
  if disk_measure; then
    if disk_low "$((DISK_AVAIL_KB - need_kb))"; then
      die "Refusing: the scratch copy needs about $(gb "$need_kb") GB and Docker's disk has $(gb "$DISK_AVAIL_KB") GB free;
afterwards it would be below the $WARN_GB GB threshold, and a full disk stops the live database.
Free space first (pnpm disk shows what uses it), or lower DISK_WARN_FREE_GB if you accept that."
    fi
    echo "  Docker disk: $(gb "$DISK_AVAIL_KB") GB free, scratch copy needs about $(gb "$need_kb") GB: ok"
  else
    warn "! Could not measure free disk space; continuing without the room check."
  fi

  local name
  name="${SCRATCH_PREFIX}$(date +%Y%m%d_%H%M%S)"
  trap 'printf "\nInterrupted. The scratch database %s was left in place.\n" "$SCRATCH_CREATED" >&2' INT TERM

  step "Creating scratch database $name"
  create_scratch "$name"

  step "Restoring $dump into $name ($kind)"
  if [ "$newer_lines" -gt 0 ]; then
    echo "  Written by a newer pg_dump than this server. Left out $newer_lines lines only newer tools know"
    echo "  (\\restrict, \\unrestrict, SET transaction_timeout); none of them carries data."
  fi
  local rc=0
  if [ "$kind" = custom ]; then
    # Read from stdin: archives written through a pipe carry no seek offsets. No --create, no
    # --clean: pg_restore can only fill the database it was pointed at.
    docker exec -i "$PG_CONTAINER" pg_restore -U "$PG_USER" -d "$name" --no-owner --no-acl --exit-on-error \
      <"$dump" >/dev/null || rc=$?
  else
    dump_stream "$dump" "$kind" | plain_for_this_server | psql_in "$name" -q -o /dev/null || rc=$?
  fi
  if [ "$rc" -ne 0 ]; then
    printf '\n\033[1;31mThe restore failed (exit %s).\033[0m The scratch database %s was LEFT IN PLACE for you to look at.\n' "$rc" "$name" >&2
    printf 'Nothing was compared and nothing else was touched; the live database is unchanged.\n' >&2
    printf 'When you are done with it: docker exec %s psql -U %s -d postgres -c '"'"'DROP DATABASE "%s"'"'"'\n' \
      "$PG_CONTAINER" "$PG_USER" "$name" >&2
    return 1
  fi

  step "Row counts: restored copy vs live ($LIVE_DB)"
  if ! compare_counts "$name"; then
    printf '\n\033[1;31mCould not read the row counts.\033[0m The scratch database %s was LEFT IN PLACE.\n' "$name" >&2
    printf 'When you are done with it: docker exec %s psql -U %s -d postgres -c '"'"'DROP DATABASE "%s"'"'"'\n' \
      "$PG_CONTAINER" "$PG_USER" "$name" >&2
    return 1
  fi
  echo
  if [ "$COUNTS_DIFFER" -eq 0 ]; then
    echo "  Counts match in all $COUNTS_TABLES tables: this dump is as current as the live database."
  else
    echo "  Counts differ in $COUNTS_DIFFER of $COUNTS_TABLES tables. That is expected when the dump is older"
    echo "  than the live database (this file: $(date -r "$dump" '+%Y-%m-%d %H:%M')) or scans ran meanwhile;"
    echo "  it is not a failed restore. The restore itself finished without errors."
    if [ "$COUNTS_DUMP_MORE" -gt 0 ]; then
      warn "  ! In $COUNTS_DUMP_MORE table(s) the dump holds MORE rows than the live database: rows were removed"
      warn "    or the live database is a different one. Look at those before trusting the live copy."
    fi
  fi

  step "Dropping the scratch database $name (only that one)"
  drop_scratch "$name" || die "The scratch database $name was left in place."
  SCRATCH_CREATED=""
  trap - INT TERM
  echo "  dropped $name"

  local abs target
  abs="$(cd "$(dirname "$dump")" && pwd)/$(basename "$dump")"
  target="realestate_restored_$(date +%Y%m%d)"
  cat <<EOF

The drill is done. A real restore is never done by this command, so the database you have now
always survives one. To do it by hand:

  1. Stop everything that writes (Postgres stays up):
       docker compose stop backend celery_worker celery_beat scraper_worker live_browser
  2. Create a NEW database from the dump (a new name; never reuse "$LIVE_DB"):
       docker exec $PG_CONTAINER createdb -U $PG_USER $target
EOF
  if [ "$kind" = custom ]; then
    echo "       docker exec -i $PG_CONTAINER pg_restore -U $PG_USER -d $target --no-owner --no-acl < '$abs'"
  else
    local reader='gzip -dc'
    if [ "$kind" = plain ]; then reader=cat; fi
    echo "       $reader '$abs' | grep -avE '$NEWER_ONLY_LINES' | docker exec -i $PG_CONTAINER psql -U $PG_USER -d $target -v ON_ERROR_STOP=1 -q"
    echo "     (grep leaves out the lines only a newer pg_dump writes, as the drill above did.)"
  fi
  cat <<EOF
  3. In .env change only the database name at the end of DATABASE_URL to: $target
  4. pnpm restart, and look at the app. To go back, put the old name back and pnpm restart:
     the old database is still there. Drop it only when you decide to.
EOF
}

main() {
  cmd=${1:-start}
  shift || true
  case "$cmd" in
    start) start "$@" ;;
    stop) stop ;;
    restart) stop; start "$@" ;;
    logs) docker compose logs -f "$@" ;;
    status) docker compose ps ;;
    scrape) scrape "$@" ;;
    session)
      # Open one source's profile in the live browser (docs/BROWSER_SESSIONS.md); you see and
      # drive it on /activity. The same checks as the page's "Atidaryti naršyklę".
      [ $# -ge 1 ] && [ $# -le 2 ] || { echo "usage: pnpm session <source> [url]"; exit 2; }
      ensure_docker
      docker compose up -d backend live_browser >/dev/null
      docker compose exec -T backend python manage.py live_browser open "$@"
      ;;
    session-status | session-release)
      # Who holds a source's browser profile; release removes a lock left by a dead process.
      [ $# -eq 1 ] || { echo "usage: pnpm $cmd <source>"; exit 2; }
      ensure_docker
      docker compose up -d scraper_worker >/dev/null
      docker compose exec -T scraper_worker python -m realestate_spiders.browser_session \
        "${cmd#session-}" "$1"
      ;;
    lan)
      # The phones' join link and its QR code, with the Mac's address as it is now. Only while
      # sharing is on (Nustatymai > Telefonas ir kiti įrenginiai); never turns it on.
      ensure_docker
      docker compose exec -T backend python manage.py lan_link --host "$(lan_host)"
      ;;
    sites)
      # The owner's site list (sites.yml) with each site's state, checked against the source
      # registry. Read on the host and piped in, so an edit shows at once.
      # `pnpm sites add` adds the links in the clipboard (pbpaste) instead; or pipe text in.
      ensure_docker
      if [ "${1:-}" = "add" ]; then
        if [ -t 0 ]; then
          pbpaste | docker compose exec -T backend python manage.py sites add
        else
          docker compose exec -T backend python manage.py sites add
        fi
      else
        docker compose exec -T backend python manage.py sites --file - < backend/sites.yml
      fi
      ;;
    discover)
      # Site discovery now (what the weekly job does): the `searches:` phrases of sites.yml go
      # to the Brave Search API and new sites show up as suggestions on /sites. Needs
      # BRAVE_SEARCH_API_KEY in .env; says how to turn it on when it is missing.
      ensure_docker
      docker compose exec -T backend python manage.py discover_sites
      ;;
    disk) disk "$@" ;;
    backup) backup "$@" ;;
    restore-check) restore_check "$@" ;;
    inspect)
      ensure_docker
      docker compose up -d scraper_worker >/dev/null
      docker compose exec -T scraper_worker python -m recon.inspect_site "$@"
      ;;
    *) awk 'NR > 1 && /^set -/ { exit } NR > 1' "$0"; exit 1 ;;
  esac
}

# Run only when executed, not when sourced (scripts/test_stack.sh sources it to test the guards).
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
