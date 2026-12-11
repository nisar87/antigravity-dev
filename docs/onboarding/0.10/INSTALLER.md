# Onboarding v0.10 Installer & Launcher Architecture (O2c)

- **Date**: 2026-12-11
- **Branch**: `onboarding/0.10`
- **Primary Target**: Claude Desktop (Windows 10/11 x64 MSIX) + Claude Code CLI compatibility
- **Design Basis**: [O1-CONFIG-SPIKE.md](O1-CONFIG-SPIKE.md), [DESKTOP.md](DESKTOP.md), [DECISIONS.md](DECISIONS.md)

---

## One-Line Install

```powershell
irm https://github.com/nisar87/antigravity-dev/releases/latest/download/install.ps1 | iex
```

Or download `install.ps1` from a tagged release asset (`releases/download/<tag>/install.ps1`) and run `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1` (supports `-Yes`, `-DryRun`, `-InstallDir <dir>`, `-Tag <tag>`, `-ArchivePath <zip>`).

---

## Overview

Onboarding v0.10 splits installation and launch into three lightweight, stdlib-only layers:

1. **`install.ps1`** (repo root, PowerShell 5.1 compatible, `< 250` lines):
   - Encapsulates all logic inside `Invoke-AntigravityDevInstall` so `irm | iex` and dot-sourced runs report failures cleanly with `return` and `$global:LASTEXITCODE` without ever calling `exit` to close the caller's PowerShell window (`AUD-O2b-01`).
   - Test hooks live strictly in `install.testhooks.ps1` (dot-sourced only when `AGYINST_TEST=1` and located beside the script) and are stripped from `dist/install.ps1` by [`tools/make_release.py`](../../../tools/make_release.py) (`AUD-O2b-02`).
   - Pins all 6 prerequisites in a single top-level table (`Python.Python.3.12` `3.12.10`, `Git.Git` `2.56.1`, `astral-sh.uv` `0.13.14`, `Google.AntigravityCLI` `1.5.27`, `Anthropic.ClaudeCode` `2.1.332`, `Anthropic.Claude` `18.57950.2`) (`AUD-O2b-06`).
   - Detects Claude Desktop (MSIX `Claude_*` via `Get-AppxPackage`, `%LOCALAPPDATA%\AnthropicClaude`, or `winget list --id Anthropic.Claude --exact`) and lists missing Desktop + CLI installs in **one consolidated consent** (`AUD-O2b-05`).
   - Installs Claude Code via `winget Anthropic.ClaudeCode --exact` first, falling back to `https://claude.ai/install.ps1` only when `winget` is unavailable, and verifies `Get-AuthenticodeSignature` signer `"Anthropic, PBC"` before use (`AUD-O2b-04`).
   - Downloads the deterministic release asset (`releases/download/<tag>/antigravity-dev-<tag>.zip`), verifies the SHA-256 embedded by `tools/make_release.py` (`AUD-O2b-03`), runs `agyctl.py install --yes-consented`, and finishes with guided Claude Desktop restart consent.
2. **`agyctl.py` transactional installer** (`install`, `doctor`, `repair`, `update`, `uninstall`, `desktop-status`, `desktop-restart`):
   - Persists progress at `<data_dir>\install\journal.json` (`%USERPROFILE%\.antigravity-dev\install\journal.json` by default) and executes an ordered, idempotent, resumable transaction with reverse rollback.
3. **`antigravity-dev` launcher** ([`tools/launcher.py`](../../../tools/launcher.py) + `<data_dir>\bin\antigravity-dev.cmd` + Start Menu `"Antigravity Dev.lnk"`):
   - Supports `antigravity-dev` (cwd), `<folder>`, `<github url>` (clones into remembered `projects_dir` in `<data_dir>\config.json`; asks once on first run), `new <name>` (`git init`), `--req "<text>"` / `--req <file>` (or auto-detects `REQUIREMENTS.md` / `docs/requirements*.md`), `--terminal` (runs `claude --settings <file>` per O1 E2), `--desktop-link` (experimental, off by default: opens `claude://code/new?folder=...&prompt=...` while still copying the start command to clipboard as fallback), plus `doctor`, `repair`, `update`, `uninstall`.
   - Flow: readiness check (`doctor`; offers `repair` in plain words) -> Desktop status & guided restart consent -> open Desktop via `AppUserModelID` (`Get-StartApps`), copy `/antigravity-dev:antigravity-dev "<folder>" <requirements or @file>` to clipboard, and print 3 plain steps ([DESKTOP.md](DESKTOP.md)).

