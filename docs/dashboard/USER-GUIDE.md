# antigravity-dev Telemetry Dashboard User Guide

Local, zero-AI, read-only engineering telemetry dashboard for `antigravity-dev` (`v0.11.0-rc1`).

## How to Open

### 1. From the `antigravity-dev` launcher

```powershell
antigravity-dev dashboard
```

Optional flags pass directly through to `agyctl dashboard` (for example `--port 0`, `--idle-timeout 1200`, `--no-browser`, `--data-dir <dir>`).

### 2. Directly via `agyctl dashboard`

```powershell
python <plugin-dir>\tools\agyctl.py dashboard
```

Key options:

- `--host 127.0.0.1` (default; non-loopback addresses are refused)
- `--port 0` (OS-assigned random ephemeral port)
- `--idle-timeout 1200` (auto-shutdown in seconds after last authenticated request; default 20 minutes)
- `--refresh-cooldown 5` (minimum seconds between `/api/refresh` runs)
- `--no-browser` (prints the one-time launch URL without opening a browser)
- `--db <path>` / `--data-dir <dir>` (override SQLite database or plugin data directory)
- `--transcript-root <dir>` / `--project <dir>` / `--runs-dir <dir>` / `--guard-runs-dir <dir>` / `--evidence-dir <dir>` (override ingestion/evidence sources)

### 3. Optional Start-Menu Shortcut (Windows, No Admin)

During `agyctl install` or `agyctl repair`, passing `--dashboard-shortcut` (or consenting when prompted interactively) creates a per-user Start-menu shortcut:

- `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Antigravity Dev Dashboard.lnk`

It invokes `antigravity-dev.cmd dashboard` via PowerShell `WScript.Shell` (no administrator privileges required). Running `agyctl uninstall` removes the shortcut if it was created by the installer.

## What Each View Means

All screenshots in [docs/images/](../images/) show **synthetic demo data** (`demo-shop`, `demo-api`, `demo-cli`).

1. **Overview (`#overview`)** ([light](../images/overview-light.png), [dark](../images/overview-dark.png), [mobile](../images/overview-mobile.png)): Supervised project summary, global Claude vs. `agy` token KPIs (thinking tokens kept separate), dispatch counts (utility calls excluded), security flags, guard/wrapper disagreements, ingest errors, separate output vs. cache-read charts, and latest account-wide quota gauges.
2. **Projects (`#projects`)** ([screenshot](../images/projects.png)): Project inventory with disambiguated display names (`name (<hash6>)` on basename collisions) and `"Show empty projects"` toggle (hidden by default).
3. **Project detail (`#project/<id>`)**: Per-project iterations, tasks, findings, test runs, interventions, sessions, and unified dispatch timeline.
4. **Live (`#live`)** ([screenshot](../images/live.png)): Currently active guarded dispatches, blocked quota pools, pending approvals/open findings, recent ingest errors, and flagged dispatches.
5. **Tokens (`#tokens`)** ([screenshot](../images/tokens.png)): Deduplicated Claude response tokens (`input`, `output`, `thinking` part of output and never added, `cache_read`, `cache_write_5m`, `cache_write_1h`) alongside `agy` tokens (`input`, `output`, `thinking` separate) grouped by `project`, `model`, `phase`, or `iteration`.
6. **Models (`#models`)** ([screenshot](../images/models.png)): Quality-gate-first model comparison tables and charts across `model`, `language`, `category`, `project`, and `plugin_version` within size bands (`S / M / L`), full-cycle task cost breakdown, and suggestions-only adaptive policy advice (`docs/dashboard/model-policy.json`). Sample sizes `n < 3` are marked **`insufficient data`**.
7. **Efficiency (`#efficiency`)** ([screenshot](../images/efficiency.png)): Deterministic rule findings (`EFF-01` through `EFF-09`) with severity (`high` / `medium` / `low`), observed value vs. documented threshold, and clickable evidence links.
8. **Quality (`#quality`)** ([screenshot](../images/quality.png)): Baseline vs. final test counts (shown only when two distinct `test_runs` records exist), expandable per-assembly parts, failing test classification (`new`, `pre-existing`, `environmental`), findings register, iteration correction counts, interventions log, and requirement verification status.
9. **Quota (`#quota`)** ([screenshot](../images/quota.png)): Account-wide pool gauges (`Gemini Models`, `Claude and GPT models`) with captured UTC, human age, `stale (>1h)` warning badge, weekly/5h reset times, snapshot history chart, and an on-demand **Refresh Quota** button (`GET /api/refresh?quota=1`).
10. **Dispatches (`#dispatches`)** ([screenshot](../images/dispatches.png)): Authoritative `agy-guard.exe` vs. advisory wrapper reconciliation, security flags (`UNGUARDED`), disagreements, sortable columns, and utility-call filter.
11. **Reports (`#reports`)** ([screenshot](../images/reports.png)): Deterministic UTC period rollups (`day`, `week`, `month`, `all`) with downloads for Markdown, self-contained HTML, per-table CSVs, JSON, and a hashed evidence ZIP (`SHA256SUMS`), plus quota consumption with rolling-window recoveries shown as `replenished` and excluded from consumption totals.
12. **Ingest errors (`#ingest-errors`)**: Malformed files and JSONL line parse errors recorded during ingestion.

