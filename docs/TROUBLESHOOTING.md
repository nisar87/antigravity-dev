# Troubleshooting

Symptom -> cause -> fix reference for `antigravity-dev` on Windows 10/11.

---

### 1. Python Store stub (`Python was not found; run without arguments to install from the Microsoft Store`)
- **Cause:** Windows App Execution Alias intercepts `python` when Python 3.12+ is not installed on `PATH`.
- **Fix:** Install Python 3.12 via winget and open a new terminal:
  ```powershell
  winget install -e --id Python.Python.3.12
  ```

### 2. Plugin "failed to load" (`agent-delegation` dependency missing)
- **Cause:** `antigravity-dev` depends on `agent-delegation@agent-delegation-mcp`, and Claude Code does not automatically add a cross-marketplace dependency's marketplace.
- **Fix:** Add the dependency marketplace first, then reinstall:
  ```powershell
  claude plugin marketplace add artcar12/agent-delegation-mcp
  claude plugin install antigravity-dev@antigravity-dev
  ```

### 3. `dispatch_agy` unavailable after initial setup
- **Cause:** `setup` wrote the 6 required `env` keys to `settings.json`, which Claude Code only reads at process startup; also, skill `allowed-tools` only apply when the skill is invoked.
- **Fix:** Restart Claude Code and run:
  ```text
  /antigravity-dev:antigravity-dev resume
  ```

### 4. Restart asked again (`restart_loop` or repeated `restart_claude`)
- **Cause:** An environment variable in `HKCU\Environment`, `HKLM\...\Environment`, or the parent terminal process is overriding `settings.json`, or the current Claude Code session's `agent-delegation` MCP server started before `setup`. (The MCP server age check inspects only descendants of the current Claude Code process and ignores other Claude Code sessions; if no Claude ancestor is found, `ensure` reports `mcp_age_check: "skipped"` and `verify-run` acts as the hard backstop.)
- **Fix:** Check the source reported by `agyctl ensure`:
  - **`consent_update_user_env` (HKCU override):** approve updating `HKCU\Environment` via `agyctl set-user-env --yes` (previous values are saved for `uninstall`).
  - **`blocked_machine_env` (HKLM override):** an administrator must update or remove the machine-level variable in System Environment Variables.
  - **`env_override_parent` (parent process env):** close the terminal and start Claude Code from a fresh terminal window.
  - **`stale_mcp_servers` (current session MCP server older than setup):** restart Claude Code and run `/antigravity-dev:antigravity-dev resume`. Do not close other Claude Code windows or kill external PIDs.

### 5. Quota stop (exit `8`) with reset time
- **Cause:** `agyctl quota-gate` detected a 429 block or remaining weekly/5h quota below the **15% reserve** (`0.15`).
- **Fix:** Wait until the reported `reset_utc` time; `quota-gate` unblocks automatically afterwards. Never pass `force=True` or alter billing.

### 6. Unknown quota (`quota_unknown`, exit `8`)
- **Cause:** `agy usage --json` failed or returned unparseable output, so `quota-gate` refuses to guess.
- **Retry:** `quota-gate` automatically retries a failed usage read twice (5 s then 15 s backoff, 3 attempts total), then blocks with exit `8` if all attempts fail.
- **Fix:** Run `agy usage --json` in a terminal to check if `agy` is signed in and reachable, then retry.

### 7. Invalid model (`invalid model selection`)
- **Cause:** The selected model ID is unavailable or deprecated on your `agy` account.
- **Fix:** `agyctl quota-record --from-run <run_id>` records the model in `<data_dir>\invalid-models.json` and returns `next_model`. To reset the blocklist later, delete `<data_dir>\invalid-models.json`.

### 8. `agy` sign-in required (`agy_login`)
- **Cause:** `agy` is installed but not authenticated to a Google AI Pro account.
- **Fix:** Approve `agyctl login` (opens a console window for interactive Google sign-in), complete login, verify `agy models` succeeds, then re-run `/antigravity-dev:antigravity-dev resume`.

### 9. Duplicate run refused (exit `75`)
- **Cause:** `agy-guard.exe` enforces one active `--print` dispatch per workspace (named mutex) and `AGY_GUARD_MAX_PARALLEL` (default `1`) across workspaces.
- **Fix:** Run `agyctl preflight` and `list_runs`. Wait for the active dispatch to finish, or if hung, run `agyctl cancel <run_id>` (or `agyctl cancel --all-plugin-runs`).

### 10. Timeout (exit `124`) and cancel
- **Cause:** A dispatch exceeded `AGY_GUARD_MAX_SECONDS` (default `3900` s) or was cancelled via `agyctl cancel <run_id>`.
- **Fix:** `agy-guard.exe` kills the entire Job Object process tree. Inspect partial work with `agyctl audit-pack <dir>`, split large requirements into smaller steps, and resume.

### 11. Stale run records (`stale_run_records`)
- **Cause:** A previous `agent-delegation` run record remained on disk after a crash or PID reuse.
- **Fix:** `agyctl preflight` checks PID image name (`agy.exe` / `agy-guard.exe`) and process creation time; stale records are marked `stale`. Run `agyctl reap` if any orphan processes remain.

### 12. `TAMPERED` / `PROTECTED_FILE_CHANGED` / `security-check` failures (exit `9`)
- **Cause:**
  - `TAMPERED`: `<project>\.agent-runs\antigravity-dev\state.json` differs from the mirror in `<data_dir>\projects\<sha16>\state.json`.
  - `PROTECTED_FILE_CHANGED` / `CONFIG_LOCK_BROKEN`: `CLAUDE.md` or `.claude/settings*.json` was modified or unlocked.
  - `security-check` exit `9`: `AGY_BIN` is not `agy-guard.exe`, `AGY_GUARD_ENV_MODE=inherit`, or `.git/config` has dangerous keys (`fsmonitor`, `hooksPath`, etc.).
- **Fix:** Inspect `git diff -- CLAUDE.md .claude` and compare both `state.json` copies before restoring. Fix `AGY_BIN` / `.git/config` before dispatching again.

### 13. Uninstall leftovers
- **Cause:** `uninstall` intentionally leaves `<project>\.agent-runs\antigravity-dev\` and cannot remove `lock-config` ACLs without elevation.
- **Fix:** If `lock-config` was used, run `agyctl unlock-config <project>` (UAC prompt). Delete `<project>\.agent-runs\antigravity-dev\` manually if no longer needed.

### 14. MSIX-virtualized `%LOCALAPPDATA%`
- **Cause:** The MSIX-packaged Claude Desktop app virtualizes `%LOCALAPPDATA%` writes to `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Local\...`, hiding them from non-packaged terminal processes.
- **Fix:** By design, `agyctl` and `agy-guard.exe` store state under `%USERPROFILE%\.antigravity-dev\` (not virtualized) and use kernel-global named mutexes (`Local\AgyGuard-*`). Do not override `AGY_GUARD_STATE_DIR` or `AGYCTL_DATA_DIR` into `%LOCALAPPDATA%` if mixing Desktop and terminal sessions.

### 15. Guard bypassed (exit 9 from verify-run)
- **Cause:** The `agent-delegation` MCP server was started before `setup` wrote `AGY_BIN` to `settings.json`, so `dispatch_agy` launched `agy.exe` directly instead of `agy-guard.exe`. `agyctl verify-run <run_id>` detected `argv[0]` was not `agy-guard.exe`, tree-killed the run's PID, and marked the iteration `blocked`.
- **Fix:** Restart Claude Code (so the MCP server picks up the new `settings.json` environment) and run:
  ```text
  /antigravity-dev:antigravity-dev resume
  ```

### 16. Permission denied after answering `"yes"` (`--continue "yes"`)
- **Cause:** Answering a confirmation in a separate follow-up message (or `claude -p --continue "yes"`) runs outside the skill turn, so the skill's `allowed-tools` are not active.
- **Fix:** Answer interactive prompts via `AskUserQuestion` in the same turn, pre-approve consents in `claude -p` command text, or re-invoke the skill with:
  ```text
  /antigravity-dev:antigravity-dev resume yes
  ```