---

## Ordered Installation Steps

`agyctl install` executes these steps in order:

1. **`marketplaces_add`**: Registers `agent-delegation-mcp` (`artcar12/agent-delegation-mcp`) **before** `antigravity-dev` (pinned to the release tag) so cross-marketplace dependency resolution succeeds in one pass (O1 E7).
2. **`plugin_install`**: Installs `antigravity-dev@antigravity-dev --scope user -y` (and `agent-delegation@agent-delegation-mcp` if not auto-installed).
3. **`verify_versions`**: Confirms both plugins appear in `<claude_config>\plugins\installed_plugins.json` matching `.claude-plugin/plugin.json`.
4. **`guard_build_and_test`**: Compiles `agy-guard.exe` from `guard/AgyGuard.cs` using `csc.exe` (SHA-256-verified prebuilt fallback only when `csc.exe` is absent) and runs a live Job-Object + `ended_utc` self-test in an isolated lock namespace.
5. **`launcher_shortcut`**: Installs `<data_dir>\bin\launcher.py`, `<data_dir>\bin\agyctl.py`, `<data_dir>\bin\antigravity-dev.cmd`, and Start Menu `Programs\Antigravity Dev.lnk` (user Start menu, no admin).
6. **`settings_env` (LAST)**: Written **only after** `agy-guard.exe` exists and passes its self-test. Backs up `settings.json`, merges only the 6 managed `env` keys, and atomically replaces `settings.json` (untouched byte-for-byte if nothing changed).

---

## Guided Desktop Restart Consent

Used both at the end of `install.ps1` and on every `antigravity-dev` Desktop launch:

1. Compares earliest running Claude Desktop start time against the plugin install/upgrade timestamp.
2. If restart is needed, explains in **one sentence** why (an app started before installation cannot see the new skill).
3. Checks for active `agy-guard` / `agy` processes, running guard states, live run records, or held project supervisor locks; if any are active, refuses to restart and instructs the user to finish and run `antigravity-dev` again.
4. Otherwise asks consent (`y/N`) noting that open Desktop sessions will close and can be reopened from the sidebar.
5. On `y`: calls `CloseMainWindow()` on Desktop main windows and waits up to 20 s (**never kills**); if still running, asks the user to quit via the system-tray icon (`right-click -> Quit`) and press Enter, then relaunches via `AppUserModelID` and re-checks status.

---

## Supervisor Lock Per Project (`supervisor.lock`)

To prevent multiple Claude sessions from supervising the same project concurrently:

- **Lock file**: `<project>\.agent-runs\antigravity-dev\supervisor.lock` (JSON), recording the nearest ancestor `claude.exe` owner (`pid` + process creation timestamp/date), non-sensitive session env presence/values (e.g. `CLAUDE_CODE_SESSION_ID`), project path, `acquired_utc`, and `heartbeat_utc`.
- **Atomic acquisition & ownership**: Acquired atomically under a per-project kernel mutex via exclusive temp creation + `os.replace`. Ownership matches **both `pid` and creation time** (defeating PID reuse). Heartbeat age is informational only and never triggers automatic takeover.
- **Stale vs. live locks**:
  - If the owning process is gone (or PID was reused), `agyctl lock acquire` takes over automatically and explains so in plain words.
  - If the owning process is still live in another session, `agyctl` refuses with exit code `10`: `"Another Claude session started at HH:MM is already supervising this project. Finish or close it first."`.
- **Lifecycle & enforcement**:
  - `SKILL.md` Start step runs `agyctl lock acquire <dir>` right after readiness (`ensure`), before project state/init.
  - `preflight`, `init-project`, `brief`, `verify-run`, `await-run`, `outcome`, `run-result` (project writes), `usage-snapshot`, `state` writes, `finding`, `verify`, `progress`, `log`, `audit-pack`, and `test` verify ownership and refresh `heartbeat_utc`.
  - Normal completion (`state --status done` / `lock release`) and `uninstall` release the caller's lock.
