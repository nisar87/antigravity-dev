# antigravity-dev

**Status:** `v0.11.0-rc1 (beta - supervised mode, not isolated)` · Windows 10 / 11 x64

`antigravity-dev` is a supervised plugin for **Claude Code** and **Claude Desktop** where **Claude** acts as a read-only supervisor/auditor (planning, briefing, independent diff review, independent test runs, verification) and **Google Antigravity** (`agy` CLI via `agent-delegation`) is the sole developer. Built for **Claude Pro + Google AI Pro** users who want quota-capped, tamper-checked delegation with deterministic local telemetry and zero paid overages.

## What It Does for You

- **Splits planning from coding:** Claude writes the plan, reviews every file change, and runs tests independently, while Antigravity implements the edits.
- **Stops runaway background tasks:** Each coding run has a time limit and cleans up all child processes when it finishes or is stopped.
- **Prevents surprise quota lockouts:** Checks your remaining Antigravity quota before every coding run and pauses automatically when limits are low.
- **Tracks quota accurately:** Sums per-run usage separately from quota replenishments and shows account-wide totals with a clear caveat that other usage may be included.
- **Separates verified tests from intermediate checks:** Highlights the final verified test result and keeps earlier intermediate or developer-reported runs clearly labelled apart.
- **Catches unfinished or broken work early:** Verifies file changes and test results after each iteration instead of trusting a tool's self-report.
- **Gives you a private local dashboard:** Shows token usage, quota changes, test results, and exportable reports in your browser without using extra AI credits.
- **Installs and removes cleanly:** Checks prerequisites with your consent and lets you roll back settings anytime.

## Get Started

1. **Install on Windows:** Run the installer in PowerShell (it checks prerequisites and asks before changing settings):
   ```powershell
   irm https://github.com/nisar87/antigravity-dev/releases/latest/download/install.ps1 | iex
   ```
2. **Start a supervised task:** Run `antigravity-dev` inside a project folder (or open the **Antigravity Dev** Start-Menu shortcut) and describe what you want built or fixed.
3. **Review progress locally:** Run `antigravity-dev dashboard` (or click **Antigravity Dev Dashboard**) to inspect test results, quota usage, and reports.

---

*Detailed architecture, command reference, security model, and limitations follow below.*

## What Problems It Solves

- **Orphan trees & hung runs:** `agent-delegation` cancel does not reliably kill Windows child trees; `agy-guard.exe` wraps every `agy` dispatch in a Windows Job Object (`KILL_ON_JOB_CLOSE`), wall-clock timeout (`AGY_GUARD_MAX_SECONDS`, default `3900` s), and workspace mutex.
- **Wrapper premature completion:** `agent-delegation` can mark a run `finished` while `agy` is still working; `agyctl wait-run` and the dashboard treat `agy-guard.exe` (`ended_utc`, `exit_code`) as authoritative and flag wrapper disagreements.
- **Silent guard bypass:** `HKCU\Environment` drift or stale MCP server processes can invoke raw `agy.exe`; fail-closed `PreToolUse` / `PostToolUse` hooks, `repair`, and `verify-run` block unguarded dispatches.
- **Quota surprises & loops:** `quota-gate` enforces a 15% reserve (`0.15`), stops on `quota_unknown` (exit `8`), honors 429 `reset_utc` without `force=True`, requires observed evidence in `verify`, and stops on 3rd finding reopen or zero progress (exit `5`).
- **Supervisor token overhead:** Deterministic `0.10` tools (`preflight-all`, `wait-run`, `audit-pack`, `brief`, `record-dispatch`) replace multi-call reasoning/polling loops, while `0.11` telemetry uses zero AI tokens.

## How It Works

```mermaid
flowchart LR
    U["User (Claude Desktop / CLI)"] -->|"/antigravity-dev:antigravity-dev"| S["Claude Supervisor + Skill"]
    S -->|"preflight-all + quota-gate + brief"| PRE["PreToolUse Hook (hook-pre-dispatch)"]
    PRE -->|"45s deadline, guard/env/quota OK"| MCP["agent-delegation dispatch_agy"]
    PRE -->|"Check fails -> exit 2"| DENY["Dispatch Denied"]
    MCP -->|"AGY_BIN"| G["agy-guard.exe (Job Object + Mutex + Scrubbed Env)"]
    G --> AGY["agy CLI (Developer)"]
    AGY -->|"Exits"| POST["PostToolUse Hook (hook-post-dispatch)"]
    POST -->|"wait-run + audit-pack --tests + verify"| TEL["agyctl telemetry ingest -> telemetry.db"]
    TEL -->|"Read-only localhost UI (0 AI tokens)"| DASH["agyctl dashboard"]
```

