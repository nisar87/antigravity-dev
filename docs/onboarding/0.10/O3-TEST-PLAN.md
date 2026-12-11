# Onboarding 0.10 — O3 Real-Environment Test Plan

This document defines the real-environment validation scenarios (**S1–S9**, plus **S5b**) for `antigravity-dev` v0.10.0. All scenarios are executed by the user in real Windows environments (Windows Sandbox for fresh-OS testing, and the development machine for upgrade and Desktop sessions).

See also:
- [DECISIONS.md](DECISIONS.md)
- [DESKTOP.md](DESKTOP.md)
- [INSTALLER.md](INSTALLER.md)
- [MANUAL-INTERACTION-LOG-TEMPLATE.md](MANUAL-INTERACTION-LOG-TEMPLATE.md)
- [Sandbox Kit README](../../../tools/sandbox/README.md)

---

## 1. Interaction Counting Rule

Count **every** action the user must perform from start to working session:
1. **Commands**: Every command typed or pasted into a terminal.
2. **Prompts / Confirmations**: Every `[y/N]`, UAC, folder-trust, or tool-consent answer.
3. **Clicks / UI actions**: Every shortcut click, paste+Enter into Desktop, or manual restart.
4. **Sign-ins (counted separately)**: External authentication steps (Claude account login, Google/Antigravity OAuth) are unavoidable and recorded as a separate `sign-in` count so installer/UX friction is measured cleanly.

---

## 2. 0.9.0 Baseline Table (16 User Steps)

For comparison, the 0.9.0 manual onboarding required **16 user interactions** (excluding sign-ins):

| # | Phase | User Action in 0.9.0 |
|---|---|---|
| 1 | Prereqs | Check/install Python 3.12 (`winget install Python.Python.3.12`) |
| 2 | Prereqs | Check/install Git (`winget install Git.Git`) |
| 3 | Prereqs | Check/install uv (`winget install astral-sh.uv`) |
| 4 | Prereqs | Check/install Antigravity CLI (`winget install Google.AntigravityCLI`) |
| 5 | Prereqs | Install Claude Code CLI |
| 6 | Prereqs | Install Claude Desktop |
| 7 | Plugin | Run `claude plugin marketplace add artcar12/agent-delegation-mcp` |
| 8 | Plugin | Run `claude plugin marketplace add nisar87/antigravity-dev` |
| 9 | Plugin | Run `claude plugin install agent-delegation@agent-delegation-mcp` |
| 10 | Plugin | Run `claude plugin install antigravity-dev@antigravity-dev` |
| 11 | Config | Manually edit `~/.claude/settings.json` (or run setup) for `AGY_BIN` / `MCP_TIMEOUT` / env keys |
| 12 | Guard | Build/verify `agy-guard.exe` |
| 13 | Project | Per-project `.claude/` / `.agent-runs/` setup |
| 14 | Restart | Manually quit and relaunch Claude Desktop so new env/plugins take effect |
| 15 | Session | Open project folder in Claude Desktop |
| 16 | Session | Type/paste `/antigravity-dev:antigravity-dev` prompt to start |

**Target for 0.10.0**: Fresh install + first Desktop session in **<= 5 user interactions** (excluding sign-ins).

---

## 3. Evidence Collection

After each scenario (or after S1/S2/S5/S8/S9), run:

```powershell
python tools/collect_evidence.py --name S1 --out sandbox-evidence
```

This creates a redacted bundle folder, `.zip`, and `SHA256SUMS` containing:
- `journal.json`, `doctor.json`, `desktop-status.json`
- Filtered `installed_plugins.json`, `known_marketplaces.json`, `settings_managed.json` (never whole settings or credentials)
- `guard_states/*.json`, `launcher_config.json`, `versions.json`
- `manual-interaction-log.md` (fill in the interaction table)

---

## 4. Test Scenarios

### S1: Fresh Windows (Windows Sandbox)

- **Preconditions**:
  - Windows 11 Pro/Enterprise with **Windows Sandbox** feature enabled.
  - Host `dist/` built via `python tools/make_release.py --tag v0.10.0-rc1` and `antigravity-dev.wsb` generated via `python tools/sandbox/make_wsb.py` (which also creates `sandbox-evidence/`).
