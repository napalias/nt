#!/usr/bin/env bash
# Tests the two Claude Code hooks in scripts/hooks/ with hook-shaped JSON on stdin, the way
# Claude Code calls them (one JSON object: tool_input, and tool_response for a PostToolUse).
#
#   bash scripts/test_hooks.sh
#
# Needs python3 on the host and nothing else: no Docker, no database. Writes only to a temp
# folder it removes at the end. Exit 0 when every check passes, 1 otherwise.
set -uo pipefail
cd "$(dirname "$0")/.."

WORK=$(mktemp -d "${TMPDIR:-/tmp}/nt-hooks-test.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
FAILS=0

printf 'def ok():\n    return 1\n' >"$WORK/good.py"
printf 'def broken(:\n    return 1\n' >"$WORK/bad.py"
printf 'not python at all (\n' >"$WORK/notes.txt"

# run_hook <script> <json>: sets RC, OUT (stdout) and ERR (stderr). The environment variables
# the old hooks read are set to junk to show they are no longer consulted.
run_hook() {
  local script=$1 json=$2 errfile="$WORK/stderr"
  OUT=$(printf '%s' "$json" | TOOL_INPUT='{"file_path":"/nonexistent.py"}' TOOL_OUTPUT=FAILED \
    bash "scripts/hooks/$script" 2>"$errfile")
  RC=$?
  ERR=$(cat "$errfile")
}

# expect "name" <rc> <text the stderr must contain, or "" for silent>
expect() {
  local name=$1 rc=$2 text=$3 ok=1
  [ "$RC" -eq "$rc" ] || ok=0
  if [ -n "$text" ]; then
    case "$ERR" in *"$text"*) ;; *) ok=0 ;; esac
  else
    [ -z "$ERR" ] || ok=0
  fi
  [ -z "$OUT" ] || ok=0 # hooks never use stdout: exit 0 stdout would be shown as plain output
  if [ "$ok" -eq 1 ]; then printf 'PASS  %s\n' "$name"
  else printf 'FAIL  %s (exit %s, stdout [%s], stderr [%s])\n' "$name" "$RC" "$OUT" "$ERR"; FAILS=$((FAILS + 1)); fi
}

edit() { printf '{"tool_name":"Edit","tool_input":{"file_path":"%s"}}' "$1"; }
bash_call() { # bash_call <command> <tool_response json>
  printf '{"tool_name":"Bash","tool_input":{"command":"%s"},"tool_response":%s}' "$1" "$2"
}

echo "== check-syntax.sh"
run_hook check-syntax.sh "$(edit "$WORK/bad.py")"
expect "a broken .py file is reported on stderr, exit 2" 2 "Syntax error in $WORK/bad.py at line 1"
run_hook check-syntax.sh "$(edit "$WORK/good.py")"
expect "a good .py file is silent, exit 0" 0 ""
run_hook check-syntax.sh "$(edit "$WORK/notes.txt")"
expect "a non-Python path is ignored" 0 ""
run_hook check-syntax.sh "$(edit "$WORK/missing.py")"
expect "a .py path that does not exist is ignored" 0 ""
run_hook check-syntax.sh '{"tool_name":"Write","tool_input":{}}'
expect "no file_path is ignored" 0 ""
run_hook check-syntax.sh 'this is not json'
expect "input that is not JSON is ignored" 0 ""
run_hook check-syntax.sh ''
expect "empty input is ignored" 0 ""
run_hook check-syntax.sh '{"tool_input":{"file_path":42}}'
expect "a file_path that is not a string is ignored" 0 ""

echo "== post-test-report.sh"
run_hook post-test-report.sh "$(bash_call 'bash scripts/wt.sh backend pytest -q --reuse-db' \
  '{"stdout":"FAILED apps/x/tests/test_y.py::test_z - assert 1 == 2\n1 failed, 40 passed in 3s","stderr":""}')"
expect "a failing pytest run reminds the model of the loom phase, exit 2" 2 "LOOM: tests are failing"
run_hook post-test-report.sh "$(bash_call 'bash scripts/wt.sh backend pytest -q --reuse-db' \
  '{"stdout":"........\n3258 passed in 12s","stderr":""}')"
expect "a passing pytest run is silent" 0 ""
run_hook post-test-report.sh "$(bash_call 'bash scripts/wt.sh backend pytest -q --reuse-db' \
  '{"stdout":"..\n2 passed in 1s (the log said: error handling ok)","stderr":""}')"
expect "a bare word 'error' in passing output is not a failure" 0 ""
run_hook post-test-report.sh "$(bash_call 'grep -n pytest scripts/x.sh' \
  '{"stdout":"12:  local pages=2 failed=()\n13: echo 2 failed attempts","stderr":""}')"
expect "'2 failed' in a source line (not a pytest summary) is not a failure" 0 ""
run_hook post-test-report.sh "$(bash_call 'bash scripts/wt.sh scrapers python -m unittest' \
  '{"stdout":"","stderr":"FAILED (failures=2)"}')"
expect "a failing unittest run is reported too" 2 "LOOM: tests are failing"
run_hook post-test-report.sh '{"tool_name":"Bash","tool_input":{"command":"bash scripts/wt.sh backend pytest -q"},"error":"Exit code 1\n2 failed, 5 passed in 1s"}'
expect "a failed run delivered as an error string is reported" 2 "LOOM: tests are failing"
run_hook post-test-report.sh "$(bash_call 'ls -la' '{"stdout":"FAILED ERROR 1 failed","stderr":""}')"
expect "a command that is not a test run is ignored" 0 ""
run_hook post-test-report.sh 'this is not json'
expect "input that is not JSON is ignored" 0 ""
run_hook post-test-report.sh '{"tool_input":{"command":"pytest"}}'
expect "a test run with no result is silent" 0 ""
run_hook post-test-report.sh '{"tool_input":{"command":["pytest"]},"tool_response":"1 failed"}'
expect "a command that is not a string is ignored" 0 ""

echo
if [ "$FAILS" -eq 0 ]; then echo "All hook checks passed."; else echo "$FAILS hook check(s) FAILED."; fi
[ "$FAILS" -eq 0 ]
