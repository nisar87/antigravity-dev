# Developer Report 5 — Iteration 15 (Targeted-Search Default & MSIX State Dir Fix)

Date: 2026-12-10  
Base commit: `7b1fcd7`  
Scope: Adopt capped targeted search as the default `agyctl graph` backend (CRG off by default, used only when `crg_bin` is configured), multi-language changed-symbol extraction for `agyctl graph context` without `--symbol`, and AUD-15-01 fix moving default guard/agyctl state and test root out of `%LOCALAPPDATA%` MSIX virtualization to `%USERPROFILE%\.antigravity-dev\`.

## Deliverables

1. **D22 & Targeted-Search Context Layer (`docs/DECISIONS.md`, `plugins/antigravity-dev/bin/agyctl.py`)**:
   - Copied the supervisor audit verdict verbatim into `docs/DECISIONS.md` as `D22`: CRG 2.4.0 not adopted; context layer = capped targeted search (`git diff` + `git grep -w` + matched-file reads, `--max-bytes 8000`); CRG remains an optional backend, OFF by default (`crg_bin` unset).
   - Updated `_find_crg_bin` in `agyctl.py` to remove `PATH` discovery: CRG is used only when `crg_bin` is explicitly set in config.
   - Updated `_targeted_search_context` in `agyctl.py`: when invoked without `--symbol`, computes `git diff --stat` against `last_verified_commit` (if recorded in `state.json`, else `HEAD`, falling back to `HEAD~1` when working tree is clean), extracts changed top-level/declaration symbols via per-language regexes (`.py`, `.ts`/`.tsx`/`.js`/`.jsx`, `.kt`/`.kts`, `.cs`), and appends `git grep -n -w` hits for each symbol, capped to `--max-bytes`.
2. **AUD-15-01 Fix (`plugins/antigravity-dev/guard/AgyGuard.cs`, `plugins/antigravity-dev/bin/agy-guard.exe`, `plugins/antigravity-dev/bin/agyctl.py`)**:
   - Moved default `agy-guard.exe` state dir from `%LOCALAPPDATA%\agy-guard\runs` to `%USERPROFILE%\.antigravity-dev\guard-runs` (not virtualized by MSIX), while honoring `AGY_GUARD_STATE_DIR` when set.
   - Moved default `agyctl.py` `data_dir` fallback from `%LOCALAPPDATA%\antigravity-dev` to `%USERPROFILE%\.antigravity-dev`, while honoring `AGYCTL_DATA_DIR`, `--data-dir`, and `CLAUDE_PLUGIN_DATA`.
   - Rebuilt `plugins/antigravity-dev/bin/agy-guard.exe` via `plugins/antigravity-dev/guard/build.cmd`.
   - Documented that the named mutex (`Local\AgyGuard-<sha16>`) and parallel semaphore (`Local\AgyGuardParallel`) are kernel-global per Windows session and unaffected by MSIX virtualization, and added the migration note that old state under `%LOCALAPPDATA%\agy-guard` is ignored.
3. **Tests & Documentation (`tests/`, `docs/REQUIREMENTS.md`, `docs/SECURITY.md`)**:
   - `tests/helpers.py`, `tests/test_guard.py`, `tests/test_config_lock.py`, `tests/test_agyctl_ext.py`: moved default test root to `%USERPROFILE%\.antigravity-dev\test\` (keeping per-run `atexit` cleanup); added `test_default_state_dir_uses_userprofile` in `tests/test_guard.py`.
   - `tests/test_graph.py`: updated `test_absent_uses_targeted_search_even_if_crg_on_path` and added `test_context_no_symbol_multilang_dirty_and_committed` (`.py`, `.ts`, `.kt`, `.cs`) and `test_targeted_search_truncation_cap`.
   - `docs/REQUIREMENTS.md`: updated `CI-01..CI-20` to `IMPLEMENTED` (targeted-search layer with test names) or `REJECTED-WITH-EVIDENCE` (graph-specific rows pointing to `D22` and `docs/evidence/crg-trial/RESULTS.md`), none `VERIFIED`; added `R-66` for `AUD-15-01`.
   - `docs/SECURITY.md`: added the MSIX `%LOCALAPPDATA%` redirection finding (`AUD-15-01`), kernel-global mutex note, migration note, and updated test cleanup path.

## Commands & Results

| Command | Mode | Result | Notes |
| --- | --- | --- | --- |
| `cmd /c plugins\antigravity-dev\guard\build.cmd` | **REAL** | Exit 0 | Rebuilt `plugins/antigravity-dev/bin/agy-guard.exe` |
| `python -m unittest discover -s tests -p "test_graph.py" -v` | **SIMULATED** | 8/8 OK (22.063s) | Targeted-search default, multi-language symbol extraction, cap |
| `python -m unittest discover -s tests -p "test_*.py" -v` (CRG absent from `PATH`) | **SIMULATED + REAL** (86 SIMULATED, 2 REAL read-only `agy` probes) | **88/88 OK** (302.224s) | Full suite passes with CRG absent |
