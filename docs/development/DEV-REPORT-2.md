# DEV-REPORT-2 - Iteration 12 (two-pool quota gate, model ladder, usage tracking)

Date: 2026-12-10
Base commit: `2dc2125`

## Summary of changes

- **`plugins/antigravity-dev/bin/agyctl.py`**:
  - Added `agyctl usage [--json]` parsing `command.data.groups[].buckets[]` (timeout 30s, `AGYCTL_USAGE_TIMEOUT` override for tests) into pools keyed by group name with `weekly` and `5h` `remaining_fraction` and optional `reset_time`, plus model display names from group `description`. Any failure, timeout, missing bucket, or unparsable output yields `status: "unknown"`.
  - Dynamic pool resolution (`model_pool`): matches display names from `agy models` against pool model lists, falling back by prefix (`gemini-` -> Gemini pool; `claude-`/`gpt-` -> Claude and GPT pool).
  - Added `<data_dir>\config.json` and `agyctl config get|set KEY VALUE` (defaults: `reserve.<pool> = 0.15`, `ladder = [...]`, `allow_xhigh = false`).
  - Updated `quota-gate`: exits 0 only when the pool has `status == "known"`, `min(weekly, 5h) > reserve`, and no unexpired 429 block; otherwise exits 8 with `reason: quota_unknown|below_reserve|limit_hit`, `pool`, and `resume_after_utc`.
  - Added `models --select --category CAT --complexity simple|normal|complex [--failures N]` with ladder filtering (`-xhigh` gated by `allow_xhigh`; `-high` gated by `complexity == "complex"` or `failures >= 2`), learning from `model-stats.json` (>= 3 runs, 0 fails, >= 3 passes lowers base start index while preserving failure escalation), and automatic pool switching (exit 8 with earliest `resume_after_utc` if all candidates are blocked).
  - Added `usage-snapshot <dir> --iteration N --label before|after` and `outcome <dir> --iteration N --model M --category CAT --result pass|fail` recording per-pool deltas into `<data_dir>\model-stats.json` and project `HISTORY.md`.
  - Updated `quota-record` to attribute 429s to the model's pool and treat `"upgrade your subscription"` / `"overage"` stderr purely as a limit.
  - Fixed AUD-C-01: `ensure` returns `consent_add_dependency_marketplace` when `settings.json` `extraKnownMarketplaces` lacks `agent-delegation-mcp`; added `agyctl add-dependency-marketplace [--yes]` (plan-only without `--yes`, runs `claude plugin marketplace add artcar12/agent-delegation-mcp` with `--yes`, overridable via `AGYCTL_CLAUDE`).
- **`plugins/antigravity-dev/bin/mock_agy.py`**: added `usage --json` scenario support (custom fractions/resets, missing buckets, malformed output, error exit, timeout), expanded `NORMAL_MODELS` to include Gemini Carbon/Neon and Claude Sonnet/Opus models, and added per-model 429s (`model_429` / `{"quota_429": true, "model": "..."}`).
- **`plugins/antigravity-dev/skills/antigravity-dev/SKILL.md` & `references/loop.md`**: updated loop to `usage-snapshot before -> models --select -> quota-gate -> dispatch_agy -> usage-snapshot after -> outcome`, added `consent_add_dependency_marketplace` in `SKILL.md` Start, and added `check-lock` before audit.
- **`docs/SECURITY.md`**: documented that the plugin never enables paid overages or changes billing, and fixed AUD-C-02 (clarifying `lock-config` blocks write/create/re-ACL but not renaming `.claude` via parent or deleting `CLAUDE.md`, making it tamper-resistant plus detection via `check-lock` before every audit, not isolation).
- **`docs/REQUIREMENTS.md`**: added `R-51..R-62` (two-pool quota + model ladder + usage tracking + marketplace consent) and `CI-01..CI-20` (Status `OPEN`, note `iteration 13-14`).

## Test counts

| Suite | Count | Label | Result |
| --- | --- | --- | --- |
| `tests/test_agyctl_ext.py` (Simulated classes) | 30 | SIMULATED | OK (`Ran 31 tests in 107s OK` combined with 1 REAL test) |
| `tests/test_agyctl_ext.py` (`RealAgyReadOnlyTests`) | 1 | REAL (read-only `agy usage --json` + `agy models`) | OK |
| `tests/test_distribution.py` | 7 | SIMULATED (static) | OK (`Ran 7 tests in 0.12s OK`) |
| `tests/test_agyctl.py` + `test_guard.py` + `test_guard_ext.py` + `test_scenarios.py` + `test_config_lock.py` | 32 | SIMULATED | 30 OK, 1 pre-existing failure (`test_interrupted_crash_and_guard_kill` sees the host `agy.exe --dangerously-skip-permissions` process in `preflight`), 1 pre-existing error (`test_config_lock` on already-locked `%LOCALAPPDATA%\antigravity-dev-test\locked-fixture`) |
| **Total `unittest discover -s tests`** | **70** (69 SIMULATED, 1 REAL) | | **68 OK, 1 fail, 1 error** (both pre-existing environment conditions) |

## Commands run and results

| Command | Result |
| --- | --- |
| `git status; python -m unittest discover -s tests` (baseline) | Clean tree; 62 tests ran, 1 fail (`test_interrupted_crash_and_guard_kill` host `agy.exe` in `preflight`), 1 error (`test_config_lock` pre-locked fixture) |
| `agy usage --json` (read-only) | Exit 0; returned `Gemini Models` and `Claude and GPT models` groups with `weekly` and `5h` buckets |
| `agy models` (read-only) | Exit 0; returned 20 model IDs + display names |
| `python -m unittest discover -s tests -p "test_agyctl_ext.py" -v` | Exit 0; `Ran 31 tests` OK (30 SIMULATED + 1 REAL) |
| `python -m unittest discover -s tests -p "test_distribution.py" -v` | Exit 0; `Ran 7 tests` OK |
| `python -m unittest discover -s tests` (after final edit) | `Ran 70 tests in 198.6s`; 68 OK, 1 fail (`test_interrupted_crash_and_guard_kill` host `agy.exe`), 1 error (`test_config_lock` pre-locked fixture) |

## Commits

- `2dc2125` (base HEAD)
- `Iteration 12: two-pool quota gate, model ladder, usage tracking` (this commit)

## Open issues

- `test_config_lock` requires an unlocked/clean `%LOCALAPPDATA%\antigravity-dev-test\locked-fixture` (needs elevated `icacls /reset` cleanup per `docs/SECURITY.md`).
- `test_scenarios.SimulatedScenarioTests.test_interrupted_crash_and_guard_kill` fails when executed from inside a live `agy.exe --dangerously-skip-permissions` session because `agyctl preflight` detects the host `agy.exe` process.
- `CI-01..CI-20` (code intelligence) remain `OPEN` for iterations 13-14.
