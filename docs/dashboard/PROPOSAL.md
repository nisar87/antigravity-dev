# Development Intelligence Dashboard Proposal

- **Status:** design proposed, not started
- **Target:** `v0.11` (separate branch `dashboard/0.11` after `v0.10` is verified)
- **v0.10 boundary:** `v0.10` only records per-dispatch model selection reason and risk class; no dashboard ingester, SQLite store, or HTTP server ships in `v0.10`.

## 1. Goals

1. **Full-cycle visibility:** Measure total development cost (developer `agy` tokens, Claude supervisor tokens, test execution time, correction iterations, interventions, and wall-clock duration) per project, task, iteration, and phase using authoritative local telemetry.
2. **Honest provenance:** Label every figure with an explicit data quality tag (`measured | reported | imported | declared | estimated | unavailable`) and reconcile wrapper vs. guard records without hiding discrepancies.
3. **Model effectiveness & adaptive selection:** Compare models fairly across languages, task categories, risk classes, projects, and plugin versions within comparable size bands, surfacing policy suggestions only after sufficient verified successes and never downgrading security-critical work.
4. **Zero-cost, local-only operation:** Run purely on Python standard library (`stdlib` only) with zero AI calls, zero external CDN/framework dependencies, strict localhost security controls, and no persistent background daemon.

## 2. Existing Telemetry Sources

