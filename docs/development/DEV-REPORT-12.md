# Dev Report 12 (Iteration 22 — RC2-D1 Fix)

- **Date:** 2026-12-10
- **Scope:** Fix release blocker `RC2-D1` (small, no new features).

## Root Cause (`RC2-D1`)

`find_stale_mcp_servers` and `is_agy_mcp_server` in `plugins/antigravity-dev/tools/agyctl.py` scanned all processes machine-wide without checking process ancestry or executable name. Consequently:
1. `agent-delegation` MCP servers belonging to other open Claude Code sessions were flagged as stale.
2. Shell processes (`bash.exe`, `cmd.exe`, `pwsh.exe`) whose command lines happened to contain `agy_mcp_server` or `agent-delegation` + `agy` were also flagged.
3. After restarting the current Claude Code session, those foreign processes persisted, causing `ensure` to return `restart_loop` and the skill/remediation text to suggest closing other Claude Code windows or killing external PIDs.

## Changes

1. **Audit Log (`docs/development/audit-log.md`)**
   - Appended the iteration 21 supervisor audit verdict verbatim.

2. **Session-Scoped MCP Server Age Check (`plugins/antigravity-dev/tools/agyctl.py`)**
   - Restricted `is_agy_mcp_server` to `uv`/`uvx`/`python`/`pythonw`/`python3*` executables (ignoring `bash.exe`, `cmd.exe`, `pwsh.exe`, etc.).
   - Added `is_claude_code_process`, `_self_pid()` (supporting `AGYCTL_SELF_PID` for tests), and `_find_claude_ancestor_pid` to walk up from the current process PID through parent PIDs to the nearest Claude Code ancestor (`claude.exe`, or `node.exe`/`bun` with `"claude"` in command line and not an MCP server).
   - Scoped `find_stale_mcp_servers` to only that Claude Code ancestor's descendants (`build_descendant_tree`).
   - When no Claude ancestor is found or `list_processes()` fails, `find_stale_mcp_servers` returns `[]` and sets `mcp_age_check: "skipped"` in `ensure` (`details.mcp_age_check`) and `preflight` (`verify-run` remains the hard backstop).
   - Updated `cmd_ensure` so `restart_loop` is never triggered by `"MCP server started before setup"` alone across sessions (`session_start_utc > setup_utc`).

3. **Skill & Documentation (`SKILL.md`, `docs/TROUBLESHOOTING.md`, `CHANGELOG.md`)**
   - Updated `plugins/antigravity-dev/skills/antigravity-dev/SKILL.md` so `restart_loop` without differing env keys advises only restarting Claude Code and running `/antigravity-dev:antigravity-dev resume` (never closing other Claude windows or `Stop-Process`/`taskkill` PIDs).
   - Updated `docs/TROUBLESHOOTING.md` and `CHANGELOG.md` to document the session-scoped MCP age check, `mcp_age_check: "skipped"`, and `verify-run` backstop.

4. **Tests (`tests/helpers.py`, `tests/test_agyctl_ext.py`)**
   - Cleared `AGYCTL_SELF_PID` in `tests/helpers.py` `ctl_env()`.
   - Updated `SimulatedIteration21Tests.test_rc_d1b_mcp_server_age_check_ensure_and_preflight` to include a Claude ancestor and `AGYCTL_SELF_PID`.
   - Added `SimulatedIteration22Tests` (6 simulated tests):
     - `test_it22_foreign_session_older_mcp_ignored`
     - `test_it22_this_session_older_server_restart_claude`
     - `test_it22_this_session_newer_server_none`
     - `test_it22_no_claude_ancestor_skipped`
     - `test_it22_bash_matching_text_ignored`
     - `test_it22_restart_loop_not_triggered_by_foreign_servers`

## Verification

- `python -m unittest discover -s tests -v`: **124/124 tests OK** (`Ran 124 tests in 366.203s`).
