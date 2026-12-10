# Dev Report 11 — Iteration 21 (RC-D1, RC-D2, RC-D3 Fixes for 0.9.0)

Base commit: `7f67d10`. Release-blocker fixes only; no new features.

## Summary of changes

1. **Audit log (`docs/development/audit-log.md`)**:
   - Appended verbatim the supervisor audit verdict for RC `fcc4050` confirming `RC-D1`.

2. **RC-D1 defence-in-depth (`plugins/antigravity-dev/tools/agyctl.py`, `SKILL.md`, `references/loop.md`)**:
   - **(a) Restart after setup**: `setup` records `setup_utc` in `<data_dir>/session-timing.json`. `hook-session-start` (`startup|resume`, excluding `compact`) records `session_start_utc` in `<data_dir>/session-timing.json` before checking for a workflow root (still prints nothing outside workflow projects). `ensure` returns `restart_claude` whenever `setup_utc > session_start_utc`, regardless of Bash environment variables.
   - **(b) MCP server age check**: `ensure` and `preflight` inspect running processes (via CIM `list_processes()`, injectable with `AGYCTL_PROCS_JSON`) for `agy_mcp_server` / `agent-delegation`+`agy` server processes (excluding `agy.exe` and `agy-guard.exe`). Any server process created before `setup_utc` (or `settings.json` mtime when managed keys are present) triggers `restart_claude` with reason `"MCP server started before setup"` (and causes `preflight` to exit `3`).
   - **(c) Hard post-dispatch check (`verify-run`)**: Added `agyctl verify-run <run_id> [--project-dir <dir>]`. Reads `<run_id>.json` from `AGYCTL_RUNS_DIR` (or `%USERPROFILE%\.agent-delegation-mcp\runs`) and checks `basename(argv[0]) == "agy-guard.exe"`. Otherwise it tree-kills the run's PID via `cancel_single_pid`, marks the project's iteration `blocked` in `state.json` + `HISTORY.md`, and exits `9` with `"Guard bypassed: the agent-delegation server was started before setup. Restart Claude Code and run /antigravity-dev:antigravity-dev resume."`. Updated `SKILL.md` and `references/loop.md` to run `CTL verify-run <run_id>` immediately after every `dispatch_agy`, and on exit `9` call `cancel_run` too and stop.

3. **RC-D2 consent flow (`SKILL.md`, `README.md`, `docs/USER-GUIDE.md`, `docs/TROUBLESHOOTING.md`)**:
   - Added `AskUserQuestion` to `SKILL.md` `allowed-tools` and instructed the supervisor to ask all consents/confirmations via `AskUserQuestion` in the same turn, require pre-approval in command text for non-interactive `claude -p` runs, and direct users who answered in a separate message to re-invoke `/antigravity-dev:antigravity-dev resume yes`.
   - Documented this flow in `README.md`, `docs/USER-GUIDE.md`, and `docs/TROUBLESHOOTING.md`.

4. **RC-D3 `graph context` syntax & parser validation (`references/loop.md`, `tests/test_agyctl_ext.py`)**:
   - Fixed `references/loop.md` from `CTL graph context <dir> --since <base> --max-bytes 8000` to `CTL graph context <dir> [--symbol <name>] [--max-bytes 8000]`, and fixed `CTL log <dir> --kind decision --text "..."` (caught by the new parser test).
   - Added `SimulatedIteration21Tests` in `tests/test_agyctl_ext.py` covering (a) `setup_utc`/`session_start_utc` restart enforcement, (b) MCP server age check in `ensure` and `preflight`, (c) `verify-run` guard-ok and raw-`agy` tree-kill + blocked + exit `9`, and (d) `argparse.parse_known_args` validation of every `CTL` command in `SKILL.md` and `references/*.md`.
   - Updated `tests/test_distribution.py` to allow `AskUserQuestion` in `SKILL.md` `allowed-tools`.

5. **Troubleshooting & Changelog (`docs/TROUBLESHOOTING.md`, `CHANGELOG.md`)**:
   - Added "Guard bypassed (exit 9 from verify-run)" and "Permission denied after answering `"yes"` (`--continue "yes"`)" to `docs/TROUBLESHOOTING.md`.
   - Updated `CHANGELOG.md` 0.9.0 entry.

## Verification

- `python -B -m unittest discover -s tests -v`: **Ran 118 tests in 443.716s — OK** (SIMULATED suite + `tests/test_release.py` + `RealAgyReadOnlyTests`).
