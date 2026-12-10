# DEV-REPORT-3 - Iteration 13 (audit fixes, structured agy results, pipe lint, compaction capsule)

Date: 2026-12-10
Base commit: `cc8f01f`

## Summary of changes

- **Audit fixes**:
  - **AUD-12-01 (`plugins/antigravity-dev/bin/agyctl.py`, `tests/test_scenarios.py`, `tests/test_agyctl_ext.py`)**: `list_processes()` now supports `AGYCTL_PROCS_JSON` (path to JSON file or inline JSON) for deterministic `preflight`/`procs` testing; `test_hang_cancel_kills_tree` and `test_interrupted_crash_and_guard_kill` pass `AGYCTL_PROCS_JSON` so the suite passes inside or outside a live `agy.exe` run.
  - **AUD-12-02 (`plugins/antigravity-dev/bin/agyctl.py`, `tests/test_config_lock.py`)**: replaced `Get-Acl` in `sddl()` with `[System.IO.Directory]::GetAccessControl(...).GetSecurityDescriptorSddlForm(...)` so ACL inspection succeeds under `pwsh` sessions where `Microsoft.PowerShell.Security` autoload fails; `test_config_lock` handles an already-locked `locked-fixture` idempotently without writing into `docs/evidence/lock-probe-latest.json`.
  - **AUD-12-03 (`tests/helpers.py`, `tests/test_config_lock.py`)**: per-run temp root (`RUN_ROOT`) under `%LOCALAPPDATA%\antigravity-dev-test\`, Windows read-only `.git` file handling in `rmtree()`, and `atexit` cleanup; deleted 380 leftover `proj-*` directories.
- **Structured agy results & token tracking**:
  - **`plugins/antigravity-dev/guard/AgyGuard.cs` & `plugins/antigravity-dev/bin/agy-guard.exe`**: added `AGY_GUARD_FORCE_JSON=1` to append `--output-format json` to `--print` runs unless `--output-format` is already present; rebuilt with `build.cmd`.
  - **`plugins/antigravity-dev/bin/agyctl.py`**: added `AGY_GUARD_FORCE_JSON=1` to `MANAGED_ENV_KEYS`/`STATIC_ENV` (`setup`); added `agyctl run-result --from-run RUN_ID` parsing `status`, `response`, `denied_actions`, `usage` tokens, and `duration_seconds`, recording tokens per iteration into `state.json` and `model-stats.json`. Extended `outcome` (`--result quota|needs_permission` and optional token flags); exit 3 with `AGY_ERROR` containing `RESOURCE_EXHAUSTED`/`429` yields `quota`, non-empty `denied_actions` yields `needs_permission`, and neither counts against model learning.
  - **`plugins/antigravity-dev/bin/mock_agy.py`**: emits the matching JSON shape when `--output-format json` is passed.
- **Masked-failure lint (`plugins/antigravity-dev/bin/agyctl.py`)**:
  - `agyctl test` refuses (exit 9, with `fix` text) commands piping into `tail`, `head`, `grep`, `findstr`, or `Select-Object`, or ending with `|| true` / `; exit 0`, unless `--allow-pipe` is passed.
- **Compaction capsule (`plugins/antigravity-dev/hooks/hooks.json`, `plugins/antigravity-dev/bin/agyctl.py`)**:
  - Added `PreCompact` hook and `SessionStart` `compact` matcher running `agyctl hook-pre-compact`. Inside a workflow project, prints a `<= 20`-line capsule (iteration, phase, last verified commit, quota blocks, open findings, unverified tracker rows, next action); silent outside; exits 0 on any error.
- **Docs & evidence**:
  - **`docs/evidence/agy-json-probe.json`**: saved raw JSON from one REAL `agy-guard.exe` `--print` probe (`agy 1.5.27`, `gemini-4-hydrogen-low`), verified secret-free.
  - **`docs/DECISIONS.md`**: added D18-D20 crediting MIT sources (`vibecode`, `claude-orchestrator`, `pragmatic-orchestration`).
  - **`docs/SECURITY.md`**: added the supervisor's `agy --sandbox` probe result verbatim.
  - **`docs/REQUIREMENTS.md`**: updated `R-56` and added `R-63..R-65`.

## Test counts

| Suite | Count | Label | Result |
| --- | --- | --- | --- |
| `tests/test_agyctl.py` | 5 | SIMULATED | OK |
| `tests/test_agyctl_ext.py` (Simulated classes) | 34 | SIMULATED | OK |
| `tests/test_agyctl_ext.py` (`RealAgyReadOnlyTests`) | 2 | REAL (`agy usage --json` + `agy models`; `run-result` on `docs/evidence/agy-json-probe.json`) | OK |
| `tests/test_config_lock.py` | 4 | SIMULATED (real NTFS ACLs on `locked-fixture`) | OK |
| `tests/test_distribution.py` | 7 | SIMULATED (static) | OK |
| `tests/test_guard.py` | 9 | SIMULATED | OK |
| `tests/test_guard_ext.py` | 7 | SIMULATED | OK |
| `tests/test_scenarios.py` | 11 | SIMULATED | OK |
| **Total `unittest discover -s tests`** | **79** (77 SIMULATED, 2 REAL) | | **79 OK (0 failures, 0 errors)** |

## Commands run and results

| Command | Result |
| --- | --- |
| `cmd /c plugins\antigravity-dev\guard\build.cmd` | Exit 0; rebuilt `plugins\antigravity-dev\bin\agy-guard.exe` |
| `agy --version` | Exit 0; `1.5.27` |
| `AGY_GUARD_FORCE_JSON=1 AGY_GUARD_MAX_SECONDS=180 agy-guard.exe --print "Reply with the word OK only." --model gemini-4-hydrogen-low --dangerously-skip-permissions --disable-slash-commands` | Exit 0; saved JSON to `docs/evidence/agy-json-probe.json` (`status: "SUCCESS"`, `total_tokens: 9925`, `duration_seconds: 2.4731981`) |
| `python -m unittest discover -s tests -v` | Exit 0; `Ran 79 tests in 233.978s` — `OK` (77 SIMULATED, 2 REAL) |

## Commits

- `cc8f01f` (base HEAD)
- `Iteration 13: test isolation fixes, structured agy results, pipe lint, compaction capsule` (this commit)

## Open issues

- `CI-01..CI-20` (code intelligence) remain `OPEN` for upcoming iterations.
