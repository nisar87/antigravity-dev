# Integration tests pending (need real agy and Gemini quota, or user assistance)

Gemini quota is now available. Every item below is REAL and has NOT been run unless marked DONE. Each uses quota; run them
one at a time, supervised, in a throwaway project under `%USERPROFILE%\.antigravity-dev\test\`.

| ID | Test | Pass criteria |
| --- | --- | --- |
| IT-01 | Real dispatch via guard: `dispatch_agy` with `AGY_BIN=<data_dir>\bin\agy-guard.exe`, tiny task | run finishes, file written, guard state file `exited 0`, no leftover agy.exe (tasklist) |
| IT-02 | Real 429 through the guard (when exhausted) | stderr has the real text; `quota-record --from-run` stores the reset; `quota-gate` exits 8; agent-delegation ledger also notes the limit via `AGY_MCP_FATAL_PATTERNS` (next dispatch refused without force) |
| IT-03 | Real cancel of agy via guard | `agyctl cancel <run_id>` -> agy.exe and its children gone (tasklist), guard exit, record reconciled |
| IT-04 | Real wall-clock timeout | `AGY_GUARD_MAX_SECONDS=60` on a long task -> exit 124, tree gone |
| IT-05 | Model discovery/fallback against real ids | `models --tier simple/complex` picks existing ids; a deliberately wrong `--model` gives the real "invalid model selection" text and `quota-record` returns a valid `next_model` |
| IT-06 | Full real cycle in a fresh project | `/antigravity-dev:antigravity-dev` from scratch: ensure -> init -> 2 iterations -> verify; transcript saved |
| IT-07 | Defect -> correction with the real developer | supervisor finding is fixed in the next iteration; `verify` only after Claude's own test run |
| IT-08 | Duplicate dispatch with real agy | second dispatch on the same project refused (guard 75 / agent-delegation refusal) |
| IT-09 | Interrupted Claude session during a real run | close Claude mid-run; guard keeps running (agent-delegation design) or dies with its parent? Record behaviour; new session `summary` + `preflight` + `reap` recover |
| IT-10 | `agy --sandbox` evaluation | **DONE by supervisor (2026-12-10)**: see `docs/SECURITY.md` sandbox probe — blocks terminal commands (`Access is denied`) even inside workspace, while file tools still read/wrote outside workspace; not adopted |
| IT-11 | Real agy sign-in via `agyctl login` | new console opens agy sign-in; afterwards `agy models` succeeds; `ensure` returns `none` (user-assisted) |
| IT-12 | OS-clean install (Windows Sandbox) | `docs/sandbox-test/STEPS.md` (user-assisted) |
| IT-13 | Bootstrap without Python | known gap: agyctl needs Python; record what the user sees and whether a PowerShell bootstrap is needed |
| IT-14 | SessionStart hook on a real resume | `claude --continue` inside a workflow project shows the `[antigravity-dev]` summary; nothing outside |
| IT-15 | Elevated `unlock-config` | UAC prompt, `icacls /reset` succeeds, `check-lock` reports unlocked |
| IT-16 | Real `install-deps --yes` | in the sandbox only: winget publisher check against real `winget show` output, installs succeed |
| IT-17 | Parallel dispatch with worktrees | `AGY_GUARD_MAX_PARALLEL=2`, two worktrees, quota-gate before each, both audited |
