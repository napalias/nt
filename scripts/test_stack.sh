#!/usr/bin/env bash
# End-to-end test of `pnpm disk`, `pnpm backup` and `pnpm restore-check` (scripts/stack.sh).
#
#   bash scripts/test_stack.sh
#
# Needs the shared Postgres container up (re_postgres). It never touches the real `realestate`
# database: it creates its own throwaway database (realestate_drilltest_live) and points the
# commands at it with NT_LIVE_DB, writes dumps to a temp folder with NT_BACKUP_DIR, and at the
# end drops only the databases this script itself created (names tracked in MADE).
set -uo pipefail
cd "$(dirname "$0")/.."

PG=${NT_PG_CONTAINER:-re_postgres}
LIVE=realestate_drilltest_live
WORK=$(mktemp -d "${TMPDIR:-/tmp}/nt-stack-test.XXXXXX")
MADE="$LIVE"
FAILS=0
export NT_LIVE_DB=$LIVE NT_BACKUP_DIR="$WORK/backups"

psql_pg() { docker exec -i "$PG" psql -U postgres -X -v ON_ERROR_STOP=1 "$@"; }
stack() { bash scripts/stack.sh "$@"; }

check() { # check "name" <command...>   passes when the command succeeds
  local name=$1; shift
  if "$@" >/dev/null 2>&1; then printf 'PASS  %s\n' "$name"; else printf 'FAIL  %s\n' "$name"; FAILS=$((FAILS + 1)); fi
}
has() { printf '%s' "$1" | grep -qF -- "$2"; }
# expect_refusal "name" "text the message must contain" <command...>
expect_refusal() {
  local name=$1 text=$2 out rc; shift 2
  out=$("$@" 2>&1); rc=$?
  if [ "$rc" -ne 0 ] && has "$out" "$text"; then printf 'PASS  %s\n' "$name"
  else printf 'FAIL  %s (exit %s)\n%s\n' "$name" "$rc" "$out"; FAILS=$((FAILS + 1)); fi
}
scratch_dbs() { psql_pg -d postgres -Atc "SELECT datname FROM pg_database WHERE datname LIKE 'realestate_restorecheck_%'"; }

cleanup() {
  local db
  for db in $MADE; do
    # Only names this script made, and never the real database.
    case "$db" in realestate) continue ;; esac
    psql_pg -d postgres -qc "DROP DATABASE IF EXISTS \"$db\"" >/dev/null 2>&1
  done
}
trap cleanup EXIT

