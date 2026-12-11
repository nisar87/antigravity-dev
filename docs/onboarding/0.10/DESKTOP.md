# Claude Desktop Launch & Deep-Link Investigation (v0.10 O2c)

- **Date**: 2026-12-11
- **Observed Desktop Package**: `Claude` (`PackageFamilyName`: `Claude_pzs8sxrjxfjjc`, version `19.9903.0.0`, MSIX)
- **Method**: Read-only queries (`Get-StartApps`, `Get-AppxPackage`, `HKCU\Software\Classes\claude`, `claude --help`, and read-only inspection of `AppxManifest.xml` / `app.asar`). Real Claude Desktop was never started, stopped, or modified.

---

## Read-Only Findings

1. **Start Menu / AppUserModelID (`Get-StartApps`)**:
   - `Get-StartApps` returns `AppID: Claude_pzs8sxrjxfjjc!Claude` for the MSIX app (`Name: Claude`).
   - Note: Browser PWAs (e.g., `Chrome._crx_...`) can also register `Name: Claude`, so `antigravity-dev` filters specifically for `Claude_*!Claude` (MSIX `PackageFamilyName!Claude`) when resolving the Desktop AppUserModelID.
2. **Windows Protocol Registration (`HKCU\Software\Classes\claude` & `AppxManifest.xml`)**:
   - `HKCU\Software\Classes\claude` sets `URL Protocol = ""` and `(default) = "URL:claude"`.
   - `shell\open\command` `(default)` is `"<WindowsApps>\Claude_19.9903.0.0_x64__pzs8sxrjxfjjc\app\Claude.exe" -- "%1"`.
   - `AppxManifest.xml` declares `<uap3:Protocol Name="claude" Parameters="-- &quot;%1&quot;" />` and `AppExecutionAlias` entries for `Claude` and helper binaries.
3. **Claude CLI (`claude --help`)**:
   - `claude --desktop` is documented only for `--continue` or `--resume <id>` ("Open in the Claude Desktop app instead of the terminal (with --continue or --resume <id> to pick the session)"), not for starting a new session in an arbitrary folder with a new prompt.
4. **Desktop Deep-Link Status (`claude://`)**:
   - `app.asar` (`claudeURLHandler`) contains internal handlers for `claude://code/new` (used by OS jump-list `desktop_action` and internal `ccd` alias) and `claude://resume?session=<id>`, where `code/new` reads `q`/`prompt` and `folder` and validates folders asynchronously against its git worktree store before navigating or silently dropping the link on error.
   - **No publicly documented, guaranteed `claude://` deep link exists** to open a new Claude Desktop Code session in an arbitrary local folder with an initial prompt across Desktop releases. Per O2c design policy, `antigravity-dev` never invents or depends on undocumented deep links.

---

## Chosen Launch & Restart Behaviour

1. **Default Desktop Flow (`antigravity-dev`)**:
   - Resolve Claude Desktop's `AppUserModelID` dynamically via `Get-StartApps` (`Claude_*!Claude`).
   - Copy the start command to the clipboard:
     ```text
     /antigravity-dev:antigravity-dev "<folder>" <requirements or @file>
     ```
   - Launch/focus Claude Desktop via `explorer.exe shell:AppsFolder\<AppUserModelID>`.
   - Print 3 plain steps for the user:
     1. In Claude Desktop's **Code** tab, click **New session**.
     2. Choose the project folder (`<folder>`).
     3. Paste (`Ctrl+V`) and press **Enter**.
2. **Terminal Alternative (`antigravity-dev --terminal`)**:
   - Writes a session settings JSON file with the 6 managed `env` keys and starts `claude --settings <file>` (per O1 E2) inside `<folder>` with the start text.
3. **Desktop Restart Consent**:
   - If Desktop is running and started before the plugin install/upgrade timestamp, explains in one sentence why a restart is needed, refuses to restart if any `agy-guard`/`agy` run or project supervisor lock is active, asks `(y/N)` consent noting open sessions will close and can be reopened from the sidebar, requests graceful `CloseMainWindow()` (wait up to 20 s, never kills), falls back to system-tray Quit instructions if still running, relaunches via `AppUserModelID`, and re-checks status.