- **Manual release**:
  - `agyctl lock release <dir>` releases only a lock owned by the calling session.
  - `agyctl lock release <dir> --other --i-understand` overrides another session's lock; **never** run automatically — documented as requiring the user's explicit request.
- **Projects registry (`<data_dir>\projects.json`)**: Records supervised project paths and last-used timestamps so `has_active_runs_or_locks` (Desktop restart consent) checks real live locks across all known projects.

---

## Rollback & What Is Changed on a Machine

Run `antigravity-dev uninstall --restore` (or `python <plugin-dir>\tools\agyctl.py uninstall --restore`) to restore the journal backups (`settings.json` byte-for-byte, `HKCU` values, `agy-guard.exe`, `setup-manifest.json`) and reinstall the previous plugin version via `claude plugin install` if its cache folder is gone.

| Item | Change | Reversible via `uninstall` / Rollback? |
|---|---|---|
| Missing prerequisites (`desktop`, `claude`, `python >= 3.12`, `git`, `uv`, `agy`) | Installed only if missing (Store stub `python.exe` rejected) | Managed by winget |
| `<claude_config>\plugins\known_marketplaces.json` & cache | Adds `agent-delegation-mcp` and `antigravity-dev` | Yes (removes only newly added) |
| `<claude_config>\plugins\installed_plugins.json` | Installs `antigravity-dev` and `agent-delegation` (`user` scope) | Yes (uninstalls only newly added) |
| `<data_dir>\bin\agy-guard.exe`, `antigravity-dev.cmd`, `launcher.py`, `agyctl.py` | Guard binary + launcher files | Yes (`uninstall` & reverse rollback) |
| Start Menu `Programs\Antigravity Dev.lnk` | Shortcut targeting `antigravity-dev.cmd` | Yes (`uninstall` & reverse rollback) |
| `<claude_config>\settings.json` (`env` block) | 6 managed keys only; all other settings preserved | Yes (byte-for-byte backup restore) |
| Windows Registry (`HKCU\Environment`, `HKLM`) | **Never modified** by O2c (`E1` proves `settings.json` wins) | N/A (read-only conflict reporting) |

---

## Manual-Interaction Count (0.9.0 NU Baseline vs. 0.10 Expected)

Baseline source: [`NU-RESULTS.md`](../../evidence/real/NU-RESULTS.md) (16 manual interventions `MI-1`..`MI-16` on v0.9.0).

| Flow | Manual Interactions | Breakdown |
|---|---|---|
| **v0.9.0 NU Baseline** | **16 steps (`MI-1`..`MI-16`)** | `MI-1` Claude install/login, `MI-2` Python PATH/Store stub check, `MI-3` `marketplace add antigravity-dev`, `MI-4` `marketplace add agent-delegation-mcp`, `MI-5` `plugin install` + `list`, `MI-6` manual CLI slash command + path quoting, `MI-7` `setup` consent, `MI-8` broken `claude --continue` restart, `MI-9` re-type slash command + reqs, `MI-10` HKCU env override loop, `MI-11` project init/req/budget confirmation, `MI-12` `agy` login / deps consent, `MI-13` blocked `/antigravity-dev:uninstall`, `MI-14` terminal `agyctl uninstall` fallback, `MI-15` manual `claude plugin uninstall/prune/marketplace remove`, `MI-16` manual `.agent-runs`/`__pycache__` cleanup |
| **v0.10 O2c Expected** | **3–4 unavoidable steps** *(+1 `agy` login if first-time)* | 1. Run `irm ... \| iex` + **1 consolidated install consent** (`install.ps1` handles all 6 tools, marketplaces, plugins, guard, launcher, `settings.json`).<br>2. **1 guided Desktop restart consent** (`y/N`, skipped if Desktop not running).<br>3. Run `antigravity-dev` -> paste clipboard command in Desktop **New session** (`3 plain steps`).<br>4. **1 consolidated project confirmation** (stack, test command, `R1..Rn`, scope, budget) in `SKILL.md`. |
