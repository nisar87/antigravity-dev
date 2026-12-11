# Changelog

All notable changes to `antigravity-dev` are documented in this file.

## [Unreleased]

### Changed
- **Quota-read bounded retry (`agyctl.py`)**: `fetch_usage` retries transient `agy usage --json` failures or `"unknown"` responses up to 2 times (3 attempts total; 5 s then 15 s backoff, overridable via `AGYCTL_USAGE_RETRY_DELAYS`), recording `attempts` and per-attempt `errors`. Known usage below reserve or exhausted blocks immediately with 1 attempt and no delay; all-failed reads still fail closed (`quota_unknown`, `quota-gate` exit `8`).

### Research (0.10)
- **Research closed (`D-R1`–`D-R3`)**: Graphify (`0.9.129`) rejected at Stage 1 (`D-R1`); Ponytail 10-point efficiency principles evaluated in 48 real paired runs and not integrated (`D-R2`); synthetic optimization experiments closed (`D-R3`). See [docs/research/0.10/README.md](docs/research/0.10/README.md).

## [0.9.0] - 2026-12-10 (Beta, Supervised Mode)

Initial public beta release of `antigravity-dev` for Windows 10/11.

### Highlights
- **Supervisor / Developer Split**: Claude Code acts as a read-only supervisor and auditor (planning, briefing, independent testing, verification); Google Antigravity (`agy` via `agent-delegation`) is the sole code-writing developer.
- **Process & Environment Guard (`agy-guard.exe`)**: C# Windows Job Object (`KILL_ON_JOB_CLOSE`) launcher with scrubbed environment allowlist, wall-clock timeout (`AGY_GUARD_MAX_SECONDS`, exit 124), per-workspace mutex (exit 75), and parallel semaphore (`AGY_GUARD_MAX_PARALLEL`). Compiled locally from `guard/AgyGuard.cs` during `setup` (via in-box .NET `csc.exe`), with a SHA-256 verified fallback (`guard/agy-guard.exe.sha256`).
- **Guard-Bypass Prevention (Defence in Depth)**: `setup` + `SessionStart` hook timestamp check forces `restart_claude` when setup ran in the current session regardless of Bash env; `ensure`/`preflight` check `agent-delegation` MCP server (`uv`/`uvx`/`python`) creation time scoped strictly to descendants of the current Claude Code process tree against `setup_utc` / `settings.json` mtime (`ensure` always emits `details.mcp_age_check`: `"ok"`, `"skipped"`, `"not_applicable"`, or `"stale"`, and clears `last-restart.json` when `session_start_utc` is newer than the recorded restart request); and post-dispatch `agyctl verify-run <run_id>` verifies `argv[0]` is `agy-guard.exe` or tree-kills the run, marks the iteration blocked, and exits `9`.
- **Deterministic Control CLI (`agyctl.py`)**: Python 3.12 stdlib-only controller under `plugins/antigravity-dev/tools/` for onboarding (`ensure`, `setup`, `install-deps`, `set-user-env`, `uninstall`), two-pool quota gating (`quota-gate` exit 8 with 15% reserve, `quota-record`, `usage-snapshot`), model tiering (`models --select`), loop/no-progress detection (exit 5), tamper detection, post-dispatch guard verification (`verify-run`), and capped targeted-search audit context (`audit-pack`, `graph`).
- **Hooks & Skills**: `/antigravity-dev:antigravity-dev` (explicitly invoked, in-turn `AskUserQuestion` consent flow + `resume yes` fallback, persisted pending requirements across restart, `resume` support), `/antigravity-dev:uninstall`, and `SessionStart`/`PreCompact` hooks scoped strictly to workflow projects.
- **Security & Limitations**: Supervised mode only (no filesystem isolation; `agy` runs under the same Windows user account). Opt-in `lock-config` / `unlock-config` for tamper-resistant supervisor config.
- **Documentation & Packaging**: Added `LICENSE` (MIT), `THIRD-PARTY-NOTICES.md`, `README.md`, `docs/EXAMPLE-PROMPTS.md`, `docs/TROUBLESHOOTING.md`, `docs/BENCHMARKS.md`, release validation tests, and clean `claude plugin validate` manifests (`tools/` layout, no unknown marketplace root fields, test-only `mock_agy.py` excluded from plugin).
