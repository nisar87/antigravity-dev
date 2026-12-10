# Dev Report 7 — Iteration 17 (Novice Experience & Defect Fixes D-1..D-4)

Base commit: `b7440e3`.

## Summary of changes

1. **Audit log & tracker updates (`docs/audit-log.md`, `docs/REQUIREMENTS.md`, `docs/INTEGRATION-TESTS-PENDING.md`)**:
   - Appended verbatim the real-agy auditor verdict to `docs/audit-log.md`.
   - Updated `R-01`, `R-02`, `R-04`, `R-12`, and `R-35` in `docs/REQUIREMENTS.md` to `VERIFIED by Claude 2026-12-10 (real IT-03/04/05/08)`.
   - Marked `IT-03`, `IT-04`, `IT-05`, and `IT-08` DONE (real, referencing `docs/evidence/real/IT-RESULTS.md` and `raw/`), and noted `NU-1`, `NU-2`, `IT-07`, and `IT-14` as `PENDING LOGIN`.

2. **Python prerequisite (#9) & install / marketplace (#4 / D-3 / #8)**:
   - `README.md` now lists Python 3.12 as the one hard prerequisite with `winget install -e --id Python.Python.3.12` and how to recognise the Windows Store stub error.
   - `README.md` Install lists the three commands in order with `nisar87/antigravity-dev` (and local-path alternative), explains in one sentence why the dependency marketplace is needed, adds `Check: claude plugin list shows both plugins enabled`, and shows the full slash command with an example.
   - `plugins/antigravity-dev/skills/antigravity-dev/SKILL.md` Start now handles `"Python was not found"` by giving the winget command and stopping, removes the unreachable `consent_add_dependency_marketplace` path (keeping `agyctl add-dependency-marketplace` for manual use), and keeps `argument-hint` and `name: antigravity-dev`.

3. **PATH resolution, setup consent, login steps, and single restart (#12/#13/#14/#15/#16/#17/#18/#19)**:
   - `agyctl.py` `tool_cmd` resolves installed tools from known locations (`%LOCALAPPDATA%\agy\bin`, `%LOCALAPPDATA%\Microsoft\WinGet\Links`, `%USERPROFILE%\.local\bin`, `Program Files\Git\cmd`) and reads user + machine `Path` from the registry read-only via `winreg`. `install-deps --yes` reports resolved paths.
   - `agyctl ensure` no longer runs `setup` silently: it returns `consent_setup` with redacted env key/value changes, and returns a single `restart_claude` with `restart_reason` once dependencies and setup are complete.
   - `agyctl login` prints the plain sign-in steps to stderr and includes `steps` in JSON; `SKILL.md` shows them verbatim, combines `consent_install_deps` + `consent_setup` into one question, combines `init-project` consent with requirements/budget confirmation into one question, and omits `lock-config` on first run.
   - `README.md` lists all six `env` keys (`AGY_BIN`, `AGY_MCP_MODEL`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`, `MCP_TIMEOUT`, `AGY_MCP_FATAL_PATTERNS`, `AGY_GUARD_FORCE_JSON`).

4. **Stop next-step lines (#20)**:
   - `agyctl.py` prints one plain `Next step:` line (and `next_step` JSON field) for exit 5 (`loop_detected`, `no_progress`), exit 8 (`quota-gate`, `models --select`), exit 9 (`security-check`, `test` masked-failure lint), and `TAMPERED` (`summary`). Updated `references/stops-and-recovery.md`.

5. **Uninstall discovery & skill (#22/#24/D-1)**:
   - `agyctl uninstall` searches all candidate data dirs (`--data-dir`, `CLAUDE_PLUGIN_DATA`, `<cfg>/plugins/data/antigravity-dev-*`, `~/.claude/plugins/data/antigravity-dev-*`, `%USERPROFILE%\.antigravity-dev`) and restores from the manifest matching the settings file.
   - Added `plugins/antigravity-dev/skills/uninstall/SKILL.md` (`disable-model-invocation: true`) and updated `README.md` uninstall order (`/antigravity-dev:uninstall`, `claude plugin uninstall antigravity-dev@antigravity-dev`, `claude plugin prune -y`, optional `claude plugin marketplace remove agent-delegation-mcp`).

6. **Defects D-2 & D-4 and E2E runner (#10/#11)**:
   - `parse_agy_stderr` parses whole lines of `Available models:` so `invalid_model` `available` holds full display names or model ids (D-2).
   - `desired_env` (`setup`) and `cmd_quota_record` (`next_model`) now align on `normal` tier / `gemini-4-hydrogen-medium` (`DEFAULT_LADDER[1]`) as the single default/fallback (D-4).
   - `tests/e2e/run_e2e.py` no longer runs `setup` or injects env under `--clean-config`/`--lifecycle`, uses `claude plugin prune -y`, and adds `--login-check-only <CFG_DIR>`.

## Verification

- `python -B -m unittest discover -s tests -v`: **Ran 99 tests in 281.908s — OK** (all SIMULATED, plus read-only real `agy` checks in `RealAgyReadOnlyTests`).
