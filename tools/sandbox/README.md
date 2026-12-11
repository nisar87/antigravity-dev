# Windows Sandbox Kit (`tools/sandbox/`)

Disposable fresh-Windows environment for O3 Scenario S1 (`docs/onboarding/0.10/O3-TEST-PLAN.md`).

## Host Preparation

1. Enable **Windows Sandbox** in Windows Features (requires admin + reboot).
2. Build the local release artifacts into `dist/` (gitignored):
   ```powershell
   python tools/make_release.py --tag v0.10.0-rc1
   ```
3. Generate the ready-to-launch `antigravity-dev.wsb` (creates `sandbox-evidence/` automatically, resolves `dist/` and `sandbox-evidence/` host paths, and keeps `tools/sandbox/antigravity-dev.wsb` untouched):
   ```powershell
   python tools/sandbox/make_wsb.py
   ```
4. Double-click the generated `antigravity-dev.wsb` in the repository root.

## Inside Sandbox

- `C:\agd` is mapped **read-only** to `<repo>\dist`.
- `C:\evidence` is mapped **read-write** to `<repo>\sandbox-evidence`.
- A PowerShell window opens at logon with instructions (no auto-install runs so every user interaction is counted).
- Type the single install command:
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File C:\agd\install.ps1 -ArchivePath C:\agd\antigravity-dev-v0.10.0-rc1.zip
  ```
- **Note on `winget` in Windows Sandbox**: Fresh Windows Sandbox images often lack `winget` (App Installer). If `winget` is missing, `install.ps1` prints a plain-language fallback listing the missing prerequisites and suggesting App Installer from the Microsoft Store.
- After installation, collect evidence into `C:\evidence`:
  ```powershell
  python tools/collect_evidence.py --out C:\evidence
  ```
  (or copy `collect_evidence.py` / extract it from the archive if running without the repo).
