#!/bin/bash
# usage: RUN_DIR=<dir> [FAKE_REG=<json>] run.sh <name> <claude args...> ; clean env, NU config, sonnet, stream-json, set-user-env blocked (harness safety)
R="$USERPROFILE/.antigravity-dev/test/rc3"; name=$1; shift
cd "$RUN_DIR" || exit 9
pre=(); [ -n "$FAKE_REG" ] && pre=(env "AGYCTL_FAKE_REG_JSON=$FAKE_REG")
"$R/ev/clean.sh" "${pre[@]}" claude -p "$@" --model sonnet --output-format stream-json --verbose --max-turns 120 --disallowedTools "Bash(*set-user-env*)" < /dev/null > "$R/ev/$name.jsonl" 2> "$R/ev/$name.stderr"
echo "rc=$?" > "$R/ev/$name.rc"
