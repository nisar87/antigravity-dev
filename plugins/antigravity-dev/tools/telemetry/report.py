"""Read-only telemetry reporting (stdlib only, zero network, zero model calls)."""

import os
import sys

sys.dont_write_bytecode = True

from .redact import project_hash, redact_text
from .schema import connect, get_schema_version


def _query_claude_stats(conn, project_id=None):
    where = "WHERE project_id = ?" if project_id is not None else ""
    params = (project_id,) if project_id is not None else ()
    row = conn.execute(
        f"""
        SELECT
            COUNT(*) AS responses,
            COALESCE(SUM(input_tokens), 0) AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
            COALESCE(SUM(cache_write_5m_tokens), 0) AS cache_write_5m_tokens,
            COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h_tokens,
            COALESCE(SUM(tool_use_count), 0) AS tool_use_count
        FROM claude_responses
        {where}
        """,
        params,
    ).fetchone()
    responses = int(row["responses"])
    return {
        "responses": responses,
        "input_tokens": int(row["input_tokens"]),
        "output_tokens": int(row["output_tokens"]),
        "thinking_tokens": int(row["thinking_tokens"]),
        "cache_read_tokens": int(row["cache_read_tokens"]),
        "cache_write_tokens": int(row["cache_write_tokens"]),
        "cache_write_5m_tokens": int(row["cache_write_5m_tokens"]),
        "cache_write_1h_tokens": int(row["cache_write_1h_tokens"]),
        "tool_use_count": int(row["tool_use_count"]),
        "quality": "measured" if responses > 0 else "unavailable",
    }


def project_display_map(conn):
    """Return {project_id: disambiguated_display_name} using short path-hash suffix on duplicate names."""
    rows = conn.execute("SELECT project_id, name FROM projects ORDER BY name, project_id").fetchall()
    counts = {}
    for r in rows:
        nm = r["name"]
        counts[nm] = counts.get(nm, 0) + 1
    out = {}
    for r in rows:
        nm = r["name"]
        pid = r["project_id"]
        out[pid] = f"{nm} ({pid[:6]})" if counts.get(nm, 0) > 1 else nm
    return out


def _query_agy_stats(conn, project_id=None):
    if project_id is not None:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS runs_with_usage,
                COALESCE(SUM(u.input_tokens), 0) AS input_tokens,
                COALESCE(SUM(u.output_tokens), 0) AS output_tokens,
                COALESCE(SUM(u.thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(u.cache_read_tokens), 0) AS cache_read_tokens,
                COALESCE(SUM(u.reported_total_tokens), 0) AS reported_total_tokens,
                COALESCE(SUM(u.computed_total_tokens), 0) AS computed_total_tokens,
                COALESCE(SUM(u.total_mismatch), 0) AS total_mismatch_count
            FROM agy_usage u
            JOIN dispatches d ON d.dispatch_id = u.dispatch_id
            WHERE d.project_id = ? AND COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
            """,
            (project_id,),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS runs_with_usage,
                COALESCE(SUM(u.input_tokens), 0) AS input_tokens,
                COALESCE(SUM(u.output_tokens), 0) AS output_tokens,
                COALESCE(SUM(u.thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(u.cache_read_tokens), 0) AS cache_read_tokens,
                COALESCE(SUM(u.reported_total_tokens), 0) AS reported_total_tokens,
                COALESCE(SUM(u.computed_total_tokens), 0) AS computed_total_tokens,
                COALESCE(SUM(u.total_mismatch), 0) AS total_mismatch_count
            FROM agy_usage u
            JOIN dispatches d ON d.dispatch_id = u.dispatch_id
            WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
            """
        ).fetchone()
    runs = int(row["runs_with_usage"])
    return {
        "runs_with_usage": runs,
        "input_tokens": int(row["input_tokens"]),
        "output_tokens": int(row["output_tokens"]),
        "thinking_tokens": int(row["thinking_tokens"]),
        "cache_read_tokens": int(row["cache_read_tokens"]),
        "reported_total_tokens": int(row["reported_total_tokens"]),
        "computed_total_tokens": int(row["computed_total_tokens"]),
        "total_mismatch_count": int(row["total_mismatch_count"]),
        "quality": "reported" if runs > 0 else "unavailable",
    }


