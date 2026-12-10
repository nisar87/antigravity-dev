# Dev Report 8 — Iteration 18 (Real New-User Defects P-1..P-8)

Base commit: `10c3d1f`.

## Summary of changes

1. **Audit log & tracker updates (`docs/audit-log.md`, `docs/REQUIREMENTS.md`, `docs/INTEGRATION-TESTS-PENDING.md`)**:
   - Appended verbatim the new-user auditor verdict (`7001973`) to `docs/audit-log.md`.
   - Updated `R-11`, `R-14`, `R-19`, and `R-22` in `docs/REQUIREMENTS.md` to `VERIFIED by Claude 2026-12-10 (real NU tests)`; left `R-09` `OPEN` pending re-test after P-1/P-2 fixes.
   - Updated `Status` column for `R-01`, `R-02`, `R-04`, `R-12`, and `R-35` to show their real IT-03/04/05/08 PASS status directly in the Status column.
   - Updated `docs/INTEGRATION-TESTS-PENDING.md` for `IT-07`/`IT-14` (`NU-RESULTS.md`) and noted that `claude -p --continue` `stream-json` `total_cost_usd` is cumulative (P-7).

2. **P-1: OS environment override handling & restart loop breaker (`plugins/antigravity-dev/bin/agyctl.py`)**:
   - `agyctl ensure` reads `HKCU\Environment` and `HKLM\...\Environment` read-only via `winreg` (injectable via `AGYCTL_FAKE_REG_JSON` for tests).
   - Numeric timeouts (`MCP_TIMEOUT`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`) accept OS values `>=` desired.
   - Differing `HKCU` keys trigger `consent_update_user_env` with `{key, current (home-redacted), new}`.
   - Added `agyctl set-user-env [--yes]`: plan-only without `--yes`; with `--yes` writes `HKCU\Environment` preserving `REG_EXPAND_SZ`/`REG_SZ`, broadcasts `WM_SETTINGCHANGE` (`ctypes.windll.user32.SendMessageTimeoutW`, ignoring failure), and records previous values in `setup-manifest.json`. `agyctl uninstall` restores them (or deletes if previously absent).
   - Never modifies `HKLM`; differing `HKLM` keys return `blocked_machine_env` with plain text telling the user an administrator must change them.
   - Differing values in `os.environ` not present in settings or registry (inherited from parent process) return `env_override_parent` with `"start Claude Code from a new terminal window"`.
   - Loop breaker: `ensure` persists the last `restart_claude` request (`reason` + `env_snapshot_hash`) to `<data_dir>/last-restart.json`; an identical repeat returns `restart_loop` with differing keys and their sources.

3. **P-2: Pending requirements & restart path (`agyctl.py`, `SKILL.md`, `README.md`, `docs/USER-GUIDE.md`)**:
   - Added `agyctl pending-req <dir> [--requirements ...] [--budget N] [--clear]` storing pending requirements/budget in `<data_dir>/pending-requirements.json` keyed by project path.
   - Updated `SKILL.md` to persist requirements/budget before `restart_claude` and pick them up after restart.
   - Replaced `"claude --continue, then type resume"` everywhere with restarting Claude Code and running `/antigravity-dev:antigravity-dev resume`.

4. **P-3: Project path quoting (`SKILL.md`, `README.md`, `docs/USER-GUIDE.md`)**:
   - Updated `SKILL.md` `argument-hint` to `"[\"project path\"] requirements"` and documented quoting paths with spaces (or using `.` inside the project) in `README.md` and `docs/USER-GUIDE.md`.

5. **P-4: Stale PID reuse detection in `preflight` (`agyctl.py`)**:
   - `cmd_preflight` treats a run record as live only if the PID exists AND the process image is `agy.exe` or `agy-guard.exe` AND its creation time `<= started_at + 5s`; otherwise marks the record `stale` (`stale_run_records`).

6. **P-5: Skill allowed-tools & Bash instruction (`skills/uninstall/SKILL.md`, `skills/antigravity-dev/SKILL.md`)**:
   - Added `PowerShell(python *agyctl.py*)` to `allowed-tools` in both skills and instructed `skills/uninstall/SKILL.md` to use the Bash tool with the exact command.

7. **P-6 & P-8: Model fallback & known limitations (`docs/USER-GUIDE.md`, `README.md`, `loop.md`, `SKILL.md`)**:
   - Documented `AGY_MCP_MODEL=gemini-4-hydrogen-medium` as the MCP fallback and reinforced passing `model=<picked>` explicitly on every `dispatch_agy` call.
   - Added "Known limitations" to `README.md` and `docs/USER-GUIDE.md` noting `agent-delegation` registers `agy`, `codex`, and `opencode` MCP servers in every session and optional `permissions.deny` entries to hide unused ones.

## Verification

- Added unit tests in `tests/test_agyctl_ext.py` (`SimulatedIteration18Tests`) and `tests/test_distribution.py`.
- `python -B -m unittest discover -s tests -v`: **Ran 104 tests in 435.900s — OK** (all SIMULATED, plus read-only real `agy` checks in `RealAgyReadOnlyTests`).