- **Exact User Steps**:
  1. Double-click the generated `antigravity-dev.wsb` to launch Sandbox (PowerShell opens at logon with instructions; no auto-install). *(1)*
  2. Type the single install command shown:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File C:\agd\install.ps1 -ArchivePath C:\agd\antigravity-dev-v0.10.0-rc1.zip
     ```
     *(2)*
     > **Note on `winget` in Sandbox**: Windows Sandbox may lack `winget` (App Installer). If `winget` is missing, `install.ps1` prints a plain-language fallback listing App Installer (Microsoft Store) and the missing prerequisites (`Python 3.12`, `Git`, `uv`, `Antigravity CLI`, `Claude Code`, `Claude Desktop`). Install App Installer / prerequisites if prompted and re-run the command.
  3. Review the consolidated summary and answer `y` at `Proceed with installation? [y/N]`. *(3)*
  4. Complete sign-ins when prompted (Claude account, Antigravity `agy` Google OAuth). *(sign-in, counted separately)*
  5. Collect evidence into `C:\evidence`:
     ```powershell
     python -B C:\agd\collect_evidence.py --name S1 --out C:\evidence
     ```
     *(or run from extracted archive / repo copy if needed)*.
- **Expected Messages**:
  - `=== Antigravity Dev Installer (v0.10.0-rc1) ===`
  - Consolidated `[INSTALL]` / `[REUSE]` list for all 6 tools, marketplaces, plugins, `agy-guard.exe`, managed env keys, and launcher.
  - `Installation complete. Launch anytime with 'antigravity-dev' or 'Antigravity Dev' in the Start Menu.`
- **Pass Criteria**:
  - Archive SHA-256 verified before extraction.
  - All missing prerequisites installed via pinned `winget` IDs (or plain-language fallback shown if `winget` absent).
  - `journal.json` has `"state": "completed"`.
  - `agyctl doctor --json` reports healthy.
- **Interaction Count**: 3 user steps (+ sign-ins).

---

### S2: Existing 0.9.0 Upgrade on Development Machine

> [!IMPORTANT]
> **Backup & Rollback Plan (Perform BEFORE S2)**
> 1. **Backup**:
>    ```powershell
>    $bak = "$env:USERPROFILE\.antigravity-dev-backup-090-$(Get-Date -Format yyyyMMdd-HHmmss)"
>    New-Item -ItemType Directory -Path $bak -Force | Out-Null
>    Copy-Item "$env:USERPROFILE\.claude\settings.json" "$bak\settings.json" -ErrorAction SilentlyContinue
>    Copy-Item "$env:USERPROFILE\.claude\plugins\installed_plugins.json" "$bak\installed_plugins.json" -ErrorAction SilentlyContinue
>    Copy-Item "$env:USERPROFILE\.claude\plugins\known_marketplaces.json" "$bak\known_marketplaces.json" -ErrorAction SilentlyContinue
>    Copy-Item "$env:USERPROFILE\.antigravity-dev" "$bak\antigravity-dev-data" -Recurse -ErrorAction SilentlyContinue
>    ```
> 2. **Rollback** (if S2 fails or leaves broken state):
>    ```powershell
>    # Restore backed-up files from $bak
>    Copy-Item "$bak\settings.json" "$env:USERPROFILE\.claude\settings.json" -Force
>    Copy-Item "$bak\installed_plugins.json" "$env:USERPROFILE\.claude\plugins\installed_plugins.json" -Force
>    Copy-Item "$bak\known_marketplaces.json" "$env:USERPROFILE\.claude\plugins\known_marketplaces.json" -Force
>    if (Test-Path "$bak\antigravity-dev-data") {
>        Remove-Item "$env:USERPROFILE\.antigravity-dev" -Recurse -Force -ErrorAction SilentlyContinue
>        Copy-Item "$bak\antigravity-dev-data" "$env:USERPROFILE\.antigravity-dev" -Recurse -Force
>    }
>    ```

- **Preconditions**: Existing 0.9.0 install on dev machine; backup completed per above.
- **Exact User Steps**:
  1. Run:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File .\dist\install.ps1 -ArchivePath .\dist\antigravity-dev-v0.10.0-rc1.zip
     ```
     *(1)*
  2. Answer `y` to `Proceed with installation? [y/N]`. *(2)*
  3. Run `python tools/collect_evidence.py --name S2 --out sandbox-evidence`.