## Features (`0.10` and `0.11`)

- **`0.10` Onboarding, Hooks & Efficiency:** One-command Windows installer (`install.ps1`) with pinned `winget` prerequisites and SHA-256 release verification; automatic in-place `0.9.0` upgrade preserving unrelated `settings.json`, permissions, plugins, and auth; consolidated consent + guided Desktop restart; fail-closed `PreToolUse` / `PostToolUse` dispatch hooks + `SessionStart` / `PreCompact` capsules; `doctor` / `repair` / `update` / `uninstall --restore` byte-for-byte rollback; `antigravity-dev` launcher + Start-Menu shortcut; per-project `supervisor.lock` (exit `10`); and supervisor efficiency commands (`preflight-all`, `wait-run`, `audit-pack`, `brief`, `record-dispatch`, `measure`, `where`).
- **`0.11` Telemetry, Analytics & Dashboard:** Local read-only SQLite WAL database (`telemetry.db`) with incremental idempotent ingest (`requestId` deduplication), `<home>`/`<user>`/secret redaction, and 6 provenance labels (`measured`, `reported`, `imported`, `declared`, `estimated`, `unavailable`); 12-view SPA (`agyctl dashboard`, light/dark/mobile); 9 deterministic efficiency rules (`EFF-01`..`EFF-09`); quality-gate-first model comparisons (`S/M/L`, `n < 3` = `insufficient data`) and suggestions-only `model-advice`; deterministic MD/HTML/CSV/JSON reports and hashed evidence ZIPs (`SHA256SUMS`); zero AI tokens and idle auto-shutdown.

## Requirements, Install, Upgrade, Rollback & Uninstall

**Requirements:** Windows 10/11 x64, Python 3.12+ on `PATH` (Store stub rejected), Claude Desktop/Code (signed in), `agy` CLI (Google AI Pro), `git`, and `uv` (missing tools installed via `winget` on consent).

