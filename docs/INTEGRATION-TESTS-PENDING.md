# Integration Tests Status (Real `agy` & Sandbox)

Real integration tests are run one at a time, supervised, in a throwaway project under `%USERPROFILE%\.antigravity-dev\test\`.
Note: when measuring `claude -p --continue`, `stream-json` `total_cost_usd` is cumulative for the resumed conversation, so take the delta (`docs/evidence/real/NU-RESULTS.md`).

## Completed (DONE — Real)

| ID | Test | Evidence |
| --- | --- | --- |
| NU-1 (install) | Clean-config 3-command install + `agent-delegation` auto-dependency | **DONE (real, `docs/evidence/real/NU-RESULTS.md`)**: rc 0, both plugins enabled |
| NU-2 | Normal Claude session in plain non-workflow directory | **DONE (real, `docs/evidence/real/NU-RESULTS.md`)**: hook silent, 0 dispatches (`$0.004`) |
| LC | Lifecycle uninstall + `prune -y` + marketplace removal | **DONE (real, `docs/evidence/real/NU-RESULTS.md`)**: clean removal (`P-5` fixed in Iteration 18) |
| IT-03 | Real cancel of `agy` via guard | **DONE (real, `docs/evidence/real/IT-RESULTS.md`)**: `agyctl cancel <run_id>` -> 4 PIDs killed, 0 leftovers |
| IT-04 | Real wall-clock timeout | **DONE (real, `docs/evidence/real/IT-RESULTS.md`)**: `AGY_GUARD_MAX_SECONDS=45` -> exit 124 after 45.2 s, tree killed |
| IT-05 | Model discovery/fallback against real IDs | **DONE (real, `docs/evidence/real/IT-RESULTS.md`)**: wrong `--model` -> `invalid_model` + `next_model` (`D-2`/`D-4` fixed in Iteration 17) |
| IT-07 | Defect -> correction with real developer | **DONE (real, `docs/evidence/real/NU-RESULTS.md`)**: seeded defect detected by supervisor, reopened R2/R3, fixed by `agy`, re-verified |
| IT-08 | Duplicate dispatch with real `agy` | **DONE (real, `docs/evidence/real/IT-RESULTS.md`)**: second dispatch exited 75 in 0.1 s without starting `agy` |
| IT-10 | `agy --sandbox` evaluation | **DONE by supervisor (2026-12-10, `docs/SECURITY.md`)**: blocks terminal commands while file tools still read/wrote outside workspace; not adopted |
| IT-14 | SessionStart hook on a real resume | **DONE (real, `docs/evidence/real/NU-RESULTS.md`)**: `[antigravity-dev]` summary in workflow project; silent in plain dir |

## Pending (Real / User-Assisted)

| ID | Test | Pass criteria |
| --- | --- | --- |
| P-1 / P-2 re-test | Real re-test of Iteration 18 onboarding/restart fixes | `R-09` re-verified: `HKCU\Environment` override consent (`set-user-env`) + persisted requirements + `/antigravity-dev:antigravity-dev resume` after restart |
| IT-02 | Real 429 through the guard (when quota exhausted) | stderr parsed by `quota-record --from-run`, `quota-gate` exits 8 until `reset_utc` |
| IT-09 | Interrupted Claude session during a real run | Close Claude mid-run; record guard behaviour; new session `summary` + `preflight` + `reap` recover |
| IT-11 | Real `agy` sign-in from scratch via `agyctl login` | New console opens `agy` sign-in; afterwards `agy models` succeeds; `ensure` returns `none` (user-assisted) |
| IT-12 | OS-clean install (Windows Sandbox) | `docs/sandbox-test/STEPS.md` (user-assisted) |
| IT-13 | Bootstrap without Python (Windows Sandbox) | Record what the user sees when Python is missing and whether a PowerShell bootstrap is needed |
| IT-15 | Elevated `unlock-config` | UAC prompt, `icacls /reset` succeeds, `check-lock` reports unlocked |
| IT-16 | Real `install-deps --yes` (Windows Sandbox) | Winget publisher check against real `winget show` output, installs succeed |
| IT-17 | Parallel dispatch with worktrees | `AGY_GUARD_MAX_PARALLEL=2`, two worktrees, `quota-gate` before each, both audited |
| Medium project | Medium-size real project benchmark | End-to-end cost, duration, and quota consumption on a multi-module repo (`docs/BENCHMARKS.md`) |
