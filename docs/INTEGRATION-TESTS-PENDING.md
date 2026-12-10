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
| RC-1..RC-4 | Release candidate install, P-1 detection, resume, uninstall | **DONE (real, `docs/development/audit-log.md`)**: install, `consent_update_user_env`, resume, and uninstall PASS |
| RC2 | Same-session restart check | **DONE (real, `docs/evidence/real/RC2-RESULTS.md`)**: RC2-1a same-session restart PASS |
| RC3 | Session-scoped MCP age check + guard-enforced resume | **DONE (real, `docs/development/audit-log.md`)**: same-session restart with 0 dispatches; new-session resume dispatched via `agy-guard.exe` (run `0dfd`), `verify-run` rc 0 |

## Pending (Real / User-Assisted)

| ID | Test | Pass criteria |
| --- | --- | --- |
| IT-09 | Interrupted Claude session during a real run | Close Claude mid-run; record guard behaviour; new session `summary` + `preflight` + `reap` recover |
| IT-11 | Real `agy` sign-in from scratch via `agyctl login` | New console opens `agy` sign-in; afterwards `agy models` succeeds; `ensure` returns `none` (user-assisted) |
| IT-12/13/16 | OS-clean install, bootstrap without Python, real `install-deps --yes` (Windows Sandbox) | `docs/sandbox-test/STEPS.md`: clean install, missing-Python UX, and real `winget` publisher check |
| IT-15 | Elevated `unlock-config` | UAC prompt, `icacls /reset` succeeds, `check-lock` reports unlocked |
| IT-17 | Parallel dispatch with worktrees | `AGY_GUARD_MAX_PARALLEL=2`, two worktrees, `quota-gate` before each, both audited |
| Medium project | Medium-size real project benchmark | End-to-end cost, duration, and quota consumption on a multi-module repo (`docs/BENCHMARKS.md`) |
| GitHub install | Install from the GitHub repo after push | `claude plugin marketplace add` + `claude plugin install` from the published GitHub repo |
