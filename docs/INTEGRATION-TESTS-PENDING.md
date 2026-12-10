# Integration tests pending (need real agy and Gemini quota, or user assistance)

Gemini quota is now available. Every item below is REAL and has NOT been run unless marked DONE. Each uses quota; run them
one at a time, supervised, in a throwaway project under `%USERPROFILE%\.antigravity-dev\test\`.
Novice-user tests NU-1 and NU-2 (along with IT-07 and IT-14) are **PENDING LOGIN** (blocked on Claude login in a fresh `CLAUDE_CONFIG_DIR`, see `docs/evidence/real/IT-RESULTS.md`).

| ID | Test | Pass criteria |
| --- | --- | --- |
| IT-01 | Real dispatch via guard: `dispatch_agy` with `AGY_BIN=<data_dir>\bin\agy-guard.exe`, tiny task | run finishes, file written, guard state file `exited 0`, no leftover agy.exe (tasklist) |
| IT-02 | Real 429 through the guard (when exhausted) | stderr has the real text; `quota-record --from-run` stores the reset; `quota-gate` exits 8; agent-delegation ledger also notes the limit via `AGY_MCP_FATAL_PATTERNS` (next dispatch refused without force) |
| IT-03 | Real cancel of agy via guard | **DONE (real, see `docs/evidence/real/IT-RESULTS.md` and `docs/evidence/real/raw/`)**: `agyctl cancel <run_id>` -> 4 PIDs killed, `remaining_pids:[]`, no leftover agy/count.py |
| IT-04 | Real wall-clock timeout | **DONE (real, see `docs/evidence/real/IT-RESULTS.md` and `docs/evidence/real/raw/`)**: `AGY_GUARD_MAX_SECONDS=45` -> exit 124 after 45.2 s, tree terminated, 0 leftover agy/count.py |
| IT-05 | Model discovery/fallback against real ids | **DONE (real, see `docs/evidence/real/IT-RESULTS.md` and `docs/evidence/real/raw/`)**: deliberately wrong `--model` gave real "invalid model selection" text, `quota-record` returned `event: invalid_model` and `next_model` (D-2/D-4 fixed in Iteration 17) |
| IT-06 | Full real cycle in a fresh project | `/antigravity-dev:antigravity-dev` from scratch: ensure -> init -> 2 iterations -> verify; transcript saved |
| IT-07 | Defect -> correction with the real developer | **PENDING LOGIN** (NU-1/NU-2/IT-07/IT-14 blocked on Claude login in fresh config; see `docs/evidence/real/IT-RESULTS.md`): supervisor finding is fixed in the next iteration; `verify` only after Claude's own test run |
| IT-08 | Duplicate dispatch with real agy | **DONE (real, see `docs/evidence/real/IT-RESULTS.md` and `docs/evidence/real/raw/`)**: second dispatch on same or other workspace (parallel=1) exited 75 in 0.1 s without starting agy |
| IT-09 | Interrupted Claude session during a real run | close Claude mid-run; guard keeps running (agent-delegation design) or dies with its parent? Record behaviour; new session `summary` + `preflight` + `reap` recover |
| IT-10 | `agy --sandbox` evaluation | **DONE by supervisor (2026-12-10)**: see `docs/SECURITY.md` sandbox probe — blocks terminal commands (`Access is denied`) even inside workspace, while file tools still read/wrote outside workspace; not adopted |
| IT-11 | Real agy sign-in via `agyctl login` | new console opens agy sign-in; afterwards `agy models` succeeds; `ensure` returns `none` (user-assisted) |
| IT-12 | OS-clean install (Windows Sandbox) | `docs/sandbox-test/STEPS.md` (user-assisted) |
| IT-13 | Bootstrap without Python | known gap: agyctl needs Python; record what the user sees and whether a PowerShell bootstrap is needed |
| IT-14 | SessionStart hook on a real resume | **PENDING LOGIN** (NU-1/NU-2/IT-07/IT-14 blocked on Claude login in fresh config; see `docs/evidence/real/IT-RESULTS.md`): `claude --continue` inside a workflow project shows the `[antigravity-dev]` summary; nothing outside |
| IT-15 | Elevated `unlock-config` | UAC prompt, `icacls /reset` succeeds, `check-lock` reports unlocked |
| IT-16 | Real `install-deps --yes` | in the sandbox only: winget publisher check against real `winget show` output, installs succeed |
| IT-17 | Parallel dispatch with worktrees | `AGY_GUARD_MAX_PARALLEL=2`, two worktrees, quota-gate before each, both audited |