## CLI Analytics & Policy Advice

```powershell
python <plugin-dir>\tools\agyctl.py telemetry where --json
python <plugin-dir>\tools\agyctl.py telemetry ingest --json
python <plugin-dir>\tools\agyctl.py telemetry model-advice --json
python <plugin-dir>\tools\agyctl.py telemetry report --period week --format md --out .\rep
python <plugin-dir>\tools\agyctl.py telemetry export-evidence --project <id> --out .\evidence.zip
```

`model-advice` emits **suggestions only** (`suggestions_only: true`, `config_modified: false`):
- Downgrades are suggested only after `>= 5` verified comparable clean successes with zero corrections.
- High-risk and security categories are **never** recommended for downgrade.
- Failed audits, high risk, or prior corrections trigger escalation advice.

## Quality Labels

Every metric carries one of six provenance tags:

| Label | Meaning |
| --- | --- |
| `measured` | Direct authoritative telemetry (deduplicated Claude JSONL by `requestId`, `agy-guard.exe` state, live `fetch_usage`, or parsed `test.log`). |
| `reported` | Tool self-reported output (`agy --output-format json` usage, `quota.json`, or advisory wrapper JSON). |
| `imported` | Best-effort import from Markdown (`TRACKER.md`, `AUDIT-LOG.md`). **Never inferred verified unless the record states `VERIFIED by Claude`.** |
| `declared` | Declared task/project metadata (`state.json`, `record-dispatch`). |
| `estimated` | Derived fallback when exact end timestamp is absent (e.g., guard file `mtime`). |
| `unavailable` | Not recorded or not exposed by the underlying telemetry source. |

## Privacy & Security

- **Localhost-only:** Strictly bound to `127.0.0.1` on an ephemeral port (`port=0`), rejecting non-loopback peers, mismatched `Host`, foreign `Origin`/`Referer`, and all non-`GET`/`HEAD` methods (`405`).
- **One-time token + cookie:** Launch URL uses a single-use 256-bit token exchanged immediately (`302`) for an `HttpOnly; SameSite=Strict` session cookie.
- **No XSS / no external assets:** Zero CDN links, strict CSP (`default-src 'none'`), and all UI text rendered via DOM `textContent` / `createElement` (never `innerHTML`).
- **Redaction:** User home directories are redacted to `<home>`, usernames to `<user>`, API keys/tokens are scrubbed, tool commands are stored as SHA-256 hashes only, and evidence files are served strictly by stored SHA-256 hash.

## Limits

- **Claude subscription quota/billing** is not exposed programmatically (`unavailable`); local transcript token counts are `measured`.
- **Quota snapshots are account-wide** (no per-project attribution when dispatches overlap; rolling-window recoveries are labeled `replenished` and excluded from consumption totals).
- **Zero AI calls & no background daemon:** Ingestion, efficiency rules, and model advice are 100% deterministic Python (`stdlib` only), and the dashboard server shuts down automatically after the idle timeout.
