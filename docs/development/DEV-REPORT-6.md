# Dev Report 6 — Iteration 16 (Finalization)

Base commit: `7191003` (iteration 15).

## Summary of changes

1. **Audit log (`docs/audit-log.md`)**:
   - Created `docs/audit-log.md` and recorded verbatim the iteration 15 auditor verdict (`VERIFIED by Claude 2026-12-10: iteration 15 commit 7191003; ... 88/88 tests OK on supervisor re-run (819 s); no proj-* leftovers.`).

2. **Cleanup of obsolete temporary data**:
   - Deleted obsolete entries under `%LOCALAPPDATA%\antigravity-dev-test\`:
     - `crg-trial\` (292,148,318 bytes)
     - `clean-cfg-1\` (1,282,151 bytes)
     - `clean-data-1\` (1,273 bytes)
     - `e2e-correction-b73d280e\` (324,674 bytes)
     - `e2e-quota-ea4a36e7\` (163,161 bytes)
     - `e2e-success-7d6bdb68\` (173,932 bytes)
     - `e2e-2-3.log` (187 bytes)
     - `e2e-success.log` (93 bytes)
     - `probe\` (341 bytes, including Windows reserved device file `nul` removed via `\\?\` extended path)
   - Total freed: **294,094,130 bytes** (~280.47 MiB).
   - Left `locked-fixture`, `lock-data`, `run-6d70fd90`, `clean-settings-before-setup.json`, and `sbx-canary.txt` untouched.
   - `tests/crg_trial/` contains no `test_*.py` modules and is not collected by `unittest discover -s tests`, while remaining in the repository as the evidence harness.

3. **E2E runner (`tests/e2e/run_e2e.py` + `tests/test_e2e_runner.py`)**:
   - Added `--real-agy` (uses real `agy` via `agy-guard.exe`, pops `AGYCTL_AGY` / `AGY_GUARD_REAL_AGY` / `AGY_GUARD_TARGET_PREFIX`, lets model ladder decide).
   - Added `--clean-config` (creates an empty `CLAUDE_CONFIG_DIR` under the test root, runs `claude plugin marketplace add <repo root>`, `claude plugin marketplace add artcar12/agent-delegation-mcp`, `claude plugin install antigravity-dev@antigravity-dev`, records each rc/output, runs `claude -p` without `--plugin-dir`, and detects login prompts to print `NEEDS_LOGIN` and exit `3` without copying credentials).
   - Added `--lifecycle` (runs `agyctl uninstall`, `claude plugin update`, `uninstall`, `prune`, and `marketplace remove` after the scenario; asserts `settings.json` has no `antigravity` entries and project files remain).
   - Added scenario `correction-real` (R1 `calc.add`, R2 `calc.mul`, with `test_calc.py`).
   - Updated evidence output to `docs/evidence/<scenario>-<real|mock>-<cfg>.md` with redaction, including Claude cost/tokens, `agy` run IDs, before/after `agy usage --json` pool fractions, wall time, files changed, final tracker states, and leftover `agy-guard.exe`/`agy.exe` `tasklist` counts.
   - Added SIMULATED self-test `tests/test_e2e_runner.py` (`3` tests using `AGY_E2E_CLAUDE_BIN` and `AGY_E2E_EVIDENCE_DIR`).

4. **Token/quota review (`SKILL.md`, `references/loop.md`, `tests/test_distribution.py`)**:
   - Kept `SKILL.md` at 69 lines (`<= 80`).
   - Added/verified rules: (a) `audit-pack` + capped `graph context` and no whole-repo reads unless diff touches `>50%` of files; (b) `usage-snapshot` before/after + `outcome` every iteration; (c) routine checks via `CTL` commands, not reasoning; (d) model selection/escalation only via `models --select`; (e) reuse rule: read `docs/DECISIONS.md` and `CTL summary <dir>` first, never re-derive verified decisions.
   - Added SIMULATED tests `test_skill_token_and_quota_rules` and `test_docs_present_and_user_guide_bounded` in `tests/test_distribution.py`.

5. **Docs and requirements tracker**:
   - Created `docs/USER-GUIDE.md` (71 lines, `<= 120`).
   - Updated `README.md` Install section command order.
   - Updated `docs/INTEGRATION-TESTS-PENDING.md`: marked `IT-10` DONE by supervisor (referencing `docs/SECURITY.md`), updated quota note, and updated test root to `%USERPROFILE%\.antigravity-dev\test\`.
   - Updated `docs/REQUIREMENTS.md`: `R-47` -> `IMPLEMENTED`; `R-66` and iteration 15 `CI-*` implemented rows -> `VERIFIED by Claude 2026-12-10 (iteration 15)`; user-assisted rows left `OPEN`.

## Verification

- `python -B -m unittest discover -s tests -v`: **Ran 93 tests in 229.833s — OK**.