| Source | Path / Origin | Contents & Semantics | Handling & Quality Rules |
| --- | --- | --- | --- |
| **Claude transcript JSONL** | `~/.claude/projects/<project>/<session>.jsonl` | Per-response usage: `input_tokens`, `output_tokens`, `thinking` tokens, `cache_read_input_tokens`, and `cache_creation_input_tokens` broken down into `ephemeral_5m_input_tokens` (5m) and `ephemeral_1h_input_tokens` (1h) cache writes. | Streaming/tool-use updates emit **duplicated lines per response** sharing the same `requestId`. **Dedupe strictly by `requestId`** (retaining the final complete usage payload per `requestId`). Quality: `measured`. |
| **Wrapper run records** | `<runs_dir>/<run_id>.json` | `argv`, `pid`, `cwd`, `model`, `started_at`, `ended_at`, `state`, `exit_code`, `stdout_path`, `stderr_path`. | **Advisory only.** Known premature-completion defect (`agent-delegation` may mark `finished` while `agy-guard.exe` / `agy.exe` is still running). Never authoritative for process state, exit code, or duration. |
| **Guard state files** | `%USERPROFILE%\.antigravity-dev\guard-runs\*.json` | `guard_pid`, `child_pid`, `cwd`, `started_utc`, `ended_utc`, `state`, `exit_code`, `run_id`, `wrapper`. | **Authoritative** for process state, true start/end times, duration, and exit code. Guard values always win over wrapper records; mismatches raise a `disagreement_flag`. Quality: `measured`. |
| **`agy` output JSON** | `<runs_dir>/<run_id>.out` | Token summary from `agy --output-format json`: `input_tokens`, `output_tokens`, `total_tokens`, `computed_total`, `total_mismatch`, and **thinking tokens kept separate**. | Parse `usage` object and keep `thinking_tokens` in a separate column (`agy_usage.thinking_tokens`) rather than folding into `output_tokens`. Flag `total_mismatch` when reported `total_tokens != input + output`. Quality: `reported`. |
| **`agy usage --json`** | `agyctl usage` / `usage_snapshots` | Quota pool remaining fractions (`weekly`, `5h`) and `reset_time` per pool (`Gemini Models`, `Claude and GPT models`). | **Account-wide**, never per-project. Quota snapshots are stored without a `project` column. Quality: `reported`. |
| **Plugin state & install files** | `%USERPROFILE%\.antigravity-dev\`: `projects.json`, `model-stats.json`, `quota.json`, `install/journal.json`, `incidents/*.json`, and `<project>\.agent-runs\antigravity-dev\state.json` | Supervised project registry, model counters, quota block history, install/HKCU backup journal, security incidents, iteration/audit state. | Ingested deterministically; `state.json` mirror disagreements flagged. Quality: `measured` / `reported`. |
| **Markdown workflow artifacts** | `TRACKER.md`, `docs/development/audit-log.md`, `DEV-REPORT-*.md`, `AUDIT-REPORT*.md` | Historical iterations, findings, decisions, and metrics predating structured telemetry. | **Best-effort import only**; every imported record/metric is explicitly flagged with quality `'imported'`. |

## 3. Missing Data (Gaps to Close in v0.11)

The following data is incomplete or absent in `v0.10` and earlier runs and is explicitly tracked as missing or phased in for `v0.11`:

1. **Structured phase markers:** Explicit timestamps bracketing `preflight`, `brief`, `dispatch`, `await`, `audit`, `test`, `fix`, and `verify` phases inside a supervisor iteration.
2. **Task / requirement IDs:** Consistent linkage from user requirements (`R-*`) and tasks to supervisor turns, `dispatch_agy` runs, findings, and test runs.
3. **Structured test results:** Machine-readable per-run pass/fail/error/skip counts, command, duration, and per-test failure classification (`new`, `pre-existing`, `environmental`).
4. **Structured findings register:** Normalized findings table (ID, severity, category, origin, introduced iteration, resolved iteration, file/symbol reference) rather than Markdown prose alone.
5. **Intervention log:** Structured log of manual user/supervisor interventions (manual process kills, Desktop restarts, `repair` approvals, policy overrides, lock breaks).
6. **Claude subscription usage:** Programmatic Claude Pro/Max/Team subscription quota/billing telemetry is **unavailable**; local token totals from transcript JSONL are measured, while subscription pool headroom/dollar cost remains `unavailable`.

*(Bridge in `v0.10`: per-dispatch `selection_reason` and `risk_class` are recorded so `v0.11` has structured dispatch intent from day one.)*

## 4. Architecture

### 4.1 Storage & Incremental Ingester

- **Database:** SQLite in **WAL mode** (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`) at `%USERPROFILE%\.antigravity-dev\telemetry.db` (outside `%LOCALAPPDATA%` to avoid MSIX virtualization).
- **Ingester:** Pure Python **stdlib-only**, incremental, resumable, and idempotent.
  - Uses `ingest_cursors` (file path, byte offset, `mtime_ns`, size, SHA-256 prefix) so interrupted runs resume cleanly and re-runs produce identical totals.
  - **Zero AI calls:** No LLM calls, no network calls, and no external packages during ingestion or aggregation.

### 4.2 Local Server & Security Controls (`agyctl dashboard`)

- **Process model:** Foreground stdlib `http.server.ThreadingHTTPServer` launched on demand by `agyctl dashboard`. **Idle auto-shutdown** (default 30 minutes without authenticated requests) ensures **no persistent background process** lingers.
- **Network binding:** Bound strictly to `127.0.0.1` on an OS-assigned **random ephemeral port** (`port=0`). Non-local peer addresses (`!= 127.0.0.1`) are rejected.
- **Authentication:**
  - Startup generates a cryptographically random one-time URL token (`secrets.token_urlsafe(32)`) printed in the launch URL `http://127.0.0.1:<port>/?token=<one-time>`.
  - First valid request exchanges the one-time token for a random session cookie (`Set-Cookie: agydash_sid=<secret>; HttpOnly; SameSite=Strict; Path=/`) and **invalidates the one-time URL token immediately**.
  - All subsequent HTML/API/evidence requests require the valid session cookie; missing/invalid tokens return `401`/`403`.
- **Request hardening:**
  - **`Host` / `Origin` checks:** Reject any request whose `Host` header is not `127.0.0.1:<port>` (or `localhost:<port>`) or whose `Origin` / `Referer` (when present) mismatches the local origin.
  - **`GET`-only:** Reject `POST`, `PUT`, `DELETE`, `PATCH`, and `OPTIONS` with `405 Method Not Allowed` (read-only viewer; policy approvals happen via CLI/supervisor flow, not unauthenticated HTTP mutations).
  - **Strict CSP:** `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`.
- **Frontend:** Zero CDN links, zero third-party frameworks. Self-contained **vanilla JS + inline SVG** charts with **light/dark** theme toggle.
- **XSS & hostile-log safety:** All untrusted text (transcript snippets, `agy` stdout/stderr, git commits, Markdown imports, filenames) is rendered strictly via DOM `textContent` / safe text nodes (never `innerHTML`, `outerHTML`, or `document.write`).
- **Redaction & evidence serving:**
  - Environment snapshots store **only managed env keys** (`AGY_BIN`, `AGY_MCP_MODEL`, `MCP_TIMEOUT`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`, `AGY_MCP_FATAL_PATTERNS`, `AGY_GUARD_*`) with home paths redacted to `<home>`; secrets and arbitrary env vars are never stored.
  - Evidence files are served **only by stored SHA-256 hash** (`/api/evidence/<sha256>`) looked up in the `evidence` table, never by arbitrary filesystem path.

## 5. Schema

Every quantitative metric column or row includes a `quality` provenance column with domain:
`quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))`.

| Table | Key Columns & Provenance |
| --- | --- |
| `projects` | `project_id PK`, `name`, `redacted_path`, `primary_language`, `created_utc`, `quality` |
| `sessions` | `session_id PK`, `project_id FK`, `started_utc`, `ended_utc`, `claude_version`, `plugin_version`, `source_jsonl_hash`, `quality` |
| `tasks` | `task_id PK`, `project_id FK`, `external_ref` (e.g. `R-*`), `title`, `category`, `declared_risk`, `computed_risk`, `size_band`, `status`, `quality` |
| `iterations` | `iteration_id PK`, `task_id FK`, `project_id FK`, `iter_num`, `started_utc`, `ended_utc`, `outcome`, `correction_count`, `quality` |
| `phase_events` | `event_id PK`, `iteration_id FK`, `session_id FK`, `phase`, `started_utc`, `ended_utc`, `duration_s`, `quality` |
| `claude_responses` | **`request_id TEXT PRIMARY KEY`**, `session_id FK`, `timestamp_utc`, `model`, `input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `cache_write_5m_tokens`, `cache_write_1h_tokens`, `quality` (`measured`) |
| `dispatches` | `dispatch_id PK`, `iteration_id FK`, `run_id UNIQUE`, `guard_pid`, `requested_model`, `actual_model`, `selection_reason`, `risk_class`, **`guard_started_utc`**, **`guard_ended_utc`**, **`guard_exit_code`**, **`guard_duration_s`**, `wrapper_state`, `wrapper_exit_code`, `wrapper_ended_utc`, `disagreement_flag` (1 if guard vs. wrapper disagree), `time_source` (`'guard'` wins), `quality` |
| `agy_usage` | `dispatch_id PK/FK`, `input_tokens`, `output_tokens`, **`thinking_tokens`** (separate), `reported_total_tokens`, `computed_total_tokens`, `total_mismatch`, `quality` (`reported`) |
| `quota_snapshots` | `snapshot_id PK`, `captured_utc`, `pool`, `weekly_remaining`, `h5_remaining`, `reset_utc`, `attributable_dispatch_id FK NULL`, `attribution_status` (`'attributable' | 'unattributable'`), `quality` (**no `project` column** — quota is account-wide) |
| `test_runs` | `test_run_id PK`, `iteration_id FK`, `command`, `execution_kind` (`'deterministic_exec' | 'ai_test_authoring'`), `passed`, `failed`, `errors`, `skipped`, `duration_s`, `exit_code`, `quality` |
| `test_failures` | `failure_id PK`, `test_run_id FK`, `test_name`, `classification` (`'new' | 'pre-existing' | 'environmental'`), `summary`, `quality` |
| `findings` | `finding_id PK`, `iteration_id FK`, `severity`, `category`, `origin`, `status`, `resolved_iteration_id FK`, `file_ref`, `quality` |
| `interventions` | `intervention_id PK`, `project_id FK`, `iteration_id FK`, `kind`, `actor`, `reason`, `timestamp_utc`, `quality` |
| `evidence` | `sha256 PK`, `project_id FK`, `iteration_id FK`, `media_type`, `redacted_label`, `stored_path`, `size_bytes`, `quality` |
| `ingest_cursors` | `source_path PK`, `source_kind`, `byte_offset`, `mtime_ns`, `file_size`, `head_sha256`, `updated_utc` |
| `activities` | `activity_id PK`, `project_id FK`, `task_id FK`, `iteration_id FK`, `phase`, `dispatch_id FK`, `requested_model`, `actual_model`, `selection_reason`, `task_category`, `complexity`, `computed_risk`, `declared_risk`, `dev_tokens`, `supervision_tokens`, `guard_duration_s`, `quota_delta_5h`, `quota_delta_weekly`, `quota_attribution`, `test_pass`, `test_fail`, `defect_count`, `correction_iterations`, `escalated`, `escalation_reason`, `verified_outcome`, `quality` |

## 6. Model Analytics

Each normalized `activities` record captures:
- **Context:** `project`, `task`, `iteration`, `phase`.
- **Model & intent:** `requested_model` vs. `actual_model`, `selection_reason`, `task_category`, `complexity`, and `risk_class` (computed deterministically from changed files, security-sensitive paths, and diff size **plus** declared risk).
- **Cost & duration:** Developer tokens (`agy_usage`, thinking separate), **guard duration** (`guard_duration_s`), and **Claude supervision tokens** measured strictly between the iteration's `brief` timestamp and `verify`/verdict timestamp.
- **Quota attribution:** Quota delta (`5h` / `weekly`) is attributed to a dispatch **only when no overlapping run occurred** in the snapshot interval; otherwise marked **`'unattributable'`**.
- **Outcomes & rework:** Deterministic test results (`new` / `pre-existing` / `environmental` failures), defects/findings count, correction iterations, escalation or fallback events with reasons, and final verified outcome.
- **Separation of concerns:** **AI-assisted test creation / failure analysis** (supervisor/developer token & time cost) is tracked separately from **deterministic test execution** (`test_runs` wall-clock runtime and pass/fail counts).
- **Fair comparisons:** Model comparisons are sliced across `model`, `language`, `task_category`, `project`, and `plugin_version` **within comparable size bands** (e.g., `S / M / L` LOC or file count), always displaying sample size `n` and reporting **`'insufficient data'`** whenever `n` is below the minimum threshold.

## 7. Full-Cycle Cost

Full-cycle cost evaluates total engineering efficiency rather than raw `agy` tokens alone:
- **Inputs:** Developer (`agy`) tokens + Claude supervision tokens (brief-to-verdict) + correction iteration cost + deterministic test execution time + user/supervisor interventions + total wall-clock time.
- **Quality gate first:** Model or workflow changes are ranked **only after passing the verified quality gate** (zero missed seeded defects, zero unverified completions, zero unresolved security incidents or open high/medium findings). A cheaper or faster run that fails verification never outranks a verified run.

## 8. Adaptive Selection

- **Policy table:** Versioned mapping `(task_category, risk_class) -> target_model` stored in SQLite / policy config with version ID and approval timestamp.
- **Conservative downgrade:** A task class may be recommended for downgrade only after **sufficient verified comparable successes** within the same `(category, risk_class, size_band)` slice with zero quality regressions.
- **Automatic escalation:** Immediately escalate model tier after a failed audit, `high` risk class, or prior correction iterations on the task.
- **Security invariant:** **Never downgrade security-critical work** (hooks, guard, ACLs, installer, auth, secrets, permissions).
- **Human & supervisor authority:** Acceptance always remains with the supervisor (`verify` gate unchanged). Adaptive selection emits **suggestions only**; policy table changes never take effect automatically until the **user explicitly approves** the change.

## 9. Interface

`agyctl dashboard` serves a self-contained single-page web UI with six views:
1. **Overview:** Supervised projects, active/recent dispatches (with guard vs. wrapper status), account-wide quota pool gauges, unresolved incidents, and current policy version.
2. **Project:** Per-project iteration history, tasks, open/resolved findings, test pass/failure trends, and file hotspots.
3. **Live task:** Current task & iteration timeline by phase (`brief -> dispatch -> await -> audit -> test -> verify`), active guard run status, and live accumulated supervision vs. developer cost.
4. **Token analytics:** Deduplicated Claude tokens (`input`, `output`, `thinking`, `cache_read`, `cache_write_5m`, `cache_write_1h`) alongside `agy` tokens (`input`, `output`, `thinking` separate) and supervision-to-developer ratio.
5. **Efficiency:** Model comparison matrix across languages, categories, projects, and plugin versions within size bands (`n` and `'insufficient data'` badges), full-cycle cost breakdown, and pending adaptive-selection suggestions.
6. **Reports:** Daily, weekly, and monthly rollups with deterministic exports to **self-contained HTML**, **CSV**, and a **hashed evidence ZIP** (`SHA256SUMS` + stored-hash artifacts).

## 10. Acceptance Criteria

1. **Exact transcript deduplication:** Replaying the VoxStride session transcript JSONL produces **exact** token totals matching unique `requestId` records (zero double-counting across streaming updates).
2. **Idempotent & resumable ingest:** Running the ingester repeatedly or interrupting mid-file and resuming yields identical row counts and aggregate totals.
3. **No quota duplication across projects:** `quota_snapshots` has no `project` column; overlapping dispatches record quota delta as `'unattributable'` rather than duplicating account-wide pool deltas across projects.
4. **Guard wins over wrapper:** Whenever wrapper run state, exit code, or duration disagrees with `agy-guard.exe` state, guard values prevail and `disagreement_flag` is set.
5. **Every figure labelled:** Every displayed metric and exported cell carries its `quality` provenance (`measured | reported | imported | declared | estimated | unavailable`) and sample size `n` (or `'insufficient data'`).
6. **Strict HTTP server hardening:** Automated tests verify rejection of non-`127.0.0.1` connections, mismatched `Host` / `Origin`, missing/invalid/reused one-time tokens, missing session cookies, and all non-`GET` methods.
7. **Privacy & redaction (canary tests):** Canary secrets and real home paths injected into test fixtures never appear unredacted in `telemetry.db`, API responses, HTML/CSV reports, or evidence bundles.
8. **Hostile log text inert:** Script/HTML XSS payloads in transcripts, `agy` logs, commit messages, and imported Markdown render strictly as literal text (`textContent`), never executed.
9. **Zero model calls:** Running the full ingester and dashboard suite with network blocked completes with zero outbound connections and zero AI calls.
10. **No persistent background process:** `agyctl dashboard` shuts down cleanly on exit or idle timeout leaving zero background processes.
11. **Stdlib only:** All dashboard/ingester Python modules pass `test_python_is_stdlib_only` with zero third-party dependencies.