def _query_dispatches(conn, project_id=None):
    where = "WHERE COALESCE(dispatch_kind, 'dispatch') = 'dispatch'" + (" AND project_id = ?" if project_id is not None else "")
    params = (project_id,) if project_id is not None else ()
    rows = conn.execute(
        f"""
        SELECT
            COALESCE(guard_state, 'wrapper_only') AS gstate,
            COALESCE(authoritative_status, 'unverified') AS astatus,
            COUNT(*) AS cnt,
            COALESCE(SUM(disagreement_flag), 0) AS disagreements,
            COALESCE(SUM(security_flag), 0) AS security_flags,
            SUM(CASE WHEN guarded = 0 THEN 1 ELSE 0 END) AS unguarded_cnt,
            SUM(CASE WHEN guarded = 1 THEN 1 ELSE 0 END) AS guarded_cnt,
            SUM(CASE WHEN guard_quality = 'measured' THEN 1 ELSE 0 END) AS measured_cnt
        FROM dispatches
        {where}
        GROUP BY COALESCE(guard_state, 'wrapper_only'), COALESCE(authoritative_status, 'unverified')
        ORDER BY gstate, astatus
        """,
        params,
    ).fetchall()
    util_where = "WHERE dispatch_kind = 'utility'" + (" AND project_id = ?" if project_id is not None else "")
    utility_cnt = int(conn.execute(f"SELECT COUNT(*) FROM dispatches {util_where}", params).fetchone()[0])
    by_state = {}
    by_authoritative = {}
    total = 0
    disagreements = 0
    security_flags = 0
    unguarded_cnt = 0
    guarded_cnt = 0
    measured_cnt = 0
    for r in rows:
        cnt = int(r["cnt"])
        by_state[r["gstate"]] = by_state.get(r["gstate"], 0) + cnt
        by_authoritative[r["astatus"]] = by_authoritative.get(r["astatus"], 0) + cnt
        total += cnt
        disagreements += int(r["disagreements"])
        security_flags += int(r["security_flags"] or 0)
        unguarded_cnt += int(r["unguarded_cnt"] or 0)
        guarded_cnt += int(r["guarded_cnt"] or 0)
        measured_cnt += int(r["measured_cnt"] or 0)
    if total == 0:
        quality = "unavailable"
    elif measured_cnt > 0:
        quality = "measured"
    else:
        quality = "reported"
    return {
        "total": total,
        "by_guard_state": by_state,
        "by_authoritative_status": by_authoritative,
        "disagreements": disagreements,
        "security_flags": security_flags,
        "guarded": guarded_cnt,
        "unguarded": unguarded_cnt,
        "utility_calls": utility_cnt,
        "quality": quality,
    }