- **Expected Messages**:
  - `[REUSE]` shown for already-installed tools (no redundant `winget install` calls).
  - `agy-guard.exe` rebuilt and self-tested; `AGY_BIN` and managed env keys updated.
  - Unrelated plugins and unrelated `settings.json` keys preserved untouched.
- **Pass Criteria**:
  - `agyctl doctor --json` passes with 0 errors.
  - Existing non-antigravity settings/plugins are byte-preserved in `settings.json`.
  - `journal.json` shows `"state": "completed"`.
- **Interaction Count**: 2 user steps (0 sign-ins).

---

### S3: Interrupted Install Then Rerun

- **Preconditions**: Clean or test `--data-dir` (or Sandbox).
- **Exact User Steps**:
  1. Start `powershell -NoProfile -ExecutionPolicy Bypass -File .\dist\install.ps1 -ArchivePath <zip>` and press `Ctrl+C` during the `agyctl install` phase (e.g. while building `agy-guard.exe` or adding marketplace). *(1–2)*
  2. Re-run the exact same command `powershell -NoProfile -ExecutionPolicy Bypass -File .\dist\install.ps1 -ArchivePath <zip>` and answer `y`. *(3–4)*
- **Expected Messages**:
  - Second run detects prior journal state, resumes/completes idempotently without duplicating entries or corrupting `settings.json`.
- **Pass Criteria**:
  - `journal.json` transitions cleanly to `"state": "completed"`.
  - `settings.json` is valid JSON with all managed keys intact.
- **Interaction Count**: 4 user steps (includes deliberate interrupt).

---

### S4: Path With Spaces and Custom `-InstallDir`

