#!/usr/bin/env bash
# Tests scripts/wt.sh: the ownership checks (two folders that flatten to one slug), `db`, `down`,
# `clean`, and the files the backend container is given.
#
#   bash scripts/test_wt.sh
#
# Needs the shared Postgres container (re_postgres) and the nt_default network up. It never
# touches a real database, container or volume: it makes throwaway checkouts of its own in a
# temp folder (a copy of wt.sh, an empty .env, a git repo each), named wt<random>... so every
# database, container and volume it makes has that random name, and at the end it drops exactly
# those (names tracked in MADE_*). It also checks that the protected databases (`realestate`,
# restored*, restorecheck*, drilltest*) are the same before and after.
set -uo pipefail
cd "$(dirname "$0")/.."
REAL_ROOT=$(pwd)

PG=${NT_PG_CONTAINER:-re_postgres}
WORK=$(mktemp -d "${TMPDIR:-/tmp}/nt-wt-test.XXXXXX")
R="wt${RANDOM}${RANDOM}" # every name below starts with this
IMAGE=nt-backend         # any image that is already built; the containers only sleep
FAILS=0
MADE_DBS=""
MADE_CONTAINERS=""
MADE_VOLUMES=""

psql_pg() { docker exec -i "$PG" psql -U postgres -X -qtA -v ON_ERROR_STOP=1 "$@"; }
db_exists() { [ "$(psql_pg -d postgres -c "SELECT count(*) FROM pg_database WHERE datname='$1'")" = 1 ]; }
db_comment() { psql_pg -d postgres -c "SELECT coalesce(shobj_description(oid,'pg_database'),'') FROM pg_database WHERE datname='$1'"; }
protected_dbs() {
  psql_pg -d postgres -c "SELECT datname FROM pg_database WHERE datname = 'realestate'
    OR datname LIKE 'realestate\_restored%' OR datname LIKE 'realestate\_restorecheck%'
    OR datname LIKE 'realestate\_drilltest%' ORDER BY 1" | grep -v "$R"
}
container_exists() { docker inspect "$1" >/dev/null 2>&1; }

pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }
check() { # check "name" <command...>   passes when the command succeeds
  local name=$1; shift
  if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name"; fi
}
has() { printf '%s' "$1" | grep -qF -- "$2"; }

cleanup() {
  local x
  for x in $MADE_CONTAINERS; do docker rm -f "$x" >/dev/null 2>&1; done
  for x in $MADE_DBS; do
    case "$x" in *"$R"*) psql_pg -d postgres -c "DROP DATABASE IF EXISTS \"$x\" WITH (FORCE)" >/dev/null 2>&1 ;; esac
  done
  for x in $MADE_VOLUMES; do docker volume rm "$x" >/dev/null 2>&1; done
  rm -rf "$WORK"
}
trap cleanup EXIT