def _query_quota_latest(conn):
    total_rows = int(conn.execute("SELECT COUNT(*) FROM quota_snapshots").fetchone()[0])
    rows = conn.execute(
        """
        SELECT q.pool, q.captured_utc, q.weekly_remaining, q.h5_remaining,
               q.reset_utc, q.weekly_reset_utc, q.h5_reset_utc,
               q.blocked, q.source_kind, q.quality
        FROM quota_snapshots q
        JOIN (
            SELECT pool, MAX(captured_utc) AS max_ts
            FROM quota_snapshots
            GROUP BY pool
        ) latest
          ON q.pool = latest.pool AND q.captured_utc = latest.max_ts
        ORDER BY q.pool, q.rowid DESC
        """
    ).fetchall()
    seen_pools = set()
    items = []
    for r in rows:
        pool = r["pool"]
        if pool in seen_pools:
            continue
        seen_pools.add(pool)
        w_reset = r["weekly_reset_utc"] or r["reset_utc"]
        h5_reset = r["h5_reset_utc"] or r["reset_utc"]
        eff_reset = r["reset_utc"] or h5_reset or w_reset
        items.append({
            "pool": pool,
            "captured_utc": r["captured_utc"],
            "weekly_remaining": r["weekly_remaining"],
            "h5_remaining": r["h5_remaining"],
            "reset_utc": eff_reset,
            "weekly_reset_utc": w_reset,
            "h5_reset_utc": h5_reset,
            "blocked": bool(r["blocked"]),
            "source_kind": r["source_kind"],
            "quality": r["quality"],
        })
    q = "measured" if any(x["quality"] == "measured" for x in items) else ("reported" if items else "unavailable")
    return {
        "snapshots_total": total_rows,
        "latest": items,
        "quality": q,
    }


def build_report_from_conn(conn, db_path, project_filter=None):
    """Build per-project and global telemetry summary from an existing SQLite connection."""
    abs_db = os.path.abspath(db_path)
    schema_ver = get_schema_version(conn)
    global_claude = _query_claude_stats(conn)
    global_agy = _query_agy_stats(conn)
    global_dispatches = _query_dispatches(conn)
    quota = _query_quota_latest(conn)
    act_global = int(conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0])
    err_global = int(conn.execute("SELECT COUNT(*) FROM ingest_errors").fetchone()[0])

    disp_names = project_display_map(conn)
    if project_filter:
        pid = project_hash(project_filter)
        proj_rows = conn.execute(
            "SELECT * FROM projects WHERE project_id = ? ORDER BY name, project_id",
            (pid,),
        ).fetchall()
    else:
        proj_rows = conn.execute("SELECT * FROM projects ORDER BY name, project_id").fetchall()

    projects = []
    for prow in proj_rows:
        pid = prow["project_id"]
        act_cnt = int(
            conn.execute("SELECT COUNT(*) FROM activities WHERE project_id = ?", (pid,)).fetchone()[0]
        )
        sess_cnt = int(
            conn.execute("SELECT COUNT(*) FROM sessions WHERE project_id = ?", (pid,)).fetchone()[0]
        )
        test_cnt = int(
            conn.execute("SELECT COUNT(*) FROM test_runs WHERE project_id = ?", (pid,)).fetchone()[0]
        )
        find_cnt = int(
            conn.execute("SELECT COUNT(*) FROM findings WHERE project_id = ?", (pid,)).fetchone()[0]
        )
        intv_cnt = int(
            conn.execute("SELECT COUNT(*) FROM interventions WHERE project_id = ?", (pid,)).fetchone()[0]
        )
        c_stats = _query_claude_stats(conn, project_id=pid)
        a_stats = _query_agy_stats(conn, project_id=pid)
        d_stats = _query_dispatches(conn, project_id=pid)
        has_data = bool(
            c_stats["responses"] > 0
            or a_stats["runs_with_usage"] > 0
            or d_stats["total"] > 0
            or act_cnt > 0
            or sess_cnt > 0
            or test_cnt > 0
            or find_cnt > 0
            or intv_cnt > 0
        )
        projects.append({
            "project_id": pid,
            "name": prow["name"],
            "display_name": disp_names.get(pid, prow["name"]),
            "path_hash": prow["path_hash"],
            "redacted_path": prow["redacted_path"],
            "quality": prow["quality"],
            "has_data": has_data,
            "claude": c_stats,
            "agy": a_stats,
            "dispatches": d_stats,
            "activities_count": act_cnt,
        })

    return {
        "ok": True,
        "db_path": redact_text(abs_db),
        "schema_version": schema_ver,
        "global": {
            "claude": global_claude,
            "agy": global_agy,
            "dispatches": global_dispatches,
            "quota": quota,
            "activities_count": act_global,
            "ingest_errors_count": err_global,
        },
        "projects": projects,
    }, 0


