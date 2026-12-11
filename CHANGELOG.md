# Changelog

All notable changes to `antigravity-dev` are documented in this file.

## [0.11.0-rc1] - 2026-12-12 (Release Candidate, Supervised Mode)

Local, zero-AI, read-only engineering telemetry database and dashboard, plus execution-policy-safe installer upgrades, `uninstall --restore`, and CI verification workflow.

### Added
- **SQLite WAL Telemetry Store & Incremental Ingester (`plugins/antigravity-dev/tools/telemetry/`)**:
  - `schema.py` (v1–v6 migrations): stores `projects`, `sessions`, `tasks`, `iterations`, `phase_events`, `claude_responses` (strictly deduplicated by `requestId`), `dispatches` (guard-authoritative vs. advisory wrapper), `agy_usage` (thinking kept separate), `quota_snapshots` (account-wide), `test_runs` (nullable counts when unparsable), `test_run_parts` (per-assembly summaries), `test_failures`, `findings`, `interventions`, `evidence`, `ingest_cursors`, `ingest_errors`, and `activities`.
  - `ingest.py`: idempotent, byte-offset/mtime resumable ingestion with `test.log` deterministic parsing (`dotnet` multi-assembly, `pytest`, `unittest`) and utility-call classification (`dispatch_kind='utility'`).
  - `redact.py`: pre-persistence redaction of home directories (`<home>`), OS usernames (`<user>`), secret token patterns (`[REDACTED_SECRET]`), and SHA-256 tool command hashing.
- **Local Read-Only Dashboard Server & 12-View SPA (`agyctl dashboard`)**:
  - `server.py`: `127.0.0.1`-only `ThreadingHTTPServer` on an ephemeral port (`0`) with read-only SQLite URI (`?mode=ro`, `PRAGMA query_only = ON`), one-time 256-bit token -> `HttpOnly; SameSite=Strict` cookie exchange, `Host`/`Origin`/`Referer` validation, `GET`/`HEAD`-only enforcement (`405`), path traversal rejection, strict CSP, and idle auto-shutdown.
  - `static/`: self-contained vanilla JS + inline SVG UI (zero CDNs, `textContent`/`createElement` only, light/dark themes, responsive 390px mobile layout) covering Overview, Projects, Project detail, Live, Tokens, Models, Efficiency, Quality, Quota, Dispatches, Reports, and Ingest errors.
- **Analytics, Efficiency Intelligence & Deterministic Exports**:
  - `efficiency.py`: 9 deterministic rules (`EFF-01` through `EFF-09`) with documented thresholds and evidence route links.
  - `analytics.py` & `docs/dashboard/model-policy.json`: quality-gate-first comparisons across `model`, `language`, `category`, `project`, and `plugin_version` within size bands (`S/M/L`, `n < 3` marked `insufficient data`), full-cycle cost attribution, and suggestions-only `model-advice` (never modifies config automatically).
  - `report.py` & `export.py`: deterministic UTC period rollups (`day`, `week`, `month`, `all`) to Markdown, self-contained HTML, per-table CSVs, JSON, and hashed evidence ZIPs (`SHA256SUMS`), excluding rolling-window `replenished` deltas from consumption totals.
- **CLI Subcommands & Shortcut**: Added `agyctl telemetry ingest|report|export-evidence|where|model-advice`, `agyctl dashboard`, and consent-gated Windows Start-Menu shortcut (`Antigravity Dev Dashboard.lnk`).
- **CI Verification Harness (`tests/ci/`, `.github/workflows/rc-verification.yml`)**: 7 jobs across `[windows-2022, windows-2025]` (`privacy-scan`, `regression`, `guard`, `fresh-install`, `upgrade`, `recovery`, `dashboard`) with SHA-pinned actions and zero repository secrets.
- **Documentation & Screenshots**: Full `README.md` rewrite, updated `docs/dashboard/USER-GUIDE.md`, `tools/docs/make_screenshots.py` (synthetic demo data generator), 12 PNGs under `docs/images/`, and `tests/test_readme_docs.py`.

