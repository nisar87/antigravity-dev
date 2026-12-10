#!/bin/bash
# usage: run.sh <name> <claude args...> ; claude -p in proj, NU config, minimal env, stream-json, sonnet
T="$USERPROFILE/.antigravity-dev/test/nu"; name=$1; shift
cd "${RUN_DIR:-$T/proj}"
"$T/ev/clean.sh" claude -p "$@" --model sonnet --output-format stream-json --verbose --max-turns 120 < /dev/null > "$T/ev/$name.jsonl" 2> "$T/ev/$name.stderr"
echo "rc=$?" > "$T/ev/$name.rc"