**One-line install (Windows PowerShell):**
```powershell
irm https://github.com/nisar87/antigravity-dev/releases/latest/download/install.ps1 | iex
```
**Local downloaded installer (default-policy-safe — Windows `Restricted` policy blocks direct script invocation):**
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```
**Manual plugin CLI install (when prerequisites are already installed):**
```powershell
claude plugin marketplace add nisar87/antigravity-dev
claude plugin marketplace add artcar12/agent-delegation-mcp
claude plugin install antigravity-dev@antigravity-dev
```
`artcar12/agent-delegation-mcp` is required because Claude Code does not auto-add cross-marketplace dependency marketplaces.
- **Upgrade (incl. `0.9.0` -> `0.10+`/`0.11`):** Re-run `install.ps1` (shows `[UPGRADE]` summary, preserves unrelated settings/permissions/plugins/auth, syncs `HKCU`) or run `antigravity-dev update`.
- **Rollback:** Run `antigravity-dev uninstall --restore` to restore `settings.json` byte-for-byte, `HKCU` journal backups, `agy-guard.exe`, and reinstall the prior plugin version if its cache was removed.
- **Full uninstall:** Run `/antigravity-dev:uninstall` (or `antigravity-dev uninstall`), then `claude plugin uninstall antigravity-dev@antigravity-dev`, `claude plugin prune -y`, and optionally remove both marketplaces. Run `agyctl unlock-config <project>` first if `lock-config` was enabled; `.agent-runs\antigravity-dev\` is left for you to delete.

## First Run & Daily Workflow

Launch from a terminal or the **Antigravity Dev** Start-Menu shortcut:
```powershell
antigravity-dev                          # current folder (auto-detects REQUIREMENTS.md / docs/requirements*.md)
antigravity-dev "C:\path\to\project"     # explicit folder
antigravity-dev https://github.com/owner/repo
antigravity-dev new my-app --req "Build a CLI calculator"
antigravity-dev --terminal               # run Claude Code CLI with isolated session settings
antigravity-dev --desktop-link           # experimental: claude://code/new link + clipboard fallback
```
Or inside Claude Desktop / Code: `/antigravity-dev:antigravity-dev ["project path"] <requirements | resume>` (wrap paths with spaces in double quotes, e.g. `"C:\Users\First Last\my project"`, or pass `.`; the short form `/antigravity-dev` does not resolve).
1. **`agyctl ensure`** asks once via `AskUserQuestion` for missing tools, `setup` (6 managed `settings.json` keys), `set-user-env`, or `agy` `login`.
2. **One restart** if `setup` wrote `settings.json` (requirements/budget saved via `pending-req`): restart Claude and run `/antigravity-dev:antigravity-dev resume` (or `resume yes` if you answered outside the skill turn).
3. **Daily loop:** `lock acquire` + `security-check` -> per iteration: `state` -> `models --select` -> `preflight-all` -> `usage-snapshot` -> `brief` -> `dispatch_agy` (explicit `model`, never `force=True`) + `record-dispatch` -> `wait-run` (background) -> `usage-snapshot` + `quota-record` + `reap` -> `check-lock` + `audit-pack --tests` + `graph context` -> supervisor reads diffs/tests -> `verify` / `finding` / `progress` / `outcome` / `log`.

## Token Accounting, 0.9.0 Baseline & 0.10 Mechanisms

- **Accounting rule:** `total_tokens = input_tokens + output_tokens`; `thinking_tokens` are kept separate (part of Claude output, never added onto `output_tokens` or `total_tokens`). Both `agyctl measure` and `telemetry ingest` deduplicate Claude JSONL responses strictly by `requestId`.
- **Measured `0.9.0` baseline** (VoxStride Full Control task, measured from the Claude transcript, deduplicated by `requestId`): **79 API responses**, **36,626 output tokens** (incl. **6,679 thinking**), **7,934,329 cache-read tokens**, **120,001 cache-write tokens**, and **119 tool calls**.

| `0.10` Mechanism | What It Replaces |
| --- | --- |
| `agyctl preflight-all` | Replaces 6-7 separate pre-dispatch calls (`lock`, `security-check`, `preflight`, `check-lock`, `quota-gate`, `git` checks) with one compact check. |
| `agyctl wait-run` | Replaces repeated `check_run` / sleep polling turns with one background guard-handle waiter + usage/git summary. |
| Extended `agyctl audit-pack` | Combines diff secret/PII scan, protected-file check, `--tests` summary/failures, guard status, and hashed evidence ZIP into one <=30-line output. |
| `agyctl brief` & `record-dispatch` | Generates incremental briefs on disk (`--task-file`, `--time-budget`) and logs dispatch metadata deterministically. |
| Streamlined `SKILL.md` / `loop.md` | Moves edge-case docs to on-demand references; keeps `summary` <60 lines and `graph context` <=8,000 bytes. |

**Measured 0.10/0.11 result: pending - an identical A/B run on the same task and base commit will be reported here; no estimate is given.**
- **Measure your own sessions:** `python <plugin-dir>\tools\agyctl.py measure path\to\session.jsonl [--first N] [--since ISO] [--until ISO] [--show-path] [--json]` (prints transcript basename by default; `--show-path` redacts `<home>`).
- **Zero AI tokens in dashboard & telemetry:** All `telemetry` and `dashboard` code is deterministic local Python (`stdlib` only) with zero LLM or external network calls — verified by non-loopback socket-blocking tests in `tests/test_dashboard_server.py`, `tests/test_telemetry.py`, `tests/ci/job_dashboard.py`, and `test_python_is_stdlib_only`.

## Telemetry Dashboard (`v0.11`)

Open via `antigravity-dev dashboard`, `python <plugin-dir>\tools\agyctl.py dashboard [--port 0] [--idle-timeout 1200] [--no-browser]`, or the consent-gated Start-Menu shortcut (**Antigravity Dev Dashboard**). All screenshots below were generated by `tools/docs/make_screenshots.py` on **synthetic demo data only** (`demo-shop`, `demo-api`, `demo-cli`):

![Overview Light](docs/images/overview-light.png)

*Overview (light theme): project summary, Claude vs. agy KPIs, separate output/cache-read charts, and account-wide quota (Demo data).*

![Overview Dark](docs/images/overview-dark.png)

*Overview (dark theme): WCAG AA dark palette with Okabe-Ito colour-blind-safe SVG charts (Demo data).*

![Overview Mobile](docs/images/overview-mobile.png)

*Overview (mobile 390x844): responsive single-column layout for narrow viewports (Demo data).*

![Projects](docs/images/projects.png)

*Projects (`#projects`): disambiguated project inventory linking to `#project/<id>` timelines, sessions, tests, and findings (Demo data).*

