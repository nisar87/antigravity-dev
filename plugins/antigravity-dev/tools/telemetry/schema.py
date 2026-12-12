"""SQLite WAL schema and forward migrations for telemetry.db."""

import datetime
import os
import pathlib
import shlex
import sqlite3
import sys

sys.dont_write_bytecode = True

SCHEMA_VERSION = 9

QUALITY_VALUES = (
    "measured",
    "reported",
    "imported",
    "declared",
    "estimated",
    "unavailable",
)
_Q_DOMAIN = "('measured','reported','imported','declared','estimated','unavailable')"

_V1_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS projects (
        project_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        path_hash TEXT NOT NULL UNIQUE,
        redacted_path TEXT NOT NULL,
        primary_language TEXT,
        created_utc TEXT,
        last_used_utc TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(project_id),
        started_utc TEXT,
        ended_utc TEXT,
        claude_version TEXT,
        plugin_version TEXT,
        source_jsonl_hash TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        task_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(project_id),
        external_ref TEXT,
        title TEXT,
        category TEXT,
        declared_risk TEXT,
        computed_risk TEXT,
        size_band TEXT,
        status TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS iterations (
        iteration_id TEXT PRIMARY KEY,
        task_id TEXT REFERENCES tasks(task_id),
        project_id TEXT NOT NULL REFERENCES projects(project_id),
        iter_num INTEGER NOT NULL,
        started_utc TEXT,
        ended_utc TEXT,
        outcome TEXT,
        correction_count INTEGER NOT NULL DEFAULT 0,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS phase_events (
        event_id TEXT PRIMARY KEY,
        iteration_id TEXT REFERENCES iterations(iteration_id),
        session_id TEXT REFERENCES sessions(session_id),
        phase TEXT NOT NULL,
        started_utc TEXT,
        ended_utc TEXT,
        duration_s REAL,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS claude_responses (
        request_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(session_id),
        project_id TEXT REFERENCES projects(project_id),
        message_id TEXT,
        timestamp_utc TEXT,
        model TEXT,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        thinking_tokens INTEGER NOT NULL DEFAULT 0,
        cache_read_tokens INTEGER NOT NULL DEFAULT 0,
        cache_write_tokens INTEGER NOT NULL DEFAULT 0,
        cache_write_5m_tokens INTEGER NOT NULL DEFAULT 0,
        cache_write_1h_tokens INTEGER NOT NULL DEFAULT 0,
        tool_use_count INTEGER NOT NULL DEFAULT 0,
        tool_id_hashes_json TEXT NOT NULL DEFAULT '[]',
        quality TEXT NOT NULL DEFAULT 'measured' CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dispatches (
        dispatch_id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(project_id),
        iteration_id TEXT REFERENCES iterations(iteration_id),
        run_id TEXT UNIQUE,
        guard_pid INTEGER,
        requested_model TEXT,
        actual_model TEXT,
        selection_reason TEXT,
        risk_class TEXT,
        guard_state TEXT,
        guard_started_utc TEXT,
        guard_ended_utc TEXT,
        guard_exit_code INTEGER,
        guard_duration_s REAL,
        guard_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (guard_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        wrapper_argv0 TEXT,
        wrapper_state TEXT,
        wrapper_verdict TEXT,
        wrapper_exit_code INTEGER,
        wrapper_started_utc TEXT,
        wrapper_ended_utc TEXT,
        wrapper_duration_s REAL,
        wrapper_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (wrapper_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        authoritative_status TEXT,
        disagreement_flag INTEGER NOT NULL DEFAULT 0,
        disagreement_reason TEXT,
        time_source TEXT NOT NULL DEFAULT 'guard' CHECK (time_source IN ('guard','wrapper','unavailable')),
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agy_usage (
        dispatch_id TEXT PRIMARY KEY REFERENCES dispatches(dispatch_id),
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        thinking_tokens INTEGER NOT NULL DEFAULT 0,
        cache_read_tokens INTEGER NOT NULL DEFAULT 0,
        reported_total_tokens INTEGER NOT NULL DEFAULT 0,
        computed_total_tokens INTEGER NOT NULL DEFAULT 0,
        total_mismatch INTEGER NOT NULL DEFAULT 0,
        quality TEXT NOT NULL DEFAULT 'reported' CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS quota_snapshots (
        snapshot_id TEXT PRIMARY KEY,
        captured_utc TEXT NOT NULL,
        pool TEXT NOT NULL,
        weekly_remaining REAL,
        h5_remaining REAL,
        reset_utc TEXT,
        blocked INTEGER NOT NULL DEFAULT 0,
        source_kind TEXT,
        attributable_dispatch_id TEXT REFERENCES dispatches(dispatch_id),
        attribution_status TEXT NOT NULL DEFAULT 'unattributable' CHECK (attribution_status IN ('attributable','unattributable')),
        quality TEXT NOT NULL DEFAULT 'reported' CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS test_runs (
        test_run_id TEXT PRIMARY KEY,
        iteration_id TEXT REFERENCES iterations(iteration_id),
        project_id TEXT REFERENCES projects(project_id),
        command TEXT,
        execution_kind TEXT CHECK (execution_kind IN ('deterministic_exec','ai_test_authoring')),
        passed INTEGER,
        failed INTEGER,
        errors INTEGER,
        skipped INTEGER,
        duration_s REAL,
        exit_code INTEGER,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS test_run_parts (
        part_id TEXT PRIMARY KEY,
        test_run_id TEXT NOT NULL REFERENCES test_runs(test_run_id),
        part_index INTEGER NOT NULL,
        assembly TEXT NOT NULL,
        passed INTEGER,
        failed INTEGER,
        errors INTEGER,
        skipped INTEGER,
        total INTEGER,
        duration_s REAL,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS test_failures (
        failure_id TEXT PRIMARY KEY,
        test_run_id TEXT NOT NULL REFERENCES test_runs(test_run_id),
        test_name TEXT NOT NULL,
        classification TEXT CHECK (classification IN ('new','pre-existing','environmental')),
        summary TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS findings (
        finding_id TEXT PRIMARY KEY,
        iteration_id TEXT REFERENCES iterations(iteration_id),
        project_id TEXT REFERENCES projects(project_id),
        severity TEXT,
        category TEXT,
        origin TEXT,
        status TEXT,
        resolved_iteration_id TEXT REFERENCES iterations(iteration_id),
        file_ref TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS interventions (
        intervention_id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(project_id),
        iteration_id TEXT REFERENCES iterations(iteration_id),
        kind TEXT,
        actor TEXT,
        reason TEXT,
        timestamp_utc TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence (
        sha256 TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(project_id),
        iteration_id TEXT REFERENCES iterations(iteration_id),
        media_type TEXT,
        redacted_label TEXT,
        stored_path TEXT,
        size_bytes INTEGER,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ingest_cursors (
        path_hash TEXT PRIMARY KEY,
        redacted_path TEXT NOT NULL,
        source_kind TEXT NOT NULL,
        byte_offset INTEGER NOT NULL DEFAULT 0,
        mtime_ns INTEGER NOT NULL DEFAULT 0,
        file_size INTEGER NOT NULL DEFAULT 0,
        head_sha256 TEXT NOT NULL DEFAULT '',
        project_hash TEXT,
        session_id TEXT,
        malformed_lines INTEGER NOT NULL DEFAULT 0,
        updated_utc TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS activities (
        activity_id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(project_id),
        task_id TEXT REFERENCES tasks(task_id),
        iteration_id TEXT REFERENCES iterations(iteration_id),
        phase TEXT,
        dispatch_id TEXT REFERENCES dispatches(dispatch_id),
        requested_model TEXT,
        actual_model TEXT,
        selection_reason TEXT,
        task_category TEXT,
        complexity TEXT,
        computed_risk TEXT,
        declared_risk TEXT,
        dev_tokens INTEGER,
        dev_tokens_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (dev_tokens_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        supervision_tokens INTEGER,
        supervision_tokens_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (supervision_tokens_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        guard_duration_s REAL,
        guard_duration_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (guard_duration_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        quota_delta_5h REAL,
        quota_delta_weekly REAL,
        quota_attribution TEXT CHECK (quota_attribution IN ('attributable','unattributable')),
        quota_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (quota_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        test_pass INTEGER,
        test_fail INTEGER,
        test_quality TEXT NOT NULL DEFAULT 'unavailable' CHECK (test_quality IN ('measured','reported','imported','declared','estimated','unavailable')),
        defect_count INTEGER,
        correction_iterations INTEGER,
        escalated INTEGER NOT NULL DEFAULT 0,
        escalation_reason TEXT,
        verified_outcome TEXT,
        recorded_utc TEXT,
        source_kind TEXT,
        quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_claude_responses_session ON claude_responses(session_id)",
    "CREATE INDEX IF NOT EXISTS idx_claude_responses_project ON claude_responses(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_dispatches_project ON dispatches(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_dispatches_guard_pid ON dispatches(guard_pid)",
    "CREATE INDEX IF NOT EXISTS idx_quota_snapshots_pool_ts ON quota_snapshots(pool, captured_utc)",
    "CREATE INDEX IF NOT EXISTS idx_activities_project ON activities(project_id)",
]


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def resolve_db_path(db_override=None, resolved_data_dir=None):
    """Resolve telemetry.db path: explicit --db override first, else <data_dir>/telemetry.db."""
    if db_override and str(db_override).strip():
        return os.path.abspath(str(db_override).strip())
    if resolved_data_dir and str(resolved_data_dir).strip():
        return os.path.abspath(os.path.join(str(resolved_data_dir).strip(), "telemetry.db"))
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.abspath(os.path.join(home, ".antigravity-dev", "telemetry.db"))


def _migrate_v1(conn):
    for stmt in _V1_STATEMENTS:
        conn.execute(stmt)


_UTILITY_COMMANDS = frozenset({
    "usage", "/usage",
    "models", "/models",
    "version", "/version",
    "help", "/help",
})
_UTILITY_FLAGS = frozenset({"--help", "-h", "--version", "-v", "-V"})


def classify_dispatch_kind(args_text=None, argv=None):
    """Classify a dispatch/guard record as 'utility' (usage/models/version/--help) or 'dispatch'."""
    tokens = []
    if isinstance(argv, (list, tuple)) and len(argv) > 1:
        tokens = [str(x).strip() for x in argv[1:] if str(x).strip()]
    elif isinstance(args_text, str) and args_text.strip():
        raw = args_text.strip()
        try:
            tokens = [t.strip() for t in shlex.split(raw, posix=True) if t.strip()]
        except ValueError:
            tokens = [t.strip().strip("\"'") for t in raw.split() if t.strip()]

    if not tokens:
        return "dispatch"

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()
        if low in _UTILITY_FLAGS:
            return "utility"
        if low in ("-p", "--print"):
            if i + 1 < len(tokens):
                nxt = tokens[i + 1].strip().lower()
                if nxt in _UTILITY_COMMANDS:
                    return "utility"
                i += 2
                continue
            i += 1
            continue
        if low.startswith("--print=") or low.startswith("-p="):
            payload = low.split("=", 1)[1].strip()
            if payload in _UTILITY_COMMANDS:
                return "utility"
            i += 1
            continue
        if low.startswith("-"):
            # Skip single value for common value-taking flags like --output-format json
            if low in ("--output-format", "--model", "-m", "--cwd") and i + 1 < len(tokens):
                i += 2
                continue
            i += 1
            continue
        if low in _UTILITY_COMMANDS:
            return "utility"
        # First positional non-utility command encountered
        return "dispatch"

    return "dispatch"


def derive_dispatch_fields(row):
    """Derive guarded, security_flag, authoritative_status, time_source, dispatch_kind, and quality."""
    has_guard = bool(row["guard_state"] or row["guard_started_utc"])
    argv0 = (row["wrapper_argv0"] or "").strip()
    if argv0:
        base = argv0.replace("\\", "/").rsplit("/", 1)[-1].lower()
        guarded = 1 if base == "agy-guard.exe" else 0
    elif has_guard:
        guarded = 1
    else:
        guarded = None

    has_wrapper_time = bool(row["wrapper_started_utc"] or row["wrapper_ended_utc"])
    args_prev = row["args_preview"] if (hasattr(row, "keys") and "args_preview" in row.keys()) else None
    dispatch_kind = classify_dispatch_kind(args_text=args_prev)

    if guarded == 0:
        sec_flag = 1
        sec_reason = f"unguarded dispatch: wrapper argv0={argv0} != agy-guard.exe"
        auth_status = "unguarded"
        time_src = "guard" if has_guard else ("wrapper" if has_wrapper_time else "unavailable")
        overall_q = "measured" if has_guard else "reported"
    elif has_guard:
        sec_flag = 0
        sec_reason = None
        if row["guard_state"] == "exited" and row["guard_exit_code"] == 124:
            auth_status = "timed_out"
        else:
            auth_status = row["guard_state"] or "unknown"
        time_src = "guard"
        overall_q = "measured"
    elif row["wrapper_state"] or row["wrapper_verdict"] or row["wrapper_started_utc"]:
        sec_flag = 0
        sec_reason = None
        auth_status = "unverified"
        time_src = "wrapper" if has_wrapper_time else "unavailable"
        overall_q = "reported"
    else:
        sec_flag = 0
        sec_reason = None
        auth_status = "unverified"
        time_src = "unavailable"
        overall_q = "declared"

    return {
        "guarded": guarded,
        "security_flag": sec_flag,
        "security_reason": sec_reason,
        "authoritative_status": auth_status,
        "time_source": time_src,
        "dispatch_kind": dispatch_kind,
        "quality": overall_q,
    }


def _migrate_v2(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
    add_cols = (
        ("guarded", "INTEGER CHECK (guarded IN (0, 1))"),
        ("security_flag", "INTEGER NOT NULL DEFAULT 0"),
        ("security_reason", "TEXT"),
        (
            "guard_ended_quality",
            "TEXT NOT NULL DEFAULT 'unavailable' CHECK "
            "(guard_ended_quality IN ('measured','reported','imported','declared','estimated','unavailable'))",
        ),
    )
    for col_name, col_def in add_cols:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE dispatches ADD COLUMN {col_name} {col_def}")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ingest_errors (
            error_id TEXT PRIMARY KEY,
            path_hash TEXT NOT NULL,
            redacted_path TEXT NOT NULL,
            file_name TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            error_kind TEXT NOT NULL,
            reason TEXT NOT NULL,
            line_count INTEGER NOT NULL DEFAULT 0,
            mtime_ns INTEGER,
            recorded_utc TEXT NOT NULL,
            quality TEXT NOT NULL DEFAULT 'measured' CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ingest_errors_path_hash ON ingest_errors(path_hash)")

    # Backfill existing v1 dispatches rows for AUD-D1-02 / AUD-D1-03 consistency.
    rows = conn.execute("SELECT * FROM dispatches").fetchall()
    for row in rows:
        has_guard = bool(row["guard_state"] or row["guard_started_utc"])
        g_end_q = "measured" if (has_guard and row["guard_ended_utc"]) else "unavailable"
        derived = derive_dispatch_fields(row)
        conn.execute(
            """
            UPDATE dispatches SET
                guarded = ?,
                security_flag = ?,
                security_reason = ?,
                guard_ended_quality = ?,
                authoritative_status = ?,
                time_source = ?,
                quality = ?
            WHERE dispatch_id = ?
            """,
            (
                derived["guarded"],
                derived["security_flag"],
                derived["security_reason"],
                g_end_q,
                derived["authoritative_status"],
                derived["time_source"],
                derived["quality"],
                row["dispatch_id"],
            ),
        )


def _migrate_v3(conn):
    d_cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
    if "args_preview" not in d_cols:
        conn.execute("ALTER TABLE dispatches ADD COLUMN args_preview TEXT")
    if "dispatch_kind" not in d_cols:
        conn.execute(
            "ALTER TABLE dispatches ADD COLUMN dispatch_kind TEXT NOT NULL DEFAULT 'dispatch' "
            "CHECK (dispatch_kind IN ('dispatch','utility'))"
        )

    q_cols = {r[1] for r in conn.execute("PRAGMA table_info(quota_snapshots)").fetchall()}
    if "weekly_reset_utc" not in q_cols:
        conn.execute("ALTER TABLE quota_snapshots ADD COLUMN weekly_reset_utc TEXT")
    if "h5_reset_utc" not in q_cols:
        conn.execute("ALTER TABLE quota_snapshots ADD COLUMN h5_reset_utc TEXT")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_dispatches_kind ON dispatches(dispatch_kind)")

    # Backfill guard-only guarded=1 and dispatch_kind on existing dispatches.
    rows = conn.execute("SELECT * FROM dispatches").fetchall()
    for row in rows:
        derived = derive_dispatch_fields(row)
        conn.execute(
            """
            UPDATE dispatches SET
                guarded = ?,
                security_flag = ?,
                security_reason = ?,
                authoritative_status = ?,
                time_source = ?,
                dispatch_kind = ?,
                quality = ?
            WHERE dispatch_id = ?
            """,
            (
                derived["guarded"],
                derived["security_flag"],
                derived["security_reason"],
                derived["authoritative_status"],
                derived["time_source"],
                derived["dispatch_kind"],
                derived["quality"],
                row["dispatch_id"],
            ),
        )


def _migrate_v4(conn):
    c_cols = {r[1] for r in conn.execute("PRAGMA table_info(claude_responses)").fetchall()}
    if "command_hashes_json" not in c_cols:
        conn.execute("ALTER TABLE claude_responses ADD COLUMN command_hashes_json TEXT NOT NULL DEFAULT '[]'")
    if "has_tool_use" not in c_cols:
        conn.execute("ALTER TABLE claude_responses ADD COLUMN has_tool_use INTEGER NOT NULL DEFAULT 0")

    d_cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
    for col_name, col_def in (
        ("commit_head", "TEXT"),
        ("declared_paths_json", "TEXT"),
        ("risk_hints_json", "TEXT"),
        ("plugin_version", "TEXT"),
    ):
        if col_name not in d_cols:
            conn.execute(f"ALTER TABLE dispatches ADD COLUMN {col_name} {col_def}")

    f_cols = {r[1] for r in conn.execute("PRAGMA table_info(findings)").fetchall()}
    for col_name, col_def in (
        ("finding_code", "TEXT"),
        ("summary", "TEXT"),
        ("reopen_count", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if col_name not in f_cols:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {col_name} {col_def}")

    a_cols = {r[1] for r in conn.execute("PRAGMA table_info(activities)").fetchall()}
    for col_name, col_def in (
        ("language", "TEXT"),
        (
            "language_quality",
            "TEXT NOT NULL DEFAULT 'unavailable' CHECK "
            "(language_quality IN ('measured','reported','imported','declared','estimated','unavailable'))",
        ),
        ("size_band", "TEXT"),
        ("files_changed", "INTEGER"),
        ("lines_changed", "INTEGER"),
        ("risk_hints_json", "TEXT"),
        ("computed_category", "TEXT"),
        ("declared_category", "TEXT"),
        (
            "classification_source",
            "TEXT NOT NULL DEFAULT 'unavailable' CHECK "
            "(classification_source IN ('computed','declared','unavailable'))",
        ),
        ("plugin_version", "TEXT"),
        ("test_duration_s", "REAL"),
        ("intervention_count", "INTEGER NOT NULL DEFAULT 0"),
        ("wall_clock_s", "REAL"),
        ("verified_by_claude", "INTEGER NOT NULL DEFAULT 0"),
        ("brief_utc", "TEXT"),
        ("verdict_utc", "TEXT"),
        ("supervision_responses", "INTEGER"),
        ("supervision_cache_read_tokens", "INTEGER"),
    ):
        if col_name not in a_cols:
            conn.execute(f"ALTER TABLE activities ADD COLUMN {col_name} {col_def}")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_activities_model ON activities(actual_model, requested_model)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_activities_dispatch ON activities(dispatch_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_findings_project ON findings(project_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_test_runs_project ON test_runs(project_id)")


def _migrate_v5(conn):
    """Allow NULL counts in test_runs and clear legacy synthetic exit-code counts."""
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(test_runs)").fetchall()}
    needs_rebuild = any(
        cols.get(c) is not None and int(cols[c][3]) != 0
        for c in ("passed", "failed", "errors", "skipped")
    )
    if needs_rebuild:
        conn.execute("CREATE TEMP TABLE _tmp_test_failures AS SELECT * FROM test_failures")
        conn.execute("DELETE FROM test_failures")
        conn.execute("CREATE TEMP TABLE _tmp_test_runs AS SELECT * FROM test_runs")
        conn.execute("DROP TABLE test_runs")
        conn.execute(
            """
            CREATE TABLE test_runs (
                test_run_id TEXT PRIMARY KEY,
                iteration_id TEXT REFERENCES iterations(iteration_id),
                project_id TEXT REFERENCES projects(project_id),
                command TEXT,
                execution_kind TEXT CHECK (execution_kind IN ('deterministic_exec','ai_test_authoring')),
                passed INTEGER,
                failed INTEGER,
                errors INTEGER,
                skipped INTEGER,
                duration_s REAL,
                exit_code INTEGER,
                quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
            )
            """
        )
        conn.execute(
            """
            INSERT INTO test_runs (
                test_run_id, iteration_id, project_id, command, execution_kind,
                passed, failed, errors, skipped, duration_s, exit_code, quality
            )
            SELECT
                test_run_id, iteration_id, project_id, command, execution_kind,
                passed, failed, errors, skipped, duration_s, exit_code, quality
            FROM _tmp_test_runs
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_test_runs_project ON test_runs(project_id)")
        conn.execute("INSERT INTO test_failures SELECT * FROM _tmp_test_failures")
        conn.execute("DROP TABLE _tmp_test_failures")
        conn.execute("DROP TABLE _tmp_test_runs")

    # Clear synthetic exit-code-derived counts on legacy state_test rows
    conn.execute(
        """
        UPDATE test_runs
        SET passed = NULL, failed = NULL, errors = NULL, skipped = NULL, quality = 'unavailable'
        WHERE test_run_id LIKE 'state_test:%'
          AND quality = 'reported'
          AND COALESCE(errors, 0) = 0
          AND COALESCE(skipped, 0) = 0
          AND (
              (passed = 1 AND failed = 0 AND exit_code = 0)
              OR (passed = 0 AND failed = 1 AND (exit_code IS NULL OR exit_code != 0))
          )
        """
    )


def _migrate_v6(conn):
    """Create test_run_parts table for per-assembly/per-summary-line test counts."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS test_run_parts (
            part_id TEXT PRIMARY KEY,
            test_run_id TEXT NOT NULL REFERENCES test_runs(test_run_id),
            part_index INTEGER NOT NULL,
            assembly TEXT NOT NULL,
            passed INTEGER,
            failed INTEGER,
            errors INTEGER,
            skipped INTEGER,
            total INTEGER,
            duration_s REAL,
            quality TEXT NOT NULL CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_test_run_parts_run ON test_run_parts(test_run_id)")


def _migrate_v7(conn):
    """Add snapshot_role/pair_key/iteration_num to quota_snapshots for canonical dispatch-pair consumption."""
    q_cols = {r[1] for r in conn.execute("PRAGMA table_info(quota_snapshots)").fetchall()}
    if "snapshot_role" not in q_cols:
        conn.execute(
            "ALTER TABLE quota_snapshots ADD COLUMN snapshot_role TEXT NOT NULL DEFAULT 'standalone' "
            "CHECK (snapshot_role IN ('before','after','standalone'))"
        )
    if "pair_key" not in q_cols:
        conn.execute("ALTER TABLE quota_snapshots ADD COLUMN pair_key TEXT")
    if "iteration_num" not in q_cols:
        conn.execute("ALTER TABLE quota_snapshots ADD COLUMN iteration_num INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_quota_snapshots_pair ON quota_snapshots(pair_key, pool)")
    # Force idempotent re-ingest of state.json files so before/after snapshot roles populate on upgraded DBs.
    conn.execute("DELETE FROM ingest_cursors WHERE source_kind = 'project_state'")


def _migrate_v8(conn):
    """Add role/recorded_utc/verified_ref to test_runs to separate final_verified from intermediate/developer runs."""
    t_cols = {r[1] for r in conn.execute("PRAGMA table_info(test_runs)").fetchall()}
    if "role" not in t_cols:
        conn.execute(
            "ALTER TABLE test_runs ADD COLUMN role TEXT NOT NULL DEFAULT 'supervisor_intermediate' "
            "CHECK (role IN ('developer_reported','supervisor_intermediate','final_verified'))"
        )
    if "recorded_utc" not in t_cols:
        conn.execute("ALTER TABLE test_runs ADD COLUMN recorded_utc TEXT")
    if "verified_ref" not in t_cols:
        conn.execute("ALTER TABLE test_runs ADD COLUMN verified_ref TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_test_runs_role ON test_runs(project_id, role)")
    # Force idempotent re-ingest of state.json/markdown so test run roles backfill on upgraded DBs.
    conn.execute("DELETE FROM ingest_cursors WHERE source_kind IN ('project_state', 'audit_log_md', 'tracker_md', 'dev_report_md')")


def _migrate_v9(conn):
    """Create model_decisions table and add decision_id link on dispatches and activities."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS model_decisions (
            decision_id TEXT PRIMARY KEY,
            utc TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            complexity TEXT,
            failures INTEGER NOT NULL DEFAULT 0,
            category TEXT,
            learned_from TEXT,
            start_index INTEGER,
            selected_model TEXT,
            selected_pool TEXT,
            selection_reason TEXT,
            outcome TEXT,
            resume_after_utc TEXT,
            candidates_json TEXT NOT NULL DEFAULT '[]',
            quota_snapshot_json TEXT NOT NULL DEFAULT '{}',
            quality TEXT NOT NULL DEFAULT 'measured' CHECK (quality IN ('measured','reported','imported','declared','estimated','unavailable'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_model_decisions_utc ON model_decisions(utc DESC)")
    d_cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
    if "decision_id" not in d_cols:
        conn.execute("ALTER TABLE dispatches ADD COLUMN decision_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dispatches_decision ON dispatches(decision_id)")
    a_cols = {r[1] for r in conn.execute("PRAGMA table_info(activities)").fetchall()}
    if "decision_id" not in a_cols:
        conn.execute("ALTER TABLE activities ADD COLUMN decision_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_activities_decision ON activities(decision_id)")
    # Force idempotent re-ingest of state.json so existing decision_id links populate on upgraded DBs.
    conn.execute("DELETE FROM ingest_cursors WHERE source_kind = 'project_state'")


MIGRATIONS = (
    (1, "initial telemetry schema", _migrate_v1),
    (2, "dispatch guarded/security flags, estimated guard end quality, ingest_errors", _migrate_v2),
    (3, "dispatch args_preview/dispatch_kind utility classification and quota weekly/5h reset_utc", _migrate_v3),
    (4, "model analytics, task classification, command hashes, findings/activities enrichment", _migrate_v4),
    (5, "nullable test_runs counts for unavailable test count records", _migrate_v5),
    (6, "per-assembly test_run_parts table", _migrate_v6),
    (7, "quota_snapshots snapshot_role/pair_key/iteration_num for canonical dispatch-pair consumption", _migrate_v7),
    (8, "test_runs role/recorded_utc/verified_ref for AUD-T-01 final_verified separation", _migrate_v8),
    (9, "model_decisions table and decision_id link on dispatches and activities", _migrate_v9),
)


def _ensure_version_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            applied_utc TEXT NOT NULL,
            description TEXT NOT NULL
        )
        """
    )


def get_schema_version(conn):
    """Return current highest applied schema version, or 0 if uninitialized."""
    _ensure_version_table(conn)
    row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_version").fetchone()
    return int(row["v"] if isinstance(row, sqlite3.Row) else row[0])


def migrate(conn, migrations=MIGRATIONS):
    """Apply pending forward migrations in order inside transactions."""
    _ensure_version_table(conn)
    cur_ver = get_schema_version(conn)
    applied = []
    for version, description, fn in sorted(migrations, key=lambda item: item[0]):
        if version <= cur_ver:
            continue
        with conn:
            fn(conn)
            conn.execute(
                "INSERT INTO schema_version (version, applied_utc, description) VALUES (?, ?, ?)",
                (version, _utc_now_iso(), description),
            )
        cur_ver = version
        applied.append(version)
    return cur_ver, applied


def connect(db_path, auto_migrate=True):
    """Open SQLite WAL connection with foreign_keys=ON and busy_timeout=5000."""
    db_abs = os.path.abspath(db_path)
    parent = os.path.dirname(db_abs)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_abs, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if auto_migrate:
        migrate(conn)
    return conn


def open_readonly(db_path):
    """Open an existing telemetry SQLite database strictly in read-only URI mode."""
    db_abs = os.path.abspath(db_path)
    uri = pathlib.Path(db_abs).as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn
