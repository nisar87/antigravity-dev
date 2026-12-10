# antigravity-dev User Guide

Supervised Windows workflow: **Claude** plans, briefs, and audits; **Google Antigravity** (`agy`) writes all code inside a Job-Object launcher (`agy-guard.exe`).

## Install

```powershell
claude plugin marketplace add <path-or-git-url>
claude plugin marketplace add artcar12/agent-delegation-mcp
claude plugin install antigravity-dev@antigravity-dev
```

`agent-delegation-mcp` is required because Claude Code does not auto-add a cross-marketplace dependency's marketplace.

## First run

Inside Claude Code, in your project directory:

```text
/antigravity-dev:antigravity-dev ["project path"] <requirements | resume>
```

Put project paths containing spaces in double quotes (for example `"C:\Users\First Last\proj"`), or run the command from inside the project and pass `.`.
The short form `/antigravity-dev` does not resolve in Claude Code 2.1.337.

## What you are asked and why

On first use, `agyctl ensure` checks prerequisites and asks **only** for what is missing:

1. **Install dependencies (`consent_install_deps`)**: runs `winget` (with `--accept-package-agreements` / `--accept-source-agreements`) for Python 3.12, `uv`, Git, or Antigravity CLI if missing.
2. **Add dependency marketplace (`consent_add_dependency_marketplace`)**: adds `artcar12/agent-delegation-mcp` to `extraKnownMarketplaces` if absent.
3. **Antigravity sign-in (`agy_login`)**: opens a console for Google account login.
4. **Update conflicting user env (`consent_update_user_env`)**: if `HKCU\Environment` has a managed key that overrides `settings.json`, asks consent to run `agyctl set-user-env --yes` (previous values saved in the manifest for `uninstall`). Machine-level (`HKLM`) overrides return `blocked_machine_env` and require an administrator; parent-process overrides return `env_override_parent` (start Claude Code from a new terminal window).
5. **Restart Claude Code (`restart_claude`)**: needed once after `setup` writes 6 `env` keys (`AGY_BIN`, `AGY_MCP_MODEL`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`, `MCP_TIMEOUT`, `AGY_MCP_FATAL_PATTERNS`, `AGY_GUARD_FORCE_JSON`) to your `settings.json` (backup + manifest saved in plugin data dir). Requested requirements/budget are persisted before the restart; after restarting Claude Code, run `/antigravity-dev:antigravity-dev resume` (re-invokes the skill so its allowed tools apply).
6. **Project init + requirements + budget**: confirms initializing `.agent-runs/antigravity-dev/` (never touches `CLAUDE.md` or `.claude/`), your requirements (`R1..Rn`), and iteration budget (default 5) via `AskUserQuestion` in the same turn. In non-interactive `claude -p` runs, pre-approve in the command text; if you reply in a separate message, re-invoke `/antigravity-dev:antigravity-dev resume yes` so the skill's `allowed-tools` apply. Optionally offers `lock-config` (opt-in; unlock requires UAC).

## Daily use

- Start a task: `/antigravity-dev:antigravity-dev <requirements>`
- Resume an interrupted task: `/antigravity-dev:antigravity-dev resume`
- Inside a workflow project, the `SessionStart` hook prints a short `[antigravity-dev]` resume summary; outside workflow projects it is silent.
- Every iteration: `usage-snapshot` -> `models --select` -> `quota-gate` -> `preflight` -> `brief` -> `dispatch_agy` -> `verify-run` -> `usage-snapshot` -> `audit-pack` + `graph context` + `test` -> `verify` -> `outcome`.

## Quota and model behaviour

- **Two pools**: Claude Pro + Google AI Pro baseline without paid overages.
- **Default & per-dispatch model**: `setup` writes `AGY_MCP_MODEL=gemini-4-hydrogen-medium` as the MCP fallback, and each `dispatch_agy` call passes the `model` chosen by `agyctl models --select` explicitly (`-high` only for complex tasks or `>= 2` failures; `-xhigh` never by default).
- **15% reserve & unknown = blocker**: `quota-gate` blocks (exit 8) if weekly/5h remaining fraction is below `0.15` or unknown (`quota_unknown`), or if a 429 block is active.
- **Automatic pause**: on exhaustion, state is preserved and the exact `reset_utc` is reported. Never retries with `force=True` or billing changes.

## Recovery

- **Interrupted session**: run `/antigravity-dev:antigravity-dev resume` (`summary`, `preflight`, `reap` for orphans).
- **Hung run**: `agy-guard.exe` kills the whole process tree at `AGY_GUARD_MAX_SECONDS`; to stop earlier, use `agyctl cancel <run_id>`.
- **Loop / no progress**: stops on exit 5 (3rd reopen of a finding, or no diff progress) and asks you how to proceed.
- **Tamper / protected-file alert**: stops immediately on `PROTECTED_FILE_CHANGED`, `STATE_TAMPERED`, or `CONFIG_LOCK_BROKEN`. See `docs/RECOVERY.md`.

## Uninstall

```powershell
python <plugin-dir>\tools\agyctl.py uninstall --data-dir <data-dir>
claude plugin uninstall antigravity-dev@antigravity-dev
claude plugin prune
claude plugin marketplace remove antigravity-dev
```

`agyctl uninstall` restores only the 5 `env` keys it set (unless you edited them). Project records in `.agent-runs/antigravity-dev/` are left for you to delete. If you enabled `lock-config`, run `agyctl unlock-config <project>` first (UAC prompt).

## Known limitations

- **Supervised only**: never runs unattended or on a schedule; requires your presence and an approved iteration budget.
- **No isolation**: `agy` runs under your **same Windows account** and can read/write anything that account can (including `~/.gemini`, `~/.claude`, `~/.ssh`, and git credentials), and can run git commands. `agy --sandbox` only restricts terminal commands and does not isolate file tools. See `docs/SECURITY.md` for OS-level isolation options.
- **Python required**: `agyctl.py` requires Python 3.12+ (installed via `winget` on consent if missing).
- **agent-delegation MCP servers**: `agent-delegation` registers its `agy`, `codex`, and `opencode` MCP servers in every session. Optional `permissions.deny` entries `"mcp__plugin_agent-delegation_codex-wrapper"` and `"mcp__plugin_agent-delegation_opencode-wrapper"` in your Claude `settings.json` hide the unused ones (the user adds them; the plugin never edits `permissions`).