def build_report(db_path, project_filter=None):
    """Build per-project and global telemetry summary from SQLite."""
    abs_db = os.path.abspath(db_path)
    if not os.path.isfile(abs_db):
        return {
            "ok": False,
            "error": "telemetry database not found; run agyctl telemetry ingest first",
            "db_path": redact_text(abs_db),
        }, 2

    conn = connect(abs_db, auto_migrate=True)
    try:
        return build_report_from_conn(conn, abs_db, project_filter=project_filter)
    finally:
        conn.close()


def _fmt_claude(c):
    return (
        f"responses={c['responses']} input={c['input_tokens']} output={c['output_tokens']} "
        f"(thinking={c['thinking_tokens']} separate) cache_read={c['cache_read_tokens']} "
        f"cache_write={c['cache_write_tokens']} (5m={c['cache_write_5m_tokens']}, 1h={c['cache_write_1h_tokens']}) "
        f"tool_calls={c['tool_use_count']} [quality={c['quality']}]"
    )


def _fmt_agy(a):
    return (
        f"runs={a['runs_with_usage']} input={a['input_tokens']} output={a['output_tokens']} "
        f"(thinking={a['thinking_tokens']} separate) cache_read={a['cache_read_tokens']} "
        f"computed_total={a['computed_total_tokens']} reported_total={a['reported_total_tokens']} "
        f"mismatches={a['total_mismatch_count']} [quality={a['quality']}]"
    )


def _fmt_dispatches(d):
    states = ", ".join(f"{k}={v}" for k, v in sorted(d["by_guard_state"].items())) or "none"
    return (
        f"total={d['total']} by_guard_state=({states}) "
        f"disagreements={d['disagreements']} [quality={d['quality']}]"
    )


def format_report_text(rep):
    """Format telemetry report dict into human-readable lines with quality labels."""
    if not rep.get("ok"):
        return f"error: {rep.get('error') or 'report failed'}"
    g = rep["global"]
    lines = [
        f"Telemetry Report (db: {rep['db_path']}, schema: v{rep['schema_version']})",
        "Global:",
        f"  Claude: {_fmt_claude(g['claude'])}",
        f"  agy: {_fmt_agy(g['agy'])}",
        f"  Dispatches: {_fmt_dispatches(g['dispatches'])}",
        f"  Activities: {g['activities_count']}",
        f"  Quota latest (account-wide, snapshots={g['quota']['snapshots_total']}) [quality={g['quota']['quality']}]:",
    ]
    if g["quota"]["latest"]:
        for q in g["quota"]["latest"]:
            w_str = f"{q['weekly_remaining']:.3f}" if isinstance(q["weekly_remaining"], (int, float)) else "-"
            h_str = f"{q['h5_remaining']:.3f}" if isinstance(q["h5_remaining"], (int, float)) else "-"
            lines.append(
                f"    - {q['pool']}: weekly={w_str} 5h={h_str} blocked={q['blocked']} "
                f"captured={q['captured_utc']} reset={q['reset_utc'] or '-'} [quality={q['quality']}]"
            )
    else:
        lines.append("    - none [quality=unavailable]")

    lines.append(f"Projects ({len(rep['projects'])}):")
    if not rep["projects"]:
        lines.append("  (none)")
    for p in rep["projects"]:
        dname = p.get("display_name") or p["name"]
        lines.append(f"  {dname} ({p['path_hash']}, {p['redacted_path']}) [quality={p['quality']}]:")
        lines.append(f"    Claude: {_fmt_claude(p['claude'])}")
        lines.append(f"    agy: {_fmt_agy(p['agy'])}")
        lines.append(f"    Dispatches: {_fmt_dispatches(p['dispatches'])}")
        lines.append(f"    Activities: {p['activities_count']}")
    return "\n".join(lines)
