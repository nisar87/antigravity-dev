# Dev Report 10 — Iteration 20 (Release Packaging Fixes 0.9.0)

Base commit: `9307c8a`. Release-quality packaging fixes only; no new features.

## Summary of changes

1. **Audit log (`docs/development/audit-log.md`)**:
   - Appended verbatim the release 0.9.0 auditor verdict (`9307c8a`) with findings `R20-1..R20-4`.
2. **R20-1 (`tools/` layout & test-only `mock_agy.py`)**:
   - Moved `plugins/antigravity-dev/bin/` to `plugins/antigravity-dev/tools/` (`agyctl.py`, `agy-guard.exe`) and updated all references in `hooks/hooks.json`, `skills/antigravity-dev/SKILL.md`, `skills/antigravity-dev/references/loop.md`, `skills/uninstall/SKILL.md`, `guard/build.cmd`, `tools/agyctl.py`, `README.md`, `docs/USER-GUIDE.md`, `docs/RECOVERY.md`, `docs/SECURITY.md`, `docs/DECISIONS.md`, `docs/REQUIREMENTS.md`, and `tests/`.
   - Moved `mock_agy.py` out of the plugin to `tests/mock_agy.py`.
3. **R20-2 (guard built from source at setup + hash-checked fallback)**:
   - Added `plugins/antigravity-dev/guard/agy-guard.exe.sha256` matching `plugins/antigravity-dev/tools/agy-guard.exe`.
   - Updated `agyctl.py setup` to compile `guard/AgyGuard.cs` into `<data_dir>\bin\agy-guard.exe` using `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe` (`/nologo /optimize+ /target:exe`). Only if `csc.exe` is unavailable or fails, `setup` copies `tools/agy-guard.exe` after verifying its SHA-256 against `guard/agy-guard.exe.sha256` (refusing on mismatch).
   - Recorded `guard` (`method`, `source_sha256`, `installed_sha256`, `path`) in `setup-manifest.json`; updated `_guard_matches_installed`, `doctor`, `security-check`, and `uninstall`.
   - Added the guard build/fallback one-liner to `README.md` and `docs/SECURITY.md`.
   - Added 3 tests in `tests/test_agyctl_ext.py` covering real `csc.exe` build, hash-checked fallback (missing/failing `csc`), and SHA-256 mismatch refusal.
4. **R20-3 (`marketplace.json` & validator)**:
   - Removed root `repository`, `homepage`, and `license` from `.claude-plugin/marketplace.json` (kept inside `plugins[0]` and `plugin.json`).
   - Verified `claude plugin validate .` passes with 0 warnings and `claude plugin validate plugins/antigravity-dev` passes with no `bin/` warning.
5. **R20-4 (`README.md` & `CHANGELOG.md` & `tests/test_release.py`)**:
   - Updated `README.md` model ladder wording (`simple -> -low`, `normal -> -medium`, `complex` or `>= 2` failures -> higher rungs: carbon/neon, then Sonnet/Opus in the Claude and GPT pool; `-xhigh` never by default).
   - Updated `CHANGELOG.md` (0.9.0 entry) and `tests/test_release.py` (`tools/` layout, no `mock_agy.py` in plugin, `agy-guard.exe.sha256` parity, marketplace root metadata).

## Verification

- `claude plugin validate .`: **Validation passed** (0 warnings).
- `claude plugin validate plugins/antigravity-dev`: **Validation passed** (no `bin/` warning; only catalog `ICON_MISSING` notice).
- `python -B -m unittest discover -s tests -v`: **Ran 114 tests in 335.863s — OK** (SIMULATED suite + `tests/test_release.py`, plus read-only real `agy` checks in `RealAgyReadOnlyTests`).
