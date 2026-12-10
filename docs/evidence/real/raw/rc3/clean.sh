#!/bin/bash
# Run a command with a minimal Windows user environment (no harness CLAUDE_CODE_*, AGY_*, MCP_* vars).
T="$USERPROFILE/.antigravity-dev/test/nu"
keep=(PATH COMSPEC PROGRAMFILES COMMONPROGRAMFILES SystemRoot SystemDrive windir ComSpec PATHEXT USERPROFILE USERNAME USERDOMAIN COMPUTERNAME HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA TEMP TMP ProgramData ProgramFiles "ProgramFiles(x86)" ProgramW6432 CommonProgramFiles PUBLIC OS NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE PROCESSOR_IDENTIFIER PSModulePath HOME)
args=()
for k in "${keep[@]}"; do v=$(printenv "$k"); [ -n "$v" ] && args+=("$k=$v"); done
exec env -i "${args[@]}" CLAUDE_CONFIG_DIR="$T/cfg" "$@"