### Changed & Fixed
- **Execution-policy-safe install commands & `0.9.0` upgrade/rollback**: Updated `install.ps1` and docs to use process-scoped `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1` (alongside `irm ... | iex`), added `[UPGRADE]` detection preserving unrelated `settings.json`, permissions, plugins, and auth files, and verified `antigravity-dev uninstall --restore` byte-for-byte rollback.
- **Launcher self-unlink & repair fixes**: Fixed `antigravity-dev.cmd` self-unlink exit code during `uninstall --restore` and added `<data_dir>/bin/launcher.py` fallback for `antigravity-dev repair`.
- **Safe git inspection (`AUD-D5-02`)**: Anchored commit ranges hash-only with `--no-ext-diff --no-textconv`, `.git/config` safety checks, and unregistered-repo refusal.

## [0.10.0] - 2026-12-11 (Onboarding, Fail-Closed Hooks & Efficiency)

### Added
- **One-Line Installer & Launcher (`install.ps1`, `tools/launcher.py`, `tools/make_release.py`)**:
  - PowerShell 5.1-compatible installer inside `Invoke-AntigravityDevInstall` (no `exit` on `irm | iex`), test hooks stripped from release `dist/install.ps1`, 6 pinned `winget` prerequisites (including Claude Desktop `Anthropic.Claude` and Claude Code `Anthropic.ClaudeCode` with Authenticode signer verification fallback), and SHA-256 verified deterministic release archive.
  - Transactional `agyctl install`, `doctor`, `repair`, `update`, `uninstall`, `desktop-status`, `desktop-restart`, and `antigravity-dev` launcher (`cwd`, folder, GitHub URL clone, `new <name>`, `--req`, `--terminal`, experimental `--desktop-link`).
- **Authoritative Dispatch Gate Hooks (`PreToolUse`, `PostToolUse`, `SessionStart`, `PreCompact`)**:
  - `hook-pre-dispatch` (45 s internal deadline inside 90 s timeout) fails closed on missing guard, env conflicts, stale session MCP server, dangerous `.git/config`, or blocked quota.
  - `hook-post-dispatch` verifies wrapper `argv[0]` and process parent/creation time, terminates only processes proven to belong to the run, and blocks further dispatches on incident until `agyctl repair`.
- **Guard-Authoritative Completion & Project Lock**:
  - `agy-guard.exe` writes `ended_utc` atomically after the Job Object has 0 live processes and honors `AGY_GUARD_LOCK_NAMESPACE` for isolated test runs.
  - `agyctl await-run`, `agyctl lock acquire|release|status` (`supervisor.lock` with PID + creation-time ownership, exit `10` on live collision), and `agyctl where` (with plugin cache -> `plugins/data/...` resolution).
- **Supervisor Efficiency Tools**:
  - Added `preflight-all`, `wait-run`, extended `audit-pack` (diff secret/PII scan, `--tests` summary + failing names, hashed evidence bundle), `brief --task-file` / `--time-budget`, `record-dispatch`, `measure` (`tools/measure_session.py`, transcript basename default, `--show-path` redacted), and streamlined `SKILL.md` / `loop.md`.

### Changed
- **Quota-read bounded retry (`agyctl.py`)**: `fetch_usage` retries transient `agy usage --json` failures or `"unknown"` responses up to 2 times (3 attempts total; 5 s then 15 s backoff, overridable via `AGYCTL_USAGE_RETRY_DELAYS`); all-failed reads fail closed (`quota_unknown`, exit `8`).
- **Withdrew `AUD-O1-01` env precedence assumption**: Any `HKCU` / `HKLM` / process env discrepancy against `settings.json` fails closed; `install` and `repair` sync `HKCU\Environment` with journaled backups.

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
