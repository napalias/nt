#!/bin/bash
# PostToolUse hook (Edit|Write): fast syntax check of the Python file just written, no Docker.
#
# Claude Code gives a hook ONE JSON object on stdin, the file path under tool_input.file_path.
# A hook the model must see writes to stderr and exits 2; exit 0 is silent. Anything this
# script does not understand (no JSON, no path, not a .py file, a file that is gone, no
# python3) is ignored with exit 0: a hook must never block an edit by being confused.
# Tested by scripts/test_hooks.sh.

command -v python3 >/dev/null 2>&1 || exit 0

python3 -c '
import ast, json, sys

try:
    data = json.load(sys.stdin)
    path = (data.get("tool_input") or {}).get("file_path") or ""
except Exception:
    sys.exit(0)
if not isinstance(path, str) or not path.endswith(".py"):
    sys.exit(0)
try:
    with open(path, encoding="utf-8") as f:
        source = f.read()
except OSError:
    sys.exit(0)
try:
    ast.parse(source, filename=path)
except SyntaxError as e:
    print(f"Syntax error in {path} at line {e.lineno}: {e.msg}", file=sys.stderr)
    sys.exit(2)
except ValueError as e:  # e.g. a null byte in the source
    print(f"Cannot parse {path}: {e}", file=sys.stderr)
    sys.exit(2)
'
exit $?