![Live](docs/images/live.png)

*Live (`#live`): active guarded dispatches, blocked pools, open findings/interventions, ingest errors, and flagged runs (Demo data).*

![Dispatches](docs/images/dispatches.png)

*Dispatches (`#dispatches`): sortable/filterable ledger where `agy-guard.exe` wins over wrapper records and utility calls filter cleanly (Demo data).*

![Tokens](docs/images/tokens.png)

*Tokens (`#tokens`): deduplicated Claude vs. reported agy tokens grouped by project, model, iteration, or phase with thinking separate (Demo data).*

![Quota](docs/images/quota.png)

*Quota (`#quota`): account-wide Gemini & Claude/GPT pool gauges, staleness badge, reset times, canonical consumption (`sum of max(0, before - after)` with separate `replenished` and `net change` plus `may include other usage` caveat), history chart, and Refresh Quota (Demo data).*

![Models](docs/images/models.png)

*Models (`#models`): quality-gate-first matrix across size bands (`n < 3` = `insufficient data`), full-cycle cost, and suggestions-only advice (Demo data).*

![Efficiency](docs/images/efficiency.png)

*Efficiency (`#efficiency`): deterministic `EFF-01`..`EFF-09` rule findings with observed values, thresholds, and evidence route links (Demo data).*

![Quality](docs/images/quality.png)

*Quality (`#quality`): `final_verified` test results shown prominently vs. `supervisor_intermediate` and `developer_reported` runs labelled separately (or `No final verified test result recorded` when absent), expandable assembly parts, classified failures, findings, corrections, and verifications (Demo data).*

![Reports](docs/images/reports.png)

*Reports (`#reports`): UTC period rollups with MD/HTML/CSV/JSON/ZIP (`SHA256SUMS`) downloads, `final_verified` vs. intermediate/developer test sections, and canonical quota consumption (`replenished` separate, `net change` labelled, `replenished_during_dispatch` flagged as 0 consumption) (Demo data).*

## Full Command Reference

**`antigravity-dev` Launcher (`tools/launcher.py`):** Target forms: `antigravity-dev` (cwd), `antigravity-dev <folder>`, `antigravity-dev <github-url>`, `antigravity-dev new <name>`; management passthroughs: `antigravity-dev doctor`, `antigravity-dev repair`, `antigravity-dev update`, `antigravity-dev uninstall` (`--restore`), `antigravity-dev dashboard`, `antigravity-dev where`; options: `--req`, `--terminal`, `--desktop-link`, `--data-dir`, `--projects-dir`, `--yes`, `--dry-run`.