[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || { echo "$PG is not running"; exit 2; }

# A scratch copy left by an earlier drill is somebody's evidence: never sweep it up with ours.
if [ -n "$(scratch_dbs)" ]; then
  echo "A restore-check scratch database already exists: $(scratch_dbs | tr '\n' ' ')"
  echo "Look at it and drop it yourself, then run this test again."
  trap - EXIT
  exit 2
fi

echo "== setup: throwaway live database $LIVE"
psql_pg -d postgres -qc "DROP DATABASE IF EXISTS \"$LIVE\"" && psql_pg -d postgres -qc "CREATE DATABASE \"$LIVE\"" || exit 2
psql_pg -d "$LIVE" -q <<'SQL'
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE TABLE listings_listing (id serial PRIMARY KEY, title text, geog geography(Point, 4326));
CREATE TABLE personal_listingmark (id serial PRIMARY KEY, listing_id int, mark text);
CREATE TABLE some_other_table (id serial PRIMARY KEY, note text);
INSERT INTO listings_listing (title, geog)
  SELECT 'ad ' || g, ST_SetSRID(ST_MakePoint(25 + g / 1000.0, 54.7), 4326)::geography FROM generate_series(1, 200) g;
INSERT INTO personal_listingmark (listing_id, mark) SELECT g, 'favourite' FROM generate_series(1, 20) g;
INSERT INTO some_other_table (note) VALUES ('a'), ('b');
SQL
live_count() { psql_pg -d "$LIVE" -Atc "SELECT (SELECT count(*) FROM listings_listing) || '/' || (SELECT count(*) FROM personal_listingmark)"; }
BEFORE=$(live_count)

echo "== disk"
out=$(stack disk 2>&1); rc=$?
check "disk: reports free space, exit 0" test "$rc" -eq 0 -a -n "$(printf '%s' "$out" | grep 'GB free of')"
out=$(DISK_WARN_FREE_GB=99999 stack disk 2>&1); rc=$?
check "disk: low threshold exits 1 and says a full disk stops writes" test "$rc" -eq 1
has "$out" "stops accepting writes" && echo "PASS  disk: plain statement about writes" || { echo "FAIL  disk: plain statement"; FAILS=$((FAILS + 1)); }
has "$out" "Nothing is deleted" && echo "PASS  disk: says nothing is deleted" || { echo "FAIL  disk: says nothing is deleted"; FAILS=$((FAILS + 1)); }

echo "== backup"
out=$(stack backup 2>&1); rc=$?
check "backup: exit 0" test "$rc" -eq 0
DUMP=$(ls "$NT_BACKUP_DIR"/${LIVE}_*.dump 2>/dev/null | head -1)
check "backup: file exists, non-empty" test -s "$DUMP"
has "$out" "$NT_BACKUP_DIR/" && echo "PASS  backup: prints the path" || { echo "FAIL  backup: prints the path"; FAILS=$((FAILS + 1)); }
printf '%s' "$out" | grep -qE '[0-9] (KB|MB)' && echo "PASS  backup: prints the size" || { echo "FAIL  backup: prints the size"; FAILS=$((FAILS + 1)); }
# Never overwrites: occupy the names the next backup could pick (this second and the next two),
# then run again. The first dump is from an earlier second, so it is not among them.
sleep 2
now=$(date +%s)
for i in 0 1 2; do echo "precious" >"$NT_BACKUP_DIR/${LIVE}_$(date -r $((now + i)) +%Y%m%d_%H%M%S).dump"; done
stack backup >/dev/null 2>&1
check "backup: existing files are never overwritten" test "$(grep -lx precious "$NT_BACKUP_DIR"/${LIVE}_*.dump | wc -l | tr -d ' ')" -eq 3
check "backup: a new, distinct file was written instead" test "$(ls "$NT_BACKUP_DIR"/${LIVE}_*.dump | wc -l | tr -d ' ')" -eq 5
check "backup: the first dump is intact (custom format)" test "$(head -c 5 "$DUMP")" = PGDMP
check "backup: live database unchanged" test "$(live_count)" = "$BEFORE"
expect_refusal "backup: refuses arguments" "usage: pnpm backup" stack backup somewhere
NT_LIVE_DB=realestate_drilltest_does_not_exist expect_refusal "backup: a failed dump leaves a .partial and says so" "left in place" stack backup
check "backup: partial file is named .partial" ls "$NT_BACKUP_DIR"/realestate_drilltest_does_not_exist_*.dump.partial

echo "== restore-check, matching dump"
out=$(stack restore-check "$DUMP" 2>&1); rc=$?
check "restore-check: exit 0" test "$rc" -eq 0
has "$out" "Counts match in all" && echo "PASS  restore-check: counts match" || { echo "FAIL  restore-check: counts match"; FAILS=$((FAILS + 1)); echo "$out"; }
has "$out" "listings_listing" && echo "PASS  restore-check: lists main tables" || { echo "FAIL  restore-check: lists main tables"; FAILS=$((FAILS + 1)); }
has "$out" "pg_restore -U postgres -d realestate_restored_" && echo "PASS  restore-check: prints the manual restore steps" || { echo "FAIL  restore-check: manual steps"; FAILS=$((FAILS + 1)); }
check "restore-check: scratch database dropped afterwards" test -z "$(scratch_dbs)"
check "restore-check: live database unchanged" test "$(live_count)" = "$BEFORE"

echo "== restore-check, dump older than live"
psql_pg -d "$LIVE" -qc "INSERT INTO personal_listingmark (listing_id, mark) VALUES (999, 'later')"
out=$(stack restore-check "$DUMP" 2>&1); rc=$?
check "restore-check: older dump is not a failure (exit 0)" test "$rc" -eq 0
has "$out" "expected when the dump is older" && echo "PASS  restore-check: says an older dump is expected" || { echo "FAIL  older dump wording"; FAILS=$((FAILS + 1)); echo "$out"; }
has "$out" "live has 1 more" && echo "PASS  restore-check: shows the difference" || { echo "FAIL  difference shown"; FAILS=$((FAILS + 1)); }
echo "== restore-check, dump holding MORE than live (rows removed since)"
psql_pg -d "$LIVE" -qc "DELETE FROM listings_listing WHERE id <= 5"
out=$(stack restore-check "$DUMP" 2>&1)
has "$out" "DUMP has 5 more" && echo "PASS  restore-check: flags rows the live database lost" || { echo "FAIL  dump-has-more flag"; FAILS=$((FAILS + 1)); echo "$out"; }
check "restore-check: scratch database dropped afterwards" test -z "$(scratch_dbs)"
AFTER_EDIT=$(live_count)

echo "== restore-check, the nightly plain .sql.gz format"
docker exec "$PG" pg_dump -U postgres -d "$LIVE" --no-owner --no-acl | gzip >"$WORK/nightly.sql.gz"
out=$(stack restore-check "$WORK/nightly.sql.gz" 2>&1); rc=$?
check "restore-check: nightly .sql.gz restores (exit 0)" test "$rc" -eq 0
has "$out" "Counts match in all" && echo "PASS  restore-check: nightly counts match" || { echo "FAIL  nightly counts"; FAILS=$((FAILS + 1)); echo "$out"; }

echo "== restore-check, a nightly file written by a newer pg_dump than the server"
# The real nightly files come from the backend image's pg_dump, which is newer than the Postgres
# container. Such a dump opens with \restrict, sets transaction_timeout and closes with
# \unrestrict; the server's own psql and an older server reject all three. Made here by adding
# those lines to the container's own dump, where the newer pg_dump puts them.
gzip -dc "$WORK/nightly.sql.gz" | awk '
  !opened && /^-- PostgreSQL database dump$/ { print; getline; print; print ""; print "\\restrict Ab3dEf6hIj"; opened = 1; next }
  !timed && /^SET idle_in_transaction_session_timeout = 0;$/ { print; print "SET transaction_timeout = 0;"; timed = 1; next }
  { print }
  END { print "\\unrestrict Ab3dEf6hIj"; print "" }' | gzip >"$WORK/nightly_newer.sql.gz"
check "newer pg_dump: the test file holds the three lines" test "$(gzip -dc "$WORK/nightly_newer.sql.gz" | grep -cE '^(\\(un)?restrict Ab3dEf6hIj|SET transaction_timeout = 0;)$')" -eq 3
out=$(stack restore-check "$WORK/nightly_newer.sql.gz" 2>&1); rc=$?
check "newer pg_dump: the nightly file restores (exit 0)" test "$rc" -eq 0
has "$out" "Counts match in all" && echo "PASS  newer pg_dump: counts match" || { echo "FAIL  newer pg_dump: counts match"; FAILS=$((FAILS + 1)); echo "$out" | tail -12; }
has "$out" "Left out 3 lines" && echo "PASS  newer pg_dump: says what it left out" || { echo "FAIL  newer pg_dump: says what it left out"; FAILS=$((FAILS + 1)); }
has "$out" "| grep -avE '" && echo "PASS  newer pg_dump: the printed restore steps leave the same lines out" || { echo "FAIL  newer pg_dump: printed restore steps"; FAILS=$((FAILS + 1)); }
check "newer pg_dump: scratch database dropped afterwards" test -z "$(scratch_dbs)"

echo "== restore-check of a dump made with --create, comment and settings (must not reach the dump's own database)"
psql_pg -d postgres -qc "COMMENT ON DATABASE \"$LIVE\" IS 'original comment'; ALTER DATABASE \"$LIVE\" SET work_mem = '7MB'"
docker exec "$PG" pg_dump -U postgres -d "$LIVE" -Fc --create >"$WORK/withcreate.dump"
# After the dump, change the live database's own comment and setting: a restore that touched
# the dump's own database name would put the old ones back.
psql_pg -d postgres -qc "COMMENT ON DATABASE \"$LIVE\" IS 'changed after the dump'; ALTER DATABASE \"$LIVE\" SET work_mem = '9MB'"
DBS_BEFORE=$(psql_pg -d postgres -Atc "SELECT string_agg(datname, ',' ORDER BY datname) FROM pg_database")
out=$(stack restore-check "$WORK/withcreate.dump" 2>&1); rc=$?
check "--create dump: restores into the scratch copy (exit 0)" test "$rc" -eq 0
check "--create dump: the named database's comment is untouched" test "$(psql_pg -d postgres -Atc "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '$LIVE'")" = "changed after the dump"
check "--create dump: the named database's settings are untouched" test "$(psql_pg -d postgres -Atc "SELECT setconfig::text FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = '$LIVE'")" = "{work_mem=9MB}"
check "--create dump: the set of databases is unchanged afterwards" test "$(psql_pg -d postgres -Atc "SELECT string_agg(datname, ',' ORDER BY datname) FROM pg_database")" = "$DBS_BEFORE"
AFTER_EDIT=$(live_count)

echo "== restore-check refusals (nothing may be created)"
printf 'not a dump at all\n' >"$WORK/garbage.bin"
: >"$WORK/empty.dump"
printf '\\connect realestate\nDROP TABLE listings_listing;\n' >"$WORK/connect.sql"
printf 'DROP DATABASE realestate;\n' >"$WORK/dropdb.sql"
printf 'CREATE ROLE evil SUPERUSER;\n' >"$WORK/role.sql"
printf 'COPY x FROM PROGRAM '"'"'rm -rf /'"'"';\n' >"$WORK/program.sql"
printf '\\! echo hi\n' >"$WORK/shell.sql"
expect_refusal "no argument" "usage: pnpm restore-check" stack restore-check
expect_refusal "two arguments" "usage: pnpm restore-check" stack restore-check a b
expect_refusal "an option instead of a file" "not an option" stack restore-check --clean
expect_refusal "missing file" "No such file" stack restore-check "$WORK/nope.dump"
expect_refusal "a directory" "Not a regular file" stack restore-check "$WORK"
expect_refusal "empty file" "is empty" stack restore-check "$WORK/empty.dump"
expect_refusal "unknown format" "not a pg_dump custom archive" stack restore-check "$WORK/garbage.bin"
expect_refusal "plain SQL with \\connect" "could leave the scratch database" stack restore-check "$WORK/connect.sql"
expect_refusal "plain SQL with DROP DATABASE" "could leave the scratch database" stack restore-check "$WORK/dropdb.sql"
expect_refusal "plain SQL with CREATE ROLE" "could leave the scratch database" stack restore-check "$WORK/role.sql"
expect_refusal "plain SQL with COPY PROGRAM" "could leave the scratch database" stack restore-check "$WORK/program.sql"
expect_refusal "plain SQL with a shell escape" "could leave the scratch database" stack restore-check "$WORK/shell.sql"
NT_LIVE_DB=realestate_restorecheck_20260101_000000 expect_refusal "live name inside the scratch namespace" "clashes with the scratch name" stack restore-check "$DUMP"
DISK_WARN_FREE_GB=99999 expect_refusal "not enough free disk" "a full disk stops the live database" stack restore-check "$DUMP"
check "refusals created no scratch database" test -z "$(scratch_dbs)"

echo "== restore-check, a restore that fails midway keeps its scratch copy"
printf 'CREATE TABLE t (a int);\nINSERT INTO t VALUES (1);\nINSERT INTO table_that_does_not_exist VALUES (1);\n' >"$WORK/broken.sql"
out=$(stack restore-check "$WORK/broken.sql" 2>&1); rc=$?
check "failed restore: exit 1" test "$rc" -eq 1
has "$out" "LEFT IN PLACE" && echo "PASS  failed restore: says the scratch copy was left" || { echo "FAIL  failed restore message"; FAILS=$((FAILS + 1)); echo "$out"; }
LEFT=$(scratch_dbs)
check "failed restore: exactly one scratch database remains" test "$(printf '%s\n' "$LEFT" | grep -c .)" -eq 1
MADE="$MADE $LEFT"
check "failed restore: live database unchanged" test "$(live_count)" = "$AFTER_EDIT"

echo "== restore-check, a custom dump cut short is refused before anything is created"
size=$(wc -c <"$DUMP" | tr -d ' ')
head -c $((size * 6 / 10)) "$DUMP" >"$WORK/truncated.dump"
expect_refusal "truncated dump" "pg_restore cannot read" stack restore-check "$WORK/truncated.dump"

echo "== restore-check, a custom dump with a damaged data block fails midway and keeps its scratch copy"
cp "$DUMP" "$WORK/damaged.dump"
printf 'DAMAGEDDAMAGEDDAMAGED' | dd of="$WORK/damaged.dump" bs=1 seek=$((size * 9 / 10)) conv=notrunc 2>/dev/null
out=$(stack restore-check "$WORK/damaged.dump" 2>&1); rc=$?
check "damaged dump: exit 1" test "$rc" -eq 1
has "$out" "LEFT IN PLACE" && echo "PASS  damaged dump: says the scratch copy was left" || { echo "FAIL  damaged dump message"; FAILS=$((FAILS + 1)); echo "$out"; }
NEW=$(scratch_dbs | grep -vxF "$LEFT")
check "damaged dump: exactly one new scratch database remains" test "$(printf '%s\n' "$NEW" | grep -c .)" -eq 1
MADE="$MADE $NEW"
check "damaged dump: live database unchanged" test "$(live_count)" = "$AFTER_EDIT"

echo "== drop guards (stack.sh sourced, functions called directly)"
check "scratch_name_ok: the real name is refused" bash -c '. scripts/stack.sh; ! scratch_name_ok realestate'
check "scratch_name_ok: a worktree database is refused" bash -c '. scripts/stack.sh; ! scratch_name_ok realestate_agent_abc123'
check "scratch_name_ok: prefix alone is refused" bash -c '. scripts/stack.sh; ! scratch_name_ok realestate_restorecheck_'
check "scratch_name_ok: a quote-injection name is refused" bash -c '. scripts/stack.sh; ! scratch_name_ok "realestate_restorecheck_20260101_000000\"; DROP DATABASE realestate; --"'
check "scratch_name_ok: a proper name is accepted" bash -c '. scripts/stack.sh; scratch_name_ok realestate_restorecheck_20260101_000000'
out=$(NT_LIVE_DB=realestate bash -c '. scripts/stack.sh; drop_scratch realestate' 2>&1); rc=$?
[ "$rc" -ne 0 ] && has "$out" "not a restore-check scratch name" && echo "PASS  drop_scratch realestate is refused" || { echo "FAIL  drop_scratch realestate"; FAILS=$((FAILS + 1)); }
out=$(bash -c ". scripts/stack.sh; drop_scratch $LEFT" 2>&1); rc=$?
[ "$rc" -ne 0 ] && has "$out" "this run did not create it" && echo "PASS  drop_scratch of a scratch db made by an earlier run is refused" || { echo "FAIL  drop of foreign scratch"; FAILS=$((FAILS + 1)); }
FAKE=realestate_restorecheck_20200101_000000
psql_pg -d postgres -qc "CREATE DATABASE \"$FAKE\""; MADE="$MADE $FAKE"
out=$(bash -c ". scripts/stack.sh; SCRATCH_CREATED=$FAKE; drop_scratch $FAKE" 2>&1); rc=$?
[ "$rc" -ne 0 ] && has "$out" "does not carry the scratch marker" && echo "PASS  drop_scratch without the marker is refused" || { echo "FAIL  drop without marker"; FAILS=$((FAILS + 1)); }
check "the real-name guard left the live database in place" psql_pg -d "$LIVE" -Atc "select 1"

echo "== script hygiene"
check "bash -n scripts/stack.sh" bash -n scripts/stack.sh

echo
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; fi
exit "$FAILS"
