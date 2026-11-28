#!/bin/bash
# PostToolUse hook (Bash): after a test run (pytest or unittest) that failed, remind the model
# which loom phase it is in (CLAUDE.md "the loom"): RED or fixing GREEN, no refactoring yet.
#
# Claude Code gives a hook ONE JSON object on stdin: the command under tool_input.command and
# the tool's result under tool_response (stdout, stderr, ...; a failed command may arrive as
# an `error` string instead). A message the model must see goes to stderr with exit 2; exit 0
# is silent. Input this script does not understand is ignored with exit 0.
# Tested by scripts/test_hooks.sh.

command -v python3 >/dev/null 2>&1 || exit 0

python3 -c '
import json, re, sys

try:
    data = json.load(sys.stdin)
    command = (data.get("tool_input") or {}).get("command") or ""
except Exception:
    sys.exit(0)
if not isinstance(command, str) or not re.search(r"pytest|unittest", command):
    sys.exit(0)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


# Everything the tool said, as one text: every string in the result, and a top-level error.
text = "\n".join(strings([data.get("tool_response"), data.get("error")]))
# Real failure markers only: a pytest summary ("3 failed", "1 error"), a "FAILED path::test"
# or "ERROR path" line, unittest "FAILED (failures=2)". A bare "error" in test output is not one.
failed = re.search(
    r"\b\d+ (failed|errors?)(,| in \d)|^(FAILED|ERROR) \S|^FAILED \((failures|errors)=",
    text,
    re.M,
)
if failed:
    print(
        "LOOM: tests are failing. You should be in RED (the new test fails for the right "
        "reason) or fixing GREEN. Do not refactor until they pass.",
        file=sys.stderr,
    )
    sys.exit(2)
'
exit $?