**`agyctl.py` Subcommands (`python -B <plugin-dir>\tools\agyctl.py <cmd> [--data-dir <dir>] [--settings <path>]`):**
- **Setup & lifecycle:** `agyctl ensure` (`--no-setup`), `agyctl doctor` (`--fast`, `--json`), `agyctl install` (`--yes-consented`, `--dry-run`, `--upgrade`, `--tag`, `--marketplace-source`, `--plugin-root`, `--launcher-source`, `--launcher-target`, `--dashboard-shortcut`, `--json`), `agyctl repair` (`--dry-run`, `--yes`, `--dashboard-shortcut`, `--json`), `agyctl update` (`--dry-run`, `--yes`, `--json`), `agyctl uninstall` (`--dry-run`, `--restore`, `--project-dir`), `agyctl install-deps` (`--yes`, `--only`), `agyctl setup` (`--dry-run`), `agyctl set-user-env` (`--yes`), `agyctl add-dependency-marketplace` (`--yes`), `agyctl login` (`--dry-run`), `agyctl desktop-status` (`--json`), `agyctl desktop-restart` (`--json`), `agyctl paths`, `agyctl where` (`--json`), `agyctl config` (`get`/`set`).
- **Pre-dispatch & guard control:** `agyctl lock` (`acquire`/`release`/`status`, `--other`, `--i-understand`), `agyctl preflight` (`--project-dir`), `agyctl preflight-all` (`--project`, `--model`), `agyctl procs`, `agyctl await-run` (`--run-id`, `--guard-pid`, `--max-wait`, `--poll-interval`, `--project-dir`), `agyctl wait-run` (`--run-id`, `--max-wait`, `--poll-interval`, `--project-dir`, `--since-head`), `agyctl status`, `agyctl cancel` (`--all-plugin-runs`), `agyctl verify-run` (`--project-dir`), `agyctl reap`, `agyctl pending-req` (`--requirements`, `--budget`, `--clear`).
- **State, briefs, audit & tests:** `agyctl detect`, `agyctl init-project`, `agyctl state` (`--budget`, `--iteration`, `--status`, `--stop-reason`, `--req`, `--text`, `--req-status`, `--last-run`, `--full`), `agyctl brief` (`--iteration`, `--project`, `--req`, `--extra`, `--task-file`, `--time-budget`, `--set-iteration`), `agyctl record-dispatch` (`--model`, `--reason`, `--project`, `--iteration`, `--run-id`, `--risk`, `--paths`, `--head`), `agyctl audit-pack` (`--since`, `--tests`, `--test-timeout`, `--allow-pipe`, `--iteration`), `agyctl test` (`--timeout`, `--cmd`, `--allow-pipe`), `agyctl finding` (`--id`, `--req`, `--text`, `--close`, `--reopen`), `agyctl progress`, `agyctl verify` (`--req`, `--evidence`), `agyctl log` (`--kind`, `--text`), `agyctl summary`, `agyctl graph` (`status`/`refresh`/`context`, `--symbol`, `--max-bytes`), `agyctl run-result` (`--from-run`), `agyctl outcome` (`--iteration`, `--model`, `--category`, `--result`, token flags).
- **Quota, models & security:** `agyctl usage` (`--json`), `agyctl usage-snapshot` (`--iteration`, `--label`), `agyctl quota-gate` (`--model`, `--pool`), `agyctl quota-record` (`--from-run` | `--stderr-file`, `--model`, `--tier`), `agyctl models` (`--pick`, `--tier`, `--allow-xhigh`, `--select`, `--category`, `--complexity`, `--failures`), `agyctl security-check` (`--lock`), `agyctl lock-config` (`--dry-run`), `agyctl check-lock` (`--probe`), `agyctl unlock-config` (`--dry-run`).
- **Hooks, measure, telemetry & dashboard:** `agyctl hook-session-start`, `agyctl hook-pre-compact`, `agyctl hook-pre-dispatch`, `agyctl hook-post-dispatch`, `agyctl measure` (`--first`, `--since`, `--until`, `--show-path`, `--json`), `agyctl telemetry ingest` (`--db`, `--json`, source overrides), `agyctl telemetry report` (`--period`, `--format`, `--out`, `--now`, `--project`, `--db`, `--json`), `agyctl telemetry export-evidence` (`--project`, `--out`, `--period`, `--evidence-dir`, `--db`, `--json`), `agyctl telemetry where` (`--db`, `--json`), `agyctl telemetry model-advice` (`--project`, `--category`, `--risk`, `--size-band`, `--policy`, `--db`, `--json`), `agyctl dashboard` (`--db`, `--host`, `--port`, `--idle-timeout`, `--refresh-cooldown`, `--no-browser`, source overrides).

## Security Model & Honest Limits