- **Preconditions**: Sandbox or clean custom directory.
- **Exact User Steps**:
  1. Run:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File .\dist\install.ps1 -ArchivePath .\dist\antigravity-dev-v0.10.0-rc1.zip -InstallDir "$env:LOCALAPPDATA\Antigravity Dev Custom"
     ```
     *(1)*
  2. Answer `y` at prompt. *(2)*
  3. Run `agyctl doctor --data-dir "$env:LOCALAPPDATA\Antigravity Dev Custom" --json`.
- **Expected Messages**:
  - Guard binary built at `<InstallDir>\bin\agy-guard.exe` (path with spaces).
  - Launcher `antigravity-dev.cmd` and shortcut work without quoting errors.
- **Pass Criteria**:
  - `AGY_BIN` in `settings.json` points to the quoted/valid path with spaces.
  - `agyctl doctor --json` passes; `agy-guard.exe --self-test` passes.
- **Interaction Count**: 2 user steps.

---

### S5: First Desktop Session (End-to-End Throwaway Demo Project)

- **Preconditions**: S1 or S2 completed; throwaway demo project created (e.g. `mkdir C:\temp\o3-demo; cd C:\temp\o3-demo; git init`).
- **Exact User Steps**:
  1. Launch `antigravity-dev C:\temp\o3-demo` (or click **Antigravity Dev** in Start Menu and select folder). *(1)*
  2. In Claude Desktop, paste the clipboard command `/antigravity-dev:antigravity-dev "C:\temp\o3-demo" Create a tiny hello.py script and test it` and press Enter. *(2)*
  3. Review and approve the **one consolidated confirmation** (if prompted). *(3)*
  4. Observe the single small delegated task run via `agy-guard.exe`, completion via `agyctl await-run`, and final audit summary.
  5. Collect evidence (`python tools/collect_evidence.py --name S5 --out sandbox-evidence`).
- **Expected Messages**:
  - Launcher copies `/antigravity-dev:antigravity-dev ...` to clipboard and prints 3 plain steps.
  - Skill runs `ensure`, acquires `supervisor.lock`, dispatches `agy`, waits via `agyctl await-run`, and reports verified result.
- **Pass Criteria**:
  - `guard_states/*.json` shows `"state": "exited"`, `"exit_code": 0`, and non-empty `"ended_utc"`.
  - No premature completion; `hello.py` exists and passes in `C:\temp\o3-demo`.
- **Interaction Count**: 3 user steps (excluding initial sign-ins).

---

### S5b: Experimental `claude://code/new` Link Check

- **Preconditions**: Claude Desktop installed; S5 environment ready.
- **Exact User Steps**:
  1. Run:
     ```powershell
     antigravity-dev --desktop-link C:\temp\o3-demo "say hello"
     ```
     *(1)*
  2. Observe whether Claude Desktop opens directly to a new Code session in `C:\temp\o3-demo` with the prompt pre-filled, or opens without folder/prompt (in which case clipboard fallback is already populated).
- **Expected Messages**:
  - Prints experimental notice, copies command to clipboard as fallback, and invokes `claude://code/new?folder=...&prompt=...`.
- **Pass Criteria**:
  - Record exact Desktop behavior (supported vs ignored/partial) in `manual-interaction-log.md` to decide whether `--desktop-link` can graduate in a future release. Default remains clipboard.

---

### S6: Desktop Restart Consent Path

- **Preconditions**: Claude Desktop running.
- **Exact User Steps**:
  1. While **idle** (no active `agy-guard` runs or locks): run `agyctl desktop-restart` (or trigger via setup). *(1)*
  2. Observe graceful close (`CloseMainWindow`, up to 20 s wait; or tray-Quit prompt if minimized to tray) and relaunch via `AppUserModelID`. *(0–1)*
  3. Optional negative check: while a guard run is active, verify `desktop-restart` refuses without killing Desktop.
- **Expected Messages**:
  - Never force-kills `Claude.exe`.
  - If minimized to tray, prints plain-language system-tray Quit instructions.
- **Pass Criteria**:
  - Desktop closes cleanly and relaunches; active runs are never terminated.

---

### S7: Second Project (No Per-Project Setup)

- **Preconditions**: S5 completed; create a second empty git repo `C:\temp\o3-demo-2` (`git init`) with **zero** `.claude/` or `.agent-runs/` files.
- **Exact User Steps**:
  1. Run `antigravity-dev C:\temp\o3-demo-2`. *(1)*
  2. Paste clipboard command and press Enter. *(2)*
- **Expected Messages**:
  - Skill runs immediately using global user-scope plugins and `settings.json` env; `ensure` reports `actions: ["none"]` (no per-project setup needed).
- **Pass Criteria**:
  - Zero per-project install prompts; session starts cleanly in `C:\temp\o3-demo-2`.

---

### S8: `doctor` / `repair` After Deleting `agy-guard.exe`

- **Preconditions**: Installed environment.
- **Exact User Steps**:
  1. Delete `<data_dir>\bin\agy-guard.exe`. *(1)*
  2. Run `agyctl doctor --json` — observe it reports missing/unhealthy guard binary. *(2)*
  3. Run `agyctl repair` (or `agyctl install --yes-consented`). *(3)*
  4. Re-run `agyctl doctor --json`.
- **Expected Messages**:
  - `doctor` clearly flags missing `agy-guard.exe`.
  - `repair` rebuilds `agy-guard.exe` from source and runs `--self-test`.
- **Pass Criteria**:
  - `agyctl doctor --json` returns healthy after repair; `agy-guard.exe` hash matches `agy-guard.exe.sha256`.

---

### S9: Uninstall

- **Preconditions**: Installed environment (test in Sandbox or after S2–S8).
- **Exact User Steps**:
  1. Run `agyctl uninstall` (confirm if prompted). *(1–2)*
  2. Run `agyctl doctor --json` and inspect `~/.claude/settings.json` and Start Menu.
- **Expected Messages**:
  - Removes managed env keys, `antigravity-dev` plugin/marketplace, `agy-guard.exe`, launcher, and Start Menu shortcut.
  - Preserves unrelated user settings and unrelated plugins.
- **Pass Criteria**:
  - Unrelated `settings.json` keys and plugins remain intact; managed keys and Start Menu shortcut are removed.