[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || { echo "$PG is not running"; exit 2; }
docker network inspect nt_default >/dev/null 2>&1 || { echo "nt_default network is missing"; exit 2; }

# make_checkout <folder name>: a throwaway checkout; prints its absolute path. Names the tests
# choose decide the slug: wt<R>-x and wt<R>_x are both wt<R>_x.
make_checkout() {
  local dir="$WORK/$1"
  mkdir -p "$dir/scripts"
  cp "$REAL_ROOT/scripts/wt.sh" "$dir/scripts/wt.sh"
  : >"$dir/.env" # empty: the real .env is never read here
  git -C "$dir" init -q
  (cd "$dir" && pwd)
}
# wt <checkout> <args...>: run that checkout's wt.sh; sets OUT (stdout+stderr) and RC
wt() {
  local dir=$1; shift
  OUT=$(bash "$dir/scripts/wt.sh" "$@" 2>&1)
  RC=$?
}
# refused "name" <both paths the message must name...>   after a wt call
refused() {
  local name=$1 ok=1 p; shift
  [ "$RC" -ne 0 ] || ok=0
  has "$OUT" "Refusing" || ok=0
  for p in "$@"; do has "$OUT" "$p" || ok=0; done
  if [ "$ok" = 1 ]; then pass "$name"; else printf 'FAIL  %s (exit %s)\n%s\n' "$name" "$RC" "$OUT"; FAILS=$((FAILS + 1)); fi
}
made_container() { # made_container <name> <label value or ->
  MADE_CONTAINERS="$MADE_CONTAINERS $1"
  if [ "$2" = "-" ]; then docker run -d --rm --name "$1" "$IMAGE" sleep 600 >/dev/null
  else docker run -d --rm --name "$1" --label "nt.wt.root=$2" "$IMAGE" sleep 600 >/dev/null; fi
}

BEFORE_PROTECTED=$(protected_dbs)

echo "== database ownership: wt$R-x and wt${R}_x are both slug wt${R}_x"
A=$(make_checkout "wt$R-x")
B=$(make_checkout "wt${R}_x")
DB_X="realestate_wt${R}_x"
MADE_DBS="$MADE_DBS $DB_X"
wt "$A" db
check "db: the first checkout creates its database" db_exists "$DB_X"
check "db: the comment is that checkout's absolute path" test "$(db_comment "$DB_X")" = "nt-wt-root: $A"
check "db: exit 0 for the owner" test "$RC" -eq 0
wt "$B" db
refused "db: the other checkout is refused, and the message names both paths" "$A" "$B"
check "db: the refused run left the comment alone" test "$(db_comment "$DB_X")" = "nt-wt-root: $A"
wt "$A" db
check "db: the owner may run it again" test "$RC" -eq 0

echo "== a database with no path (made before this check) is adopted"
DB_Y="realestate_wt${R}_y"
MADE_DBS="$MADE_DBS $DB_Y"
psql_pg -d postgres -c "CREATE DATABASE \"$DB_Y\"" >/dev/null
check "adopt: it starts with no comment" test -z "$(db_comment "$DB_Y")"
C=$(make_checkout "wt$R-y")
wt "$C" db
check "adopt: the first checkout to ask gets it, with its path as the comment" test "$(db_comment "$DB_Y")" = "nt-wt-root: $C"
C2=$(make_checkout "wt${R}_y")
wt "$C2" db
refused "adopt: a later checkout with the same slug is refused" "$C" "$C2"

echo "== containers: a foreign label stops down and up before anything happens"
D=$(make_checkout "wt$R-d")
HOST_D="wt$R-d"
DB_D="realestate_wt${R}_d"
MADE_DBS="$MADE_DBS $DB_D"
made_container "nt-wt-$HOST_D-backend" "/somewhere/else/checkout"
wt "$D" down
refused "down: refuses a container labelled with another path, naming it" "/somewhere/else/checkout" "$D"
check "down: the foreign container is still running" container_exists "nt-wt-$HOST_D-backend"
wt "$D" up
refused "up: refuses before starting or creating anything" "/somewhere/else/checkout" "$D"
check "up: no database was created by the refused run" test "$(db_exists "$DB_D" && echo yes || echo no)" = no
check "up: the foreign container is still running" container_exists "nt-wt-$HOST_D-backend"
docker rm -f "nt-wt-$HOST_D-backend" >/dev/null
made_container "nt-wt-$HOST_D-backend" "$D"
wt "$D" down
check "down: removes a container carrying its own path" test "$RC" -eq 0 -a "$(container_exists "nt-wt-$HOST_D-backend" && echo yes || echo no)" = no
made_container "nt-wt-$HOST_D-backend" "-"
wt "$D" down
check "down: adopts and removes a container made before labels existed" test "$RC" -eq 0 -a "$(container_exists "nt-wt-$HOST_D-backend" && echo yes || echo no)" = no

echo "== clean"
E=$(make_checkout "wt$R-e")
E2=$(make_checkout "wt${R}_e")
HOST_E="wt$R-e"
DB_E="realestate_wt${R}_e"
DB_ET="test_realestate_wt${R}_e"
DB_DECOY="realestate_wt${R}_e_decoy"
VOL_E="nt_wt_node_modules_wt${R}_e"
MADE_DBS="$MADE_DBS $DB_E $DB_ET $DB_DECOY"
MADE_VOLUMES="$MADE_VOLUMES $VOL_E"
wt "$E" db
psql_pg -d postgres -c "CREATE DATABASE \"$DB_ET\"" >/dev/null
psql_pg -d postgres -c "COMMENT ON DATABASE \"$DB_ET\" IS 'nt-wt-root: $E'" >/dev/null
psql_pg -d postgres -c "CREATE DATABASE \"$DB_DECOY\"" >/dev/null
docker volume create --label "nt.wt.root=$E" "$VOL_E" >/dev/null
made_container "nt-wt-$HOST_E-frontend" "$E"
wt "$E2" clean
refused "clean: another checkout with the same slug is refused, naming both paths" "$E" "$E2"
check "clean: the refused run removed nothing" test "$(db_exists "$DB_E" && db_exists "$DB_ET" && container_exists "nt-wt-$HOST_E-frontend" && docker volume inspect "$VOL_E" >/dev/null 2>&1 && echo all)" = all
wt "$E" clean
check "clean: exit 0" test "$RC" -eq 0
has "$OUT" "Removed container nt-wt-$HOST_E-frontend" && pass "clean: prints the container it removed" || { fail "clean: prints the container it removed"; echo "$OUT"; }
has "$OUT" "Dropped database $DB_E" && pass "clean: prints the database it dropped" || { fail "clean: prints the database it dropped"; echo "$OUT"; }
has "$OUT" "Dropped database $DB_ET" && pass "clean: prints the test database it dropped" || { fail "clean: prints the test database it dropped"; echo "$OUT"; }
has "$OUT" "Removed volume $VOL_E" && pass "clean: prints the volume it removed" || { fail "clean: prints the volume it removed"; echo "$OUT"; }
check "clean: both databases, the container and the volume are gone" test "$(db_exists "$DB_E" || db_exists "$DB_ET" || container_exists "nt-wt-$HOST_E-frontend" || docker volume inspect "$VOL_E" >/dev/null 2>&1 || echo gone)" = gone
check "clean: a database with a similar name is untouched" db_exists "$DB_DECOY"
wt "$E" clean
has "$OUT" "Nothing to remove" && pass "clean: a second run says there is nothing to remove" || { fail "clean: second run"; echo "$OUT"; }

echo "== clean: a database that carries another path, and one with none"
F=$(make_checkout "wt$R-f")
F2=$(make_checkout "wt${R}_f")
DB_F="realestate_wt${R}_f"
MADE_DBS="$MADE_DBS $DB_F"
wt "$F" db
wt "$F2" clean
refused "clean: refuses a database whose comment is another path" "$F" "$F2"
check "clean: that database is still there" db_exists "$DB_F"
psql_pg -d postgres -c "COMMENT ON DATABASE \"$DB_F\" IS NULL" >/dev/null
wt "$F2" clean
check "clean: a database with no comment is this checkout's to drop" test "$RC" -eq 0 -a "$(db_exists "$DB_F" && echo yes || echo no)" = no

echo "== protected names are never touched"
DRILL=$(make_checkout "drilltest_wt$R")
DB_DRILL="realestate_drilltest_wt$R"
MADE_DBS="$MADE_DBS $DB_DRILL"
psql_pg -d postgres -c "CREATE DATABASE \"$DB_DRILL\"" >/dev/null
wt "$DRILL" clean
refused "clean: a checkout whose slug builds a drilltest name is refused" "protected"
wt "$DRILL" db
refused "db: the same" "protected"
check "clean: the drilltest-named database is still there" db_exists "$DB_DRILL"
RC1=$(make_checkout "restorecheck_wt$R")
wt "$RC1" clean
refused "clean: a restorecheck name is refused" "protected"
RC2=$(make_checkout "restored_wt$R")
wt "$RC2" clean
refused "clean: a restored name is refused" "protected"
check "the protected databases are the same before and after the whole run" test "$(protected_dbs)" = "$BEFORE_PROTECTED"
check "the real database 'realestate' still exists" db_exists realestate

echo "== what the backend container can see of the repo"
OUT=$(cd "$REAL_ROOT" && bash scripts/wt.sh backend python -c "
import os
need = ['/sites.yml', '/.claude/commands/evaluate.md']
missing = [p for p in need if not os.path.isfile(p)]
leak = [p for p in ['/.env', '/.git', '/CLAUDE.md', '/docker-compose.yml', '/backend', '/frontend']
        if os.path.lexists(p)]
extra = sorted(set(os.listdir('/.claude')) - {'commands'}) if os.path.isdir('/.claude') else []
print('missing', missing, 'leak', leak, 'extra', extra)
" 2>&1)
has "$OUT" "missing [] leak [] extra []" && pass "backend container: sees sites.yml and evaluate.md, and nothing else of the repo root (no .env, .git, CLAUDE.md)" || { fail "backend container mounts"; echo "$OUT"; }
check "the root sites.yml is a link to backend/sites.yml" test -L "$REAL_ROOT/sites.yml" -a "$(readlink "$REAL_ROOT/sites.yml")" = backend/sites.yml

echo
if [ "$FAILS" -eq 0 ]; then echo "All wt.sh checks passed."; else echo "$FAILS wt.sh check(s) FAILED."; fi
[ "$FAILS" -eq 0 ]