- **Enforced:** `agy-guard.exe` Job Object (`KILL_ON_JOB_CLOSE`), wall-clock timeout (exit `124`), allowlisted scrubbed env, workspace mutex (exit `75`), parallel semaphore (`1..4`); fail-closed `PreToolUse` (`hook-pre-dispatch`, 45 s deadline) and `PostToolUse` (`hook-post-dispatch`, verified-tree termination + incident block); `.git/config` code-execution check (`fsmonitor`/`hooksPath`/`pager`/`external`/`textconv`/`alias`/`include`); `state.json` mirror + protected-file hashes + opt-in `lock-config`/`check-lock`; and dashboard hardening (`127.0.0.1`-only, read-only SQLite `?mode=ro`, one-time token -> `HttpOnly; SameSite=Strict` cookie, `Host`/`Origin`/`Referer` checks, `GET`/`HEAD`-only `405`, strict CSP, `textContent`-only DOM, SHA-256-only evidence serving, zero credentials, idle shutdown).
- **Honest limits (NOT enforced):** `agy` runs under your **same Windows account** (`--dangerously-skip-permissions`) with no filesystem or network isolation (`~/.gemini`, `~/.claude`, `~/.ssh`, git credentials, and git push/history rewrites are accessible; `agy --sandbox` blocks workspace shell commands while allowing outside file writes). Prompts, branch names, hooks (user-disableable), and hashes are **not security isolation**. `lock-config` does not stop parent-folder renames of `.claude` or deleting `CLAUDE.md` (detected by `check-lock`). Tests run in Claude's account. To hide unused `agent-delegation` MCP servers in other sessions, add `"mcp__plugin_agent-delegation_codex-wrapper"` and `"mcp__plugin_agent-delegation_opencode-wrapper"` to `permissions.deny`. See [docs/SECURITY.md](docs/SECURITY.md).

## Privacy, CI Verification, Troubleshooting & Limitations

- **Privacy:** All state stays local under `%USERPROFILE%\.antigravity-dev\` (avoids MSIX `%LOCALAPPDATA%` virtualization) and `<project>\.agent-runs\antigravity-dev\`. `telemetry/redact.py` scrubs home paths (`<home>`), OS usernames (`<user>`), secret patterns (`[REDACTED_SECRET]`), and hashes tool commands; nothing is uploaded by `agyctl` or the dashboard.
- **CI verification (`.github/workflows/rc-verification.yml` on `windows-2022` & `windows-2025`, zero secrets):** `privacy-scan` (real tree scan), `regression` (`run_tests.py --full`), `guard` (real `csc.exe` + Job Objects), `fresh-install` (`dist/install.ps1` + `--try-real-claude`), `upgrade` (`0.9.0` `caf6a80` upgrade + `uninstall --restore`), `recovery` (mid-install kill, `repair`, `hook-pre-dispatch`), and `dashboard` (ingest idempotence, deterministic ZIP SHA-256, live `127.0.0.1` HTTP probes). **Simulated in CI:** `tests/ci/shims/` emulate `claude`, `agy`, and `winget`, and local harness runs pass `--fake-registry`; no real `agy --print`, `claude -p`, or OAuth sign-in runs in CI.
- **Troubleshooting:** Store Python stub -> `winget install -e --id Python.Python.3.12`; `dispatch_agy` missing / `restart_loop` -> restart Claude + `/antigravity-dev:antigravity-dev resume` or `agyctl repair`; quota exit `8` -> wait until `reset_utc` (never `force=True`); exit `75`/`124` -> `agyctl preflight` / `cancel`; `TAMPERED` -> compare `state.json` mirrors and `git diff -- CLAUDE.md .claude`. See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) and [docs/RECOVERY.md](docs/RECOVERY.md).
- **Limitations:** Supervised Windows-only workflow; Claude subscription quota/billing is `unavailable`; account-wide quota snapshots may include other usage (consumption sums `max(0, before - after)` per dispatch pair, reports `replenished` separately without subtraction, flags `after > before` as `replenished_during_dispatch` with 0 consumption, and labels first-to-last difference `net change` only); `n < 3` model slices show `insufficient data` and `model-advice` is suggestions-only; `0.10`/`0.11` A/B token savings await a matched VoxStride run.

## Documentation

[Dashboard User Guide](docs/dashboard/USER-GUIDE.md) | [v0.11 Results](docs/dashboard/V0.11-RESULTS.md) | [User Guide](docs/USER-GUIDE.md) | [Example Prompts](docs/EXAMPLE-PROMPTS.md) | [Troubleshooting](docs/TROUBLESHOOTING.md) | [Recovery](docs/RECOVERY.md) | [Security](docs/SECURITY.md) | [Benchmarks](docs/BENCHMARKS.md) | [Changelog](CHANGELOG.md) | [License (MIT)](LICENSE) | [Third-Party Notices](THIRD-PARTY-NOTICES.md)
