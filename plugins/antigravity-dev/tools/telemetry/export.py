"""Deterministic, zero-AI telemetry report rendering and hashed evidence export (stdlib only)."""

import csv
import datetime
import hashlib
import html
import io
import json
import os
import re
import sys
import zipfile

sys.dont_write_bytecode = True

from .redact import project_hash, redact_text
from .report import QUOTA_CAVEAT, compute_quota_consumption, project_display_map, summarize_quota_consumption
from .schema import connect, get_schema_version

VALID_PERIODS = ("day", "week", "month", "all")
VALID_FORMATS = ("md", "html", "csv", "json")
_FIXED_ZIP_DT = (2026, 1, 1, 0, 0, 0)
_TEXT_MEDIA_PREFIXES = ("text/",)
_TEXT_MEDIA_EXACT = frozenset({"application/json", "application/x-ndjson"})
_TEXT_EXTENSIONS = frozenset({".txt", ".json", ".jsonl", ".md", ".csv", ".log"})


def _parse_utc_dt(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime.datetime):
        dt = val
        if dt.tzinfo is None:
            return dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    if isinstance(val, (int, float)):
        try:
            return datetime.datetime.fromtimestamp(float(val), datetime.timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            else:
                dt = dt.astimezone(datetime.timezone.utc)
            return dt
        except ValueError:
            return None
    return None


def _fmt_iso(dt):
    if dt is None:
        return None
    return dt.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def compute_period_bounds(period="all", now_utc=None):
    """Return (start_dt, end_dt, ref_dt) in UTC for day|week|month|all."""
    p = (period or "all").strip().lower()
    if p not in VALID_PERIODS:
        raise ValueError(f"invalid period: {period!r}")
    ref_dt = _parse_utc_dt(now_utc) if now_utc is not None else datetime.datetime.now(datetime.timezone.utc)
    if ref_dt is None:
        raise ValueError(f"invalid UTC timestamp: {now_utc!r}")

    day_start = ref_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if p == "day":
        return day_start, day_start + datetime.timedelta(days=1), ref_dt
    if p == "week":
        week_start = day_start - datetime.timedelta(days=day_start.weekday())
        return week_start, week_start + datetime.timedelta(days=7), ref_dt
    if p == "month":
        month_start = day_start.replace(day=1)
        if month_start.month == 12:
            month_end = month_start.replace(year=month_start.year + 1, month=1)
        else:
            month_end = month_start.replace(month=month_start.month + 1)
        return month_start, month_end, ref_dt
    return None, None, ref_dt


def resolve_project_id(conn, project_arg):
    """Resolve 'all', None, project_id, or project path to a canonical project_id (or None for all)."""
    if project_arg is None:
        return None
    raw = str(project_arg).strip()
    if not raw or raw.lower() == "all":
        return None
    row = conn.execute("SELECT project_id FROM projects WHERE project_id = ?", (raw,)).fetchone()
    if row is not None:
        return row["project_id"]
    ph = project_hash(raw)
    row2 = conn.execute("SELECT project_id FROM projects WHERE project_id = ?", (ph,)).fetchone()
    if row2 is not None:
        return row2["project_id"]
    return ph


def _in_period(ts_str, start_dt, end_dt):
    if start_dt is None and end_dt is None:
        return True
    dt = _parse_utc_dt(ts_str)
    if dt is None:
        return False
    if start_dt is not None and dt < start_dt:
        return False
    if end_dt is not None and dt >= end_dt:
        return False
    return True


def _date_key(ts_str):
    dt = _parse_utc_dt(ts_str)
    return dt.strftime("%Y-%m-%d") if dt is not None else "unknown"


def _max_db_timestamp(conn):
    candidates = []
    queries = (
        "SELECT MAX(timestamp_utc) AS ts FROM claude_responses",
        "SELECT MAX(COALESCE(guard_started_utc, wrapper_started_utc)) AS ts FROM dispatches",
        "SELECT MAX(captured_utc) AS ts FROM quota_snapshots",
        "SELECT MAX(recorded_utc) AS ts FROM ingest_errors",
        "SELECT MAX(started_utc) AS ts FROM sessions",
    )
    for sql in queries:
        row = conn.execute(sql).fetchone()
        if row and row["ts"]:
            dt = _parse_utc_dt(row["ts"])
            if dt is not None:
                candidates.append(dt)
    return max(candidates) if candidates else datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)


def _compute_quota_consumption(conn, disp_names, start_dt, end_dt, project_id=None):
    return compute_quota_consumption(conn, disp_names, start_dt=start_dt, end_dt=end_dt, project_id=project_id)


def build_period_report(conn, db_path, period="all", project_id=None, now_utc=None, deterministic=False):
    """Build deterministic, redacted structured report for a UTC period and optional project_id."""
    p_norm = (period or "all").strip().lower()
    if p_norm not in VALID_PERIODS:
        raise ValueError(f"invalid period: {period!r}")

    if deterministic and now_utc is None:
        anchor_dt = _max_db_timestamp(conn)
    else:
        anchor_dt = _parse_utc_dt(now_utc) if now_utc is not None else datetime.datetime.now(datetime.timezone.utc)

    start_dt, end_dt, ref_dt = compute_period_bounds(p_norm, now_utc=anchor_dt)
    disp_names = project_display_map(conn)

    if project_id is not None:
        proj_rows = conn.execute(
            "SELECT * FROM projects WHERE project_id = ? ORDER BY name, project_id",
            (project_id,),
        ).fetchall()
    else:
        proj_rows = conn.execute("SELECT * FROM projects ORDER BY name, project_id").fetchall()

    # Load and period-filter Claude responses
    c_sql = "SELECT * FROM claude_responses" + (" WHERE project_id = ?" if project_id is not None else "")
    c_params = (project_id,) if project_id is not None else ()
    c_rows = [r for r in conn.execute(c_sql, c_params).fetchall() if _in_period(r["timestamp_utc"], start_dt, end_dt)]

    # Load and period-filter Dispatches + agy_usage
    d_sql = (
        "SELECT d.*, u.input_tokens AS a_in, u.output_tokens AS a_out, u.thinking_tokens AS a_think, "
        "u.cache_read_tokens AS a_cache_read, u.reported_total_tokens AS a_rep_tot, "
        "u.computed_total_tokens AS a_comp_tot, u.total_mismatch AS a_mismatch, u.quality AS a_qual "
        "FROM dispatches d LEFT JOIN agy_usage u ON u.dispatch_id = d.dispatch_id"
        + (" WHERE d.project_id = ?" if project_id is not None else "")
    )
    all_d_rows = conn.execute(d_sql, c_params).fetchall()
    d_rows_period = [
        r for r in all_d_rows
        if _in_period(r["guard_started_utc"] or r["wrapper_started_utc"], start_dt, end_dt)
    ]

    # Separate real dispatches vs utility calls
    real_disps = [r for r in d_rows_period if (r["dispatch_kind"] or "dispatch") == "dispatch"]
    util_disps = [r for r in d_rows_period if (r["dispatch_kind"] or "dispatch") == "utility"]

    # Totals: Claude
    claude_tot = {
        "responses": len(c_rows),
        "input_tokens": sum(int(r["input_tokens"] or 0) for r in c_rows),
        "output_tokens": sum(int(r["output_tokens"] or 0) for r in c_rows),
        "thinking_tokens": sum(int(r["thinking_tokens"] or 0) for r in c_rows),
        "cache_read_tokens": sum(int(r["cache_read_tokens"] or 0) for r in c_rows),
        "cache_write_tokens": sum(int(r["cache_write_tokens"] or 0) for r in c_rows),
        "cache_write_5m_tokens": sum(int(r["cache_write_5m_tokens"] or 0) for r in c_rows),
        "cache_write_1h_tokens": sum(int(r["cache_write_1h_tokens"] or 0) for r in c_rows),
        "tool_use_count": sum(int(r["tool_use_count"] or 0) for r in c_rows),
        "quality": "measured" if c_rows else "unavailable",
    }

    # Totals: agy (excluding utility calls)
    agy_rows = [r for r in real_disps if r["a_comp_tot"] is not None]
    agy_tot = {
        "runs_with_usage": len(agy_rows),
        "input_tokens": sum(int(r["a_in"] or 0) for r in agy_rows),
        "output_tokens": sum(int(r["a_out"] or 0) for r in agy_rows),
        "thinking_tokens": sum(int(r["a_think"] or 0) for r in agy_rows),
        "cache_read_tokens": sum(int(r["a_cache_read"] or 0) for r in agy_rows),
        "cache_write_tokens": None,
        "cache_write_quality": "unavailable",
        "reported_total_tokens": sum(int(r["a_rep_tot"] or 0) for r in agy_rows),
        "computed_total_tokens": sum(int(r["a_comp_tot"] or 0) for r in agy_rows),
        "total_mismatch_count": sum(int(r["a_mismatch"] or 0) for r in agy_rows),
        "quality": "reported" if agy_rows else "unavailable",
    }

    # Totals: dispatches by status
    by_auth = {}
    by_guard = {}
    guarded_cnt = 0
    unguarded_cnt = 0
    unknown_guarded_cnt = 0
    disagreements = 0
    security_flags = 0
    measured_d = 0
    for r in real_disps:
        st = r["authoritative_status"] or "unverified"
        gs = r["guard_state"] or "wrapper_only"
        by_auth[st] = by_auth.get(st, 0) + 1
        by_guard[gs] = by_guard.get(gs, 0) + 1
        if r["guarded"] == 1:
            guarded_cnt += 1
        elif r["guarded"] == 0:
            unguarded_cnt += 1
        else:
            unknown_guarded_cnt += 1
        disagreements += int(r["disagreement_flag"] or 0)
        security_flags += int(r["security_flag"] or 0)
        if r["guard_quality"] == "measured":
            measured_d += 1

    disp_quality = "unavailable" if not real_disps else ("measured" if measured_d > 0 else "reported")
    disp_tot = {
        "total": len(real_disps),
        "guarded": guarded_cnt,
        "unguarded": unguarded_cnt,
        "unknown_guarded": unknown_guarded_cnt,
        "disagreements": disagreements,
        "security_flags": security_flags,
        "utility_calls": len(util_disps),
        "by_authoritative_status": {k: by_auth[k] for k in sorted(by_auth)},
        "by_guard_state": {k: by_guard[k] for k in sorted(by_guard)},
        "quality": disp_quality,
    }

    # Quota consumption between snapshots (canonical max(0, before - after) per dispatch)
    quota_consumption, q_snaps_by_pool = compute_quota_consumption(
        conn, disp_names, start_dt=start_dt, end_dt=end_dt, project_id=project_id, return_snaps=True
    )
    quota_consumption_totals = summarize_quota_consumption(quota_consumption, q_snaps_by_pool)

    # Test results by role (final_verified vs supervisor_intermediate vs developer_reported)
    tr_cols = {r[1] for r in conn.execute("PRAGMA table_info(test_runs)").fetchall()}
    tr_role_sel = "t.role, t.recorded_utc, t.verified_ref," if "role" in tr_cols else "'supervisor_intermediate' AS role, NULL AS recorded_utc, NULL AS verified_ref,"
    tr_sql = (
        f"SELECT t.test_run_id, t.project_id, t.iteration_id, t.command, t.passed, t.failed, t.errors, t.skipped, "
        f"t.duration_s, t.exit_code, {tr_role_sel} t.quality, i.iter_num "
        "FROM test_runs t LEFT JOIN iterations i ON i.iteration_id = t.iteration_id"
        + (" WHERE t.project_id = ?" if project_id is not None else "")
        + " ORDER BY COALESCE(t.project_id, ''), COALESCE(i.iter_num, 0) ASC, COALESCE(t.recorded_utc, '') ASC, t.test_run_id ASC"
    )
    all_tr_rows = conn.execute(tr_sql, c_params).fetchall()
    tr_rows_period = [
        r for r in all_tr_rows
        if (start_dt is None and end_dt is None) or not r["recorded_utc"] or _in_period(r["recorded_utc"], start_dt, end_dt)
    ]
    test_runs_by_role = {"final_verified": [], "supervisor_intermediate": [], "developer_reported": []}
    for r in tr_rows_period:
        role_v = r["role"] if r["role"] in test_runs_by_role else "supervisor_intermediate"
        pid = r["project_id"]
        test_runs_by_role[role_v].append({
            "test_run_id": r["test_run_id"],
            "project_id": pid,
            "project_name": redact_text(disp_names.get(pid, pid or "global")),
            "iter_num": r["iter_num"],
            "command": redact_text(r["command"] or "-"),
            "role": role_v,
            "recorded_utc": r["recorded_utc"],
            "verified_ref": r["verified_ref"],
            "passed": r["passed"],
            "failed": r["failed"],
            "errors": r["errors"],
            "skipped": r["skipped"],
            "duration_s": r["duration_s"],
            "exit_code": r["exit_code"],
            "quality": r["quality"],
        })

    test_summary_per_project = []
    for pr in proj_rows:
        pid = pr["project_id"]
        pname = redact_text(disp_names.get(pid, pr["name"]))
        f_list = [x for x in test_runs_by_role["final_verified"] if x["project_id"] == pid]
        i_list = [x for x in test_runs_by_role["supervisor_intermediate"] if x["project_id"] == pid]
        d_list = [x for x in test_runs_by_role["developer_reported"] if x["project_id"] == pid]
        if f_list or i_list or d_list:
            fv = f_list[-1] if f_list else None
            test_summary_per_project.append({
                "project_id": pid,
                "project_name": pname,
                "has_final_verified": fv is not None,
                "final_verified": fv,
                "final_message": None if fv is not None else "No final verified test result recorded",
                "supervisor_intermediate_count": len(i_list),
                "developer_reported_count": len(d_list),
            })

    # Per-project table
    per_project = []
    for pr in proj_rows:
        pid = pr["project_id"]
        pc = [r for r in c_rows if r["project_id"] == pid]
        pd = [r for r in real_disps if r["project_id"] == pid]
        pa = [r for r in pd if r["a_comp_tot"] is not None]
        p_guarded = sum(1 for r in pd if r["guarded"] == 1)
        p_unguarded = sum(1 for r in pd if r["guarded"] == 0)
        p_disagree = sum(int(r["disagreement_flag"] or 0) for r in pd)
        p_sec = sum(int(r["security_flag"] or 0) for r in pd)
        has_measured = bool(pc) or any(r["guard_quality"] == "measured" for r in pd)
        has_reported = bool(pa) or bool(pd)
        pq = "measured" if has_measured else ("reported" if has_reported else pr["quality"])
        per_project.append({
            "project_id": pid,
            "name": redact_text(pr["name"]),
            "display_name": redact_text(disp_names.get(pid, pr["name"])),
            "redacted_path": redact_text(pr["redacted_path"]),
            "primary_language": pr["primary_language"] or "unavailable",
            "claude_responses": len(pc),
            "claude_input_tokens": sum(int(r["input_tokens"] or 0) for r in pc),
            "claude_output_tokens": sum(int(r["output_tokens"] or 0) for r in pc),
            "claude_thinking_tokens": sum(int(r["thinking_tokens"] or 0) for r in pc),
            "claude_cache_read_tokens": sum(int(r["cache_read_tokens"] or 0) for r in pc),
            "claude_cache_write_tokens": sum(int(r["cache_write_tokens"] or 0) for r in pc),
            "agy_runs": len(pa),
            "agy_input_tokens": sum(int(r["a_in"] or 0) for r in pa),
            "agy_output_tokens": sum(int(r["a_out"] or 0) for r in pa),
            "agy_thinking_tokens": sum(int(r["a_think"] or 0) for r in pa),
            "agy_cache_read_tokens": sum(int(r["a_cache_read"] or 0) for r in pa),
            "dispatches_total": len(pd),
            "guarded": p_guarded,
            "unguarded": p_unguarded,
            "disagreements": p_disagree,
            "security_flags": p_sec,
            "final_verified_tests": sum(1 for x in test_runs_by_role["final_verified"] if x["project_id"] == pid),
            "intermediate_tests": sum(1 for x in test_runs_by_role["supervisor_intermediate"] if x["project_id"] == pid),
            "developer_reported_tests": sum(1 for x in test_runs_by_role["developer_reported"] if x["project_id"] == pid),
            "quality": pq,
        })

    # Per-model table
    per_model = []
    c_by_m = {}
    for r in c_rows:
        m = redact_text(r["model"] or "unknown")
        c_by_m.setdefault(m, []).append(r)
    for m in sorted(c_by_m):
        rows = c_by_m[m]
        per_model.append({
            "source": "claude",
            "model": m,
            "count": len(rows),
            "dispatches": None,
            "input_tokens": sum(int(r["input_tokens"] or 0) for r in rows),
            "output_tokens": sum(int(r["output_tokens"] or 0) for r in rows),
            "thinking_tokens": sum(int(r["thinking_tokens"] or 0) for r in rows),
            "cache_read_tokens": sum(int(r["cache_read_tokens"] or 0) for r in rows),
            "cache_write_tokens": sum(int(r["cache_write_tokens"] or 0) for r in rows),
            "avg_guard_duration_s": None,
            "quality": "measured",
        })

    a_by_m = {}
    for r in real_disps:
        m = redact_text(r["actual_model"] or r["requested_model"] or "unknown")
        a_by_m.setdefault(m, []).append(r)
    for m in sorted(a_by_m):
        rows = a_by_m[m]
        u_rows = [r for r in rows if r["a_comp_tot"] is not None]
        durs = [float(r["guard_duration_s"]) for r in rows if r["guard_duration_s"] is not None]
        per_model.append({
            "source": "agy",
            "model": m,
            "count": len(u_rows),
            "dispatches": len(rows),
            "input_tokens": sum(int(r["a_in"] or 0) for r in u_rows),
            "output_tokens": sum(int(r["a_out"] or 0) for r in u_rows),
            "thinking_tokens": sum(int(r["a_think"] or 0) for r in u_rows),
            "cache_read_tokens": sum(int(r["a_cache_read"] or 0) for r in u_rows),
            "cache_write_tokens": None,
            "avg_guard_duration_s": round(sum(durs) / len(durs), 3) if durs else None,
            "quality": "reported" if u_rows else ("measured" if any(r["guard_quality"] == "measured" for r in rows) else "declared"),
        })

    # Daily trend table (UTC dates)
    daily_map = {}

    def _day_bucket(dkey):
        return daily_map.setdefault(dkey, {
            "date_utc": dkey,
            "claude_responses": 0,
            "claude_output_tokens": 0,
            "claude_cache_read_tokens": 0,
            "agy_runs": 0,
            "agy_output_tokens": 0,
            "dispatches_total": 0,
            "guarded": 0,
            "unguarded": 0,
            "disagreements": 0,
            "has_measured": False,
            "has_reported": False,
        })

    for r in c_rows:
        b = _day_bucket(_date_key(r["timestamp_utc"]))
        b["claude_responses"] += 1
        b["claude_output_tokens"] += int(r["output_tokens"] or 0)
        b["claude_cache_read_tokens"] += int(r["cache_read_tokens"] or 0)
        b["has_measured"] = True

    for r in real_disps:
        b = _day_bucket(_date_key(r["guard_started_utc"] or r["wrapper_started_utc"]))
        b["dispatches_total"] += 1
        if r["guarded"] == 1:
            b["guarded"] += 1
        elif r["guarded"] == 0:
            b["unguarded"] += 1
        b["disagreements"] += int(r["disagreement_flag"] or 0)
        if r["guard_quality"] == "measured":
            b["has_measured"] = True
        else:
            b["has_reported"] = True
        if r["a_comp_tot"] is not None:
            b["agy_runs"] += 1
            b["agy_output_tokens"] += int(r["a_out"] or 0)
            b["has_reported"] = True

    daily_trend = []
    for dkey in sorted(daily_map):
        b = daily_map[dkey]
        q = "measured" if b["has_measured"] else ("reported" if b["has_reported"] else "unavailable")
        daily_trend.append({
            "date_utc": b["date_utc"],
            "claude_responses": b["claude_responses"],
            "claude_output_tokens": b["claude_output_tokens"],
            "claude_cache_read_tokens": b["claude_cache_read_tokens"],
            "agy_runs": b["agy_runs"],
            "agy_output_tokens": b["agy_output_tokens"],
            "dispatches_total": b["dispatches_total"],
            "guarded": b["guarded"],
            "unguarded": b["unguarded"],
            "disagreements": b["disagreements"],
            "quality": q,
        })

    # Data-quality summary
    q_snaps_period = [
        r for r in conn.execute("SELECT quality, captured_utc FROM quota_snapshots").fetchall()
        if _in_period(r["captured_utc"], start_dt, end_dt)
    ]
    ingest_errs_period = [
        r for r in conn.execute("SELECT quality, recorded_utc FROM ingest_errors").fetchall()
        if _in_period(r["recorded_utc"], start_dt, end_dt)
    ]

    def _q_counts(rows, col="quality"):
        counts = {"measured": 0, "reported": 0, "imported": 0, "declared": 0, "estimated": 0, "unavailable": 0}
        for r in rows:
            qv = r[col] if col in r.keys() and r[col] in counts else "unavailable"
            counts[qv] += 1
        return counts

    dq_rows = [
        {"entity": "claude_responses", "total": len(c_rows), **_q_counts(c_rows)},
        {"entity": "dispatches", "total": len(real_disps), **_q_counts(real_disps)},
        {"entity": "guard_ended_timestamps", "total": len(real_disps), **_q_counts(real_disps, "guard_ended_quality")},
        {"entity": "agy_usage", "total": len(agy_rows), **_q_counts(agy_rows, "a_qual")},
        {"entity": "quota_snapshots", "total": len(q_snaps_period), **_q_counts(q_snaps_period)},
        {"entity": "ingest_errors", "total": len(ingest_errs_period), **_q_counts(ingest_errs_period)},
    ]

    proj_scope_label = "all"
    if project_id is not None:
        proj_scope_label = redact_text(disp_names.get(project_id, project_id))

    return {
        "ok": True,
        "schema_version": get_schema_version(conn),
        "db_path": redact_text(os.path.abspath(db_path)),
        "generated_utc": _fmt_iso(ref_dt),
        "period": p_norm,
        "period_start_utc": _fmt_iso(start_dt),
        "period_end_utc": _fmt_iso(end_dt),
        "project_id": project_id,
        "project_scope": proj_scope_label,
        "totals": {
            "claude": claude_tot,
            "agy": agy_tot,
            "dispatches": disp_tot,
            "quota_consumption": quota_consumption,
            "quota_consumption_totals": quota_consumption_totals,
            "quota_caveat": QUOTA_CAVEAT,
        },
        "per_project": per_project,
        "per_model": per_model,
        "daily_trend": daily_trend,
        "test_results": {
            "per_project": test_summary_per_project,
            "final_verified": test_runs_by_role["final_verified"],
            "supervisor_intermediate": test_runs_by_role["supervisor_intermediate"],
            "developer_reported": test_runs_by_role["developer_reported"],
            "no_final_verified_message": "No final verified test result recorded",
        },
        "data_quality_summary": dq_rows,
    }


def _fmt_val(v):
    return "unavailable" if v is None else str(v)


def _fmt_quota_delta(consumed, replenished, status):
    if status == "replenished_during_dispatch":
        return (
            f"replenished_during_dispatch (0.000000 consumed, +{replenished:.6f}) [FLAGGED]"
            if replenished is not None
            else "replenished_during_dispatch (0.000000 consumed) [FLAGGED]"
        )
    if status == "replenished":
        return f"replenished (+{replenished:.6f})" if replenished is not None else "replenished"
    if status == "outside_dispatch":
        return "outside_dispatch (not dispatch consumption)"
    if status == "unchanged":
        return "0.000000 (unchanged)"
    if consumed is not None:
        return f"{consumed:.6f}"
    return "unavailable"


def render_report_markdown(rep):
    """Render structured period report as deterministic redacted Markdown."""
    t = rep["totals"]
    c = t["claude"]
    a = t["agy"]
    d = t["dispatches"]
    lines = [
        f"# Telemetry Report ({rep['period'].upper()})",
        "",
        f"- **Project scope:** {rep['project_scope']}" + (f" (`{rep['project_id']}`)" if rep.get("project_id") else ""),
        f"- **Period (UTC):** {rep['period']} ({rep['period_start_utc'] or 'unbounded'} to {rep['period_end_utc'] or 'unbounded'})",
        f"- **Generated / Anchor UTC:** {rep['generated_utc']}",
        f"- **DB:** `{rep['db_path']}` (schema v{rep['schema_version']})",
        "",
        "## Totals",
        "",
        "| Source | Metric | Value | Quality |",
        "| --- | --- | --- | --- |",
        f"| Claude | Responses | {c['responses']} | {c['quality']} |",
        f"| Claude | Input tokens | {c['input_tokens']} | {c['quality']} |",
        f"| Claude | Output tokens (incl. thinking) | {c['output_tokens']} | {c['quality']} |",
        f"| Claude | Thinking tokens (part of output, never added) | {c['thinking_tokens']} | {c['quality']} |",
        f"| Claude | Cache read tokens | {c['cache_read_tokens']} | {c['quality']} |",
        f"| Claude | Cache write tokens (5m={c['cache_write_5m_tokens']}, 1h={c['cache_write_1h_tokens']}) | {c['cache_write_tokens']} | {c['quality']} |",
        f"| Claude | Tool calls | {c['tool_use_count']} | {c['quality']} |",
        f"| agy | Runs with usage | {a['runs_with_usage']} | {a['quality']} |",
        f"| agy | Input tokens | {a['input_tokens']} | {a['quality']} |",
        f"| agy | Output tokens | {a['output_tokens']} | {a['quality']} |",
        f"| agy | Thinking tokens (separate, never added) | {a['thinking_tokens']} | {a['quality']} |",
        f"| agy | Cache read tokens | {a['cache_read_tokens']} | {a['quality']} |",
        f"| agy | Cache write tokens | unavailable | unavailable |",
        f"| agy | Computed total tokens (reported={a['reported_total_tokens']}, mismatches={a['total_mismatch_count']}) | {a['computed_total_tokens']} | {a['quality']} |",
        f"| Dispatches | Total (excluding {d['utility_calls']} utility calls) | {d['total']} | {d['quality']} |",
        f"| Dispatches | Guarded / Unguarded / Unknown | {d['guarded']} / {d['unguarded']} / {d['unknown_guarded']} | {d['quality']} |",
        f"| Dispatches | Disagreements / Security flags | {d['disagreements']} / {d['security_flags']} | {d['quality']} |",
        "",
        "### Dispatches by Authoritative Status",
        "",
        "| Authoritative Status | Count | Quality |",
        "| --- | --- | --- |",
    ]
    if d["by_authoritative_status"]:
        for st, cnt in sorted(d["by_authoritative_status"].items()):
            lines.append(f"| {st} | {cnt} | {d['quality']} |")
    else:
        lines.append("| none | 0 | unavailable |")

    lines.extend([
        "",
        f"### Quota Consumption Between Snapshots ({QUOTA_CAVEAT})",
        "",
        "| Pool | Kind | From UTC | To UTC | Weekly Consumed | 5h Consumed | Attribution | Attributable Dispatch | Flag | Quality |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    qc = t["quota_consumption"]
    if qc:
        for q in qc:
            wc = _fmt_quota_delta(q.get("weekly_consumed"), q.get("weekly_replenished"), q.get("weekly_status"))
            hc = _fmt_quota_delta(q.get("h5_consumed"), q.get("h5_replenished"), q.get("h5_status"))
            attr = q["attribution_status"]
            adisp = q["attributable_dispatch_id"] or "unattributable"
            flag_s = q.get("flag_reason") or "-"
            tkind = q.get("transition_kind") or "standalone"
            lines.append(f"| {q['pool']} | {tkind} | {q['from_utc']} | {q['to_utc']} | {wc} | {hc} | {attr} | {adisp} | {flag_s} | {q['quality']} |")
    else:
        lines.append("| none | - | - | - | unavailable | unavailable | unattributable | - | - | unavailable |")

    qct = t.get("quota_consumption_totals") or []
    if qct:
        lines.extend([
            "",
            f"#### Quota Consumption Totals ({QUOTA_CAVEAT}; Replenished Never Subtracted)",
            "",
            "| Pool | Weekly Consumed | 5h Consumed | Weekly Replenished | 5h Replenished | Weekly net change | 5h net change | Consumed Pairs | Replenished | Flagged | Quality |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for tot in qct:
            w_net = f"{tot['weekly_net_change']:.6f}" if tot.get("weekly_net_change") is not None else "unavailable"
            h_net = f"{tot['h5_net_change']:.6f}" if tot.get("h5_net_change") is not None else "unavailable"
            lines.append(
                f"| {tot['pool']} | {tot['weekly_consumed_total']:.6f} | {tot['h5_consumed_total']:.6f} | "
                f"{tot.get('weekly_replenished_total', 0.0):.6f} | {tot.get('h5_replenished_total', 0.0):.6f} | "
                f"{w_net} | {h_net} | "
                f"{tot['consumed_transitions']} | {tot['replenished_transitions']} | "
                f"{tot.get('replenished_during_dispatch_count', 0)} | {tot['quality']} |"
            )

    lines.extend([
        "",
        "## Per-Project Summary",
        "",
        "| Project | Language | Path | Claude Resp | Claude Out | Claude Cache Read | agy Runs | agy Out | Dispatches | Guarded | Unguarded | Disagreements | Quality |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    if rep["per_project"]:
        for p in rep["per_project"]:
            lines.append(
                f"| {p['display_name']} | {p['primary_language']} | `{p['redacted_path']}` | "
                f"{p['claude_responses']} | {p['claude_output_tokens']} | {p['claude_cache_read_tokens']} | "
                f"{p['agy_runs']} | {p['agy_output_tokens']} | {p['dispatches_total']} | "
                f"{p['guarded']} | {p['unguarded']} | {p['disagreements']} | {p['quality']} |"
            )
    else:
        lines.append("| none | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | unavailable |")

    lines.extend([
        "",
        "## Per-Model Summary",
        "",
        "| Source | Model | Usage Count | Dispatches | Input | Output | Thinking | Cache Read | Cache Write | Avg Guard Dur (s) | Quality |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    if rep["per_model"]:
        for m in rep["per_model"]:
            lines.append(
                f"| {m['source']} | {m['model']} | {m['count']} | {_fmt_val(m['dispatches'])} | "
                f"{m['input_tokens']} | {m['output_tokens']} | {m['thinking_tokens']} | "
                f"{m['cache_read_tokens']} | {_fmt_val(m['cache_write_tokens'])} | "
                f"{_fmt_val(m['avg_guard_duration_s'])} | {m['quality']} |"
            )
    else:
        lines.append("| none | - | 0 | - | 0 | 0 | 0 | 0 | unavailable | unavailable | unavailable |")

    lines.extend([
        "",
        "## Daily Trend (UTC)",
        "",
        "| Date (UTC) | Claude Resp | Claude Out | Claude Cache Read | agy Runs | agy Out | Dispatches | Guarded | Unguarded | Disagreements | Quality |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    if rep["daily_trend"]:
        for day in rep["daily_trend"]:
            lines.append(
                f"| {day['date_utc']} | {day['claude_responses']} | {day['claude_output_tokens']} | "
                f"{day['claude_cache_read_tokens']} | {day['agy_runs']} | {day['agy_output_tokens']} | "
                f"{day['dispatches_total']} | {day['guarded']} | {day['unguarded']} | "
                f"{day['disagreements']} | {day['quality']} |"
            )
    else:
        lines.append("| none | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | unavailable |")

    lines.extend([
        "",
        "## Test Results: Final Verified vs Intermediate / Developer",
        "",
        "### Final Verified Test Results (Per Project)",
        "",
        "| Project | Role | Passed / Failed / Skipped | Exit | Recorded UTC | Verification | Quality |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ])
    tr_block = rep.get("test_results") or {}
    ts_proj = tr_block.get("per_project") or []
    if ts_proj:
        for tp in ts_proj:
            fv = tp.get("final_verified")
            if fv:
                cnt_s = (
                    f"{fv['passed']} / {fv['failed']} / {fv['skipped'] or 0}"
                    if fv.get("passed") is not None and fv.get("failed") is not None
                    else "counts unavailable"
                )
                lines.append(
                    f"| {tp['project_name']} | final_verified | {cnt_s} | {_fmt_val(fv.get('exit_code'))} | "
                    f"{fv.get('recorded_utc') or 'unavailable'} | {fv.get('verified_ref') or '-'} | {fv['quality']} |"
                )
            else:
                lines.append(
                    f"| {tp['project_name']} | none | No final verified test result recorded | - | - | - | unavailable |"
                )
    else:
        lines.append("| none | none | No final verified test result recorded | - | - | - | unavailable |")

    other_runs = (tr_block.get("supervisor_intermediate") or []) + (tr_block.get("developer_reported") or [])
    if other_runs:
        lines.extend([
            "",
            "### Intermediate & Developer-Reported Test Runs (Separate from Final Verified)",
            "",
            "| Project | Run ID | Role | Command | Passed / Failed / Skipped | Exit | Recorded UTC | Quality |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for tr in other_runs:
            cnt_s = (
                f"{tr['passed']} / {tr['failed']} / {tr['skipped'] or 0}"
                if tr.get("passed") is not None and tr.get("failed") is not None
                else "counts unavailable"
            )
            lines.append(
                f"| {tr['project_name']} | `{tr['test_run_id']}` | {tr['role']} | `{tr['command']}` | "
                f"{cnt_s} | {_fmt_val(tr.get('exit_code'))} | {tr.get('recorded_utc') or 'unavailable'} | {tr['quality']} |"
            )

    lines.extend([
        "",
        "## Data-Quality Summary",
        "",
        "| Entity | Total | measured | reported | imported | declared | estimated | unavailable |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for dq in rep["data_quality_summary"]:
        lines.append(
            f"| {dq['entity']} | {dq['total']} | {dq['measured']} | {dq['reported']} | "
            f"{dq['imported']} | {dq['declared']} | {dq['estimated']} | {dq['unavailable']} |"
        )
    lines.append("")
    return redact_text("\n".join(lines))


def _esc(val):
    return html.escape(redact_text(_fmt_val(val)), quote=True)


def _html_table(headers, rows):
    th_cells = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    if not rows:
        body = f'<tr><td colspan="{len(headers)}" class="empty">No data recorded.</td></tr>'
    else:
        trs = []
        for r in rows:
            tds = "".join(f"<td>{_esc(c)}</td>" for c in r)
            trs.append(f"<tr>{tds}</tr>")
        body = "\n".join(trs)
    return f'<div class="table-wrap"><table><thead><tr>{th_cells}</tr></thead><tbody>{body}</tbody></table></div>'


def render_report_html(rep):
    """Render a self-contained HTML report with inline CSS and strictly zero <script> tags."""
    t = rep["totals"]
    c = t["claude"]
    a = t["agy"]
    d = t["dispatches"]

    totals_rows = [
        ["Claude", "Responses", c["responses"], c["quality"]],
        ["Claude", "Input tokens", c["input_tokens"], c["quality"]],
        ["Claude", "Output tokens (incl. thinking)", c["output_tokens"], c["quality"]],
        ["Claude", "Thinking tokens (part of output, never added)", c["thinking_tokens"], c["quality"]],
        ["Claude", "Cache read tokens", c["cache_read_tokens"], c["quality"]],
        ["Claude", f"Cache write tokens (5m={c['cache_write_5m_tokens']}, 1h={c['cache_write_1h_tokens']})", c["cache_write_tokens"], c["quality"]],
        ["Claude", "Tool calls", c["tool_use_count"], c["quality"]],
        ["agy", "Runs with usage", a["runs_with_usage"], a["quality"]],
        ["agy", "Input tokens", a["input_tokens"], a["quality"]],
        ["agy", "Output tokens", a["output_tokens"], a["quality"]],
        ["agy", "Thinking tokens (separate, never added)", a["thinking_tokens"], a["quality"]],
        ["agy", "Cache read tokens", a["cache_read_tokens"], a["quality"]],
        ["agy", "Cache write tokens", "unavailable", "unavailable"],
        ["agy", f"Computed total tokens (reported={a['reported_total_tokens']}, mismatches={a['total_mismatch_count']})", a["computed_total_tokens"], a["quality"]],
        ["Dispatches", f"Total (excluding {d['utility_calls']} utility calls)", d["total"], d["quality"]],
        ["Dispatches", "Guarded / Unguarded / Unknown", f"{d['guarded']} / {d['unguarded']} / {d['unknown_guarded']}", d["quality"]],
        ["Dispatches", "Disagreements / Security flags", f"{d['disagreements']} / {d['security_flags']}", d["quality"]],
    ]
    status_rows = [[st, cnt, d["quality"]] for st, cnt in sorted(d["by_authoritative_status"].items())]
    quota_rows = [
        [
            q["pool"],
            q.get("transition_kind") or "standalone",
            q["from_utc"],
            q["to_utc"],
            _fmt_quota_delta(q.get("weekly_consumed"), q.get("weekly_replenished"), q.get("weekly_status")),
            _fmt_quota_delta(q.get("h5_consumed"), q.get("h5_replenished"), q.get("h5_status")),
            q["attribution_status"],
            q["attributable_dispatch_id"] or "unattributable",
            q.get("flag_reason") or "-",
            q["quality"],
        ]
        for q in t["quota_consumption"]
    ]
    quota_total_rows = [
        [
            tot["pool"],
            f"{tot['weekly_consumed_total']:.6f}",
            f"{tot['h5_consumed_total']:.6f}",
            f"{tot.get('weekly_replenished_total', 0.0):.6f}",
            f"{tot.get('h5_replenished_total', 0.0):.6f}",
            f"{tot['weekly_net_change']:.6f}" if tot.get("weekly_net_change") is not None else "unavailable",
            f"{tot['h5_net_change']:.6f}" if tot.get("h5_net_change") is not None else "unavailable",
            tot["consumed_transitions"],
            tot["replenished_transitions"],
            tot.get("replenished_during_dispatch_count", 0),
            tot["quality"],
        ]
        for tot in (t.get("quota_consumption_totals") or [])
    ]
    proj_rows = [
        [
            p["display_name"], p["primary_language"], p["redacted_path"],
            p["claude_responses"], p["claude_output_tokens"], p["claude_cache_read_tokens"],
            p["agy_runs"], p["agy_output_tokens"], p["dispatches_total"],
            p["guarded"], p["unguarded"], p["disagreements"], p["quality"],
        ]
        for p in rep["per_project"]
    ]
    model_rows = [
        [
            m["source"], m["model"], m["count"], _fmt_val(m["dispatches"]),
            m["input_tokens"], m["output_tokens"], m["thinking_tokens"],
            m["cache_read_tokens"], _fmt_val(m["cache_write_tokens"]),
            _fmt_val(m["avg_guard_duration_s"]), m["quality"],
        ]
        for m in rep["per_model"]
    ]
    daily_rows = [
        [
            day["date_utc"], day["claude_responses"], day["claude_output_tokens"],
            day["claude_cache_read_tokens"], day["agy_runs"], day["agy_output_tokens"],
            day["dispatches_total"], day["guarded"], day["unguarded"],
            day["disagreements"], day["quality"],
        ]
        for day in rep["daily_trend"]
    ]
    tr_block = rep.get("test_results") or {}
    final_proj_rows = []
    for tp in (tr_block.get("per_project") or []):
        fv = tp.get("final_verified")
        if fv:
            cnt_s = (
                f"{fv['passed']} / {fv['failed']} / {fv['skipped'] or 0}"
                if fv.get("passed") is not None and fv.get("failed") is not None
                else "counts unavailable"
            )
            final_proj_rows.append([
                tp["project_name"], "final_verified", cnt_s, _fmt_val(fv.get("exit_code")),
                fv.get("recorded_utc") or "unavailable", fv.get("verified_ref") or "-", fv["quality"],
            ])
        else:
            final_proj_rows.append([
                tp["project_name"], "none", "No final verified test result recorded", "-", "-", "-", "unavailable",
            ])
    other_test_rows = [
        [
            tr["project_name"], tr["test_run_id"], tr["role"], tr["command"],
            f"{tr['passed']} / {tr['failed']} / {tr['skipped'] or 0}" if (tr.get("passed") is not None and tr.get("failed") is not None) else "counts unavailable",
            _fmt_val(tr.get("exit_code")), tr.get("recorded_utc") or "unavailable", tr["quality"],
        ]
        for tr in ((tr_block.get("supervisor_intermediate") or []) + (tr_block.get("developer_reported") or []))
    ]
    dq_rows = [
        [
            dq["entity"], dq["total"], dq["measured"], dq["reported"],
            dq["imported"], dq["declared"], dq["estimated"], dq["unavailable"],
        ]
        for dq in rep["data_quality_summary"]
    ]

    css = (
        ":root{color-scheme:light dark;--bg:#f4f6f8;--surface:#fff;--alt:#f8fafc;--text:#111827;"
        "--muted:#4b5563;--bd:#cbd5e1;--accent:#005a8f}"
        "@media(prefers-color-scheme:dark){:root{--bg:#0f1419;--surface:#171e26;--alt:#1e2732;"
        "--text:#f1f5f9;--muted:#cbd5e1;--bd:#334155;--accent:#56b4e9}}"
        "body{margin:0;padding:24px;font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;"
        "background:var(--bg);color:var(--text);line-height:1.5;font-size:14px}"
        "main{max-width:1280px;margin:0 auto;display:flex;flex-direction:column;gap:20px}"
        ".card{background:var(--surface);border:1px solid var(--bd);border-radius:8px;padding:16px}"
        "h1,h2,h3{margin:0 0 8px 0}h1{font-size:1.4rem}h2{font-size:1.1rem;color:var(--accent)}"
        ".meta{color:var(--muted);font-size:0.875rem;margin:2px 0}"
        ".table-wrap{overflow-x:auto;border:1px solid var(--bd);border-radius:6px}"
        "table{width:100%;border-collapse:collapse;font-size:0.875rem}"
        "th,td{padding:8px 10px;border-bottom:1px solid var(--bd);text-align:left;vertical-align:top}"
        "th{background:var(--alt);font-weight:600;color:var(--muted);white-space:nowrap}"
        ".empty{text-align:center;color:var(--muted);padding:16px}"
    )

    sections = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Telemetry Report ({_esc(rep['period'].upper())})</title>",
        f"<style>{css}</style>",
        "</head>",
        "<body><main>",
        '<section class="card">',
        f"<h1>antigravity-dev Telemetry Report ({_esc(rep['period'].upper())})</h1>",
        f'<p class="meta">Project scope: {_esc(rep["project_scope"])}</p>',
        f'<p class="meta">Period (UTC): {_esc(rep["period"])} ({_esc(rep["period_start_utc"] or "unbounded")} to {_esc(rep["period_end_utc"] or "unbounded")})</p>',
        f'<p class="meta">Generated / Anchor UTC: {_esc(rep["generated_utc"])} | DB: {_esc(rep["db_path"])} (schema v{_esc(rep["schema_version"])})</p>',
        "</section>",
        '<section class="card"><h2>Totals</h2>',
        _html_table(["Source", "Metric", "Value", "Quality"], totals_rows),
        "</section>",
        '<section class="card"><h2>Dispatches by Authoritative Status</h2>',
        _html_table(["Authoritative Status", "Count", "Quality"], status_rows),
        "</section>",
        f'<section class="card"><h2>Quota Consumption Between Snapshots ({_esc(QUOTA_CAVEAT)})</h2>',
        _html_table(["Pool", "Kind", "From UTC", "To UTC", "Weekly Consumed", "5h Consumed", "Attribution", "Attributable Dispatch", "Flag", "Quality"], quota_rows),
        f"<h3>Quota Consumption Totals ({_esc(QUOTA_CAVEAT)}; Replenished Never Subtracted)</h3>",
        _html_table(["Pool", "Weekly Consumed", "5h Consumed", "Weekly Replenished", "5h Replenished", "Weekly net change", "5h net change", "Consumed Pairs", "Replenished", "Flagged", "Quality"], quota_total_rows),
        "</section>",
        '<section class="card"><h2>Per-Project Summary</h2>',
        _html_table(["Project", "Language", "Path", "Claude Resp", "Claude Out", "Claude Cache Read", "agy Runs", "agy Out", "Dispatches", "Guarded", "Unguarded", "Disagreements", "Quality"], proj_rows),
        "</section>",
        '<section class="card"><h2>Per-Model Summary</h2>',
        _html_table(["Source", "Model", "Usage Count", "Dispatches", "Input", "Output", "Thinking", "Cache Read", "Cache Write", "Avg Guard Dur (s)", "Quality"], model_rows),
        "</section>",
        '<section class="card"><h2>Daily Trend (UTC)</h2>',
        _html_table(["Date (UTC)", "Claude Resp", "Claude Out", "Claude Cache Read", "agy Runs", "agy Out", "Dispatches", "Guarded", "Unguarded", "Disagreements", "Quality"], daily_rows),
        "</section>",
        '<section class="card"><h2>Test Results: Final Verified vs Intermediate / Developer</h2>',
        "<h3>Final Verified Test Results (Per Project)</h3>",
        _html_table(["Project", "Role", "Passed / Failed / Skipped", "Exit", "Recorded UTC", "Verification", "Quality"], final_proj_rows),
        "<h3>Intermediate & Developer-Reported Test Runs (Separate from Final Verified)</h3>",
        _html_table(["Project", "Run ID", "Role", "Command", "Passed / Failed / Skipped", "Exit", "Recorded UTC", "Quality"], other_test_rows),
        "</section>",
        '<section class="card"><h2>Data-Quality Summary</h2>',
        _html_table(["Entity", "Total", "measured", "reported", "imported", "declared", "estimated", "unavailable"], dq_rows),
        "</section>",
        "</main></body></html>",
    ]
    return "\n".join(sections)


def _csv_bytes(headers, rows):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    for r in rows:
        writer.writerow([redact_text(_fmt_val(v)) for v in r])
    return buf.getvalue()


def render_report_csv_tables(rep):
    """Return dict mapping csv filename -> CSV text (one file per table)."""
    t = rep["totals"]
    c = t["claude"]
    a = t["agy"]
    d = t["dispatches"]

    totals_rows = [
        ["claude", "responses", c["responses"], c["quality"]],
        ["claude", "input_tokens", c["input_tokens"], c["quality"]],
        ["claude", "output_tokens", c["output_tokens"], c["quality"]],
        ["claude", "thinking_tokens", c["thinking_tokens"], c["quality"]],
        ["claude", "cache_read_tokens", c["cache_read_tokens"], c["quality"]],
        ["claude", "cache_write_tokens", c["cache_write_tokens"], c["quality"]],
        ["claude", "cache_write_5m_tokens", c["cache_write_5m_tokens"], c["quality"]],
        ["claude", "cache_write_1h_tokens", c["cache_write_1h_tokens"], c["quality"]],
        ["claude", "tool_use_count", c["tool_use_count"], c["quality"]],
        ["agy", "runs_with_usage", a["runs_with_usage"], a["quality"]],
        ["agy", "input_tokens", a["input_tokens"], a["quality"]],
        ["agy", "output_tokens", a["output_tokens"], a["quality"]],
        ["agy", "thinking_tokens", a["thinking_tokens"], a["quality"]],
        ["agy", "cache_read_tokens", a["cache_read_tokens"], a["quality"]],
        ["agy", "cache_write_tokens", "unavailable", "unavailable"],
        ["agy", "computed_total_tokens", a["computed_total_tokens"], a["quality"]],
        ["agy", "reported_total_tokens", a["reported_total_tokens"], a["quality"]],
        ["agy", "total_mismatch_count", a["total_mismatch_count"], a["quality"]],
        ["dispatches", "total", d["total"], d["quality"]],
        ["dispatches", "guarded", d["guarded"], d["quality"]],
        ["dispatches", "unguarded", d["unguarded"], d["quality"]],
        ["dispatches", "unknown_guarded", d["unknown_guarded"], d["quality"]],
        ["dispatches", "disagreements", d["disagreements"], d["quality"]],
        ["dispatches", "security_flags", d["security_flags"], d["quality"]],
        ["dispatches", "utility_calls_excluded", d["utility_calls"], d["quality"]],
    ]

    status_rows = [[st, cnt, d["quality"]] for st, cnt in sorted(d["by_authoritative_status"].items())]
    quota_rows = [
        [
            q["pool"], q["from_utc"], q["to_utc"],
            q["weekly_start"], q["weekly_end"],
            "replenished" if q.get("weekly_status") == "replenished" else q["weekly_consumed"],
            q.get("weekly_replenished"),
            q["h5_start"], q["h5_end"],
            "replenished" if q.get("h5_status") == "replenished" else q["h5_consumed"],
            q.get("h5_replenished"),
            q["attribution_status"], q["attributable_dispatch_id"] or "unattributable",
            q["attributable_project"] or "unattributable", q["quality"],
            q.get("transition_kind") or "standalone",
            q.get("weekly_status"), q.get("h5_status"),
            "true" if q.get("flagged") else "false",
            q.get("caveat") or QUOTA_CAVEAT,
        ]
        for q in t["quota_consumption"]
    ]
    proj_rows = [
        [
            p["project_id"], p["display_name"], p["primary_language"], p["redacted_path"],
            p["claude_responses"], p["claude_input_tokens"], p["claude_output_tokens"],
            p["claude_thinking_tokens"], p["claude_cache_read_tokens"], p["claude_cache_write_tokens"],
            p["agy_runs"], p["agy_input_tokens"], p["agy_output_tokens"],
            p["agy_thinking_tokens"], p["agy_cache_read_tokens"],
            p["dispatches_total"], p["guarded"], p["unguarded"], p["disagreements"], p["security_flags"],
            p.get("final_verified_tests", 0), p.get("intermediate_tests", 0), p.get("developer_reported_tests", 0),
            p["quality"],
        ]
        for p in rep["per_project"]
    ]
    model_rows = [
        [
            m["source"], m["model"], m["count"], m["dispatches"],
            m["input_tokens"], m["output_tokens"], m["thinking_tokens"],
            m["cache_read_tokens"], m["cache_write_tokens"], m["avg_guard_duration_s"], m["quality"],
        ]
        for m in rep["per_model"]
    ]
    daily_rows = [
        [
            day["date_utc"], day["claude_responses"], day["claude_output_tokens"],
            day["claude_cache_read_tokens"], day["agy_runs"], day["agy_output_tokens"],
            day["dispatches_total"], day["guarded"], day["unguarded"], day["disagreements"], day["quality"],
        ]
        for day in rep["daily_trend"]
    ]
    dq_rows = [
        [
            dq["entity"], dq["total"], dq["measured"], dq["reported"],
            dq["imported"], dq["declared"], dq["estimated"], dq["unavailable"],
        ]
        for dq in rep["data_quality_summary"]
    ]

    return {
        "totals.csv": _csv_bytes(["source", "metric", "value", "quality"], totals_rows),
        "dispatches_by_status.csv": _csv_bytes(["authoritative_status", "count", "quality"], status_rows),
        "quota_consumption.csv": _csv_bytes(
            [
                "pool", "from_utc", "to_utc", "weekly_start", "weekly_end", "weekly_consumed", "weekly_replenished",
                "h5_start", "h5_end", "h5_consumed", "h5_replenished", "attribution_status",
                "attributable_dispatch_id", "attributable_project", "quality",
                "transition_kind", "weekly_status", "h5_status", "flagged", "caveat",
            ],
            quota_rows,
        ),
        "per_project.csv": _csv_bytes(
            [
                "project_id", "display_name", "primary_language", "redacted_path",
                "claude_responses", "claude_input_tokens", "claude_output_tokens",
                "claude_thinking_tokens", "claude_cache_read_tokens", "claude_cache_write_tokens",
                "agy_runs", "agy_input_tokens", "agy_output_tokens",
                "agy_thinking_tokens", "agy_cache_read_tokens",
                "dispatches_total", "guarded", "unguarded", "disagreements", "security_flags",
                "final_verified_tests", "intermediate_tests", "developer_reported_tests", "quality",
            ],
            proj_rows,
        ),
        "per_model.csv": _csv_bytes(
            [
                "source", "model", "usage_count", "dispatches", "input_tokens", "output_tokens",
                "thinking_tokens", "cache_read_tokens", "cache_write_tokens", "avg_guard_duration_s", "quality",
            ],
            model_rows,
        ),
        "daily_trend.csv": _csv_bytes(
            [
                "date_utc", "claude_responses", "claude_output_tokens", "claude_cache_read_tokens",
                "agy_runs", "agy_output_tokens", "dispatches_total", "guarded", "unguarded", "disagreements", "quality",
            ],
            daily_rows,
        ),
        "data_quality_summary.csv": _csv_bytes(
            ["entity", "total", "measured", "reported", "imported", "declared", "estimated", "unavailable"],
            dq_rows,
        ),
    }


def write_report_files(rep, fmt, out_dir):
    """Write formatted report file(s) to out_dir and return list of written file paths."""
    f = (fmt or "").strip().lower()
    if f not in VALID_FORMATS:
        raise ValueError(f"invalid format: {fmt!r}")
    out_abs = os.path.abspath(out_dir)
    os.makedirs(out_abs, exist_ok=True)
    written = []
    if f == "md":
        p = os.path.join(out_abs, "report.md")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_report_markdown(rep))
        written.append(p)
    elif f == "html":
        p = os.path.join(out_abs, "report.html")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_report_html(rep))
        written.append(p)
    elif f == "json":
        p = os.path.join(out_abs, "report.json")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rep, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        written.append(p)
    elif f == "csv":
        for fname, content in sorted(render_report_csv_tables(rep).items()):
            p = os.path.join(out_abs, fname)
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
            written.append(p)
    return written


def _is_text_evidence(media_type, label):
    mt = (media_type or "").split(";", 1)[0].strip().lower()
    if any(mt.startswith(p) for p in _TEXT_MEDIA_PREFIXES) or mt in _TEXT_MEDIA_EXACT:
        return True
    ext = os.path.splitext((label or "").strip().lower())[1]
    return ext in _TEXT_EXTENSIONS


def export_evidence_zip_from_conn(conn, db_path, project_id, out_zip_path, evidence_dir=None, period="all"):
    """Build a deterministic, redacted ZIP with reports + evidence files + SHA256SUMS."""
    pid = resolve_project_id(conn, project_id)
    if pid is None:
        return {"ok": False, "error": "project_required_for_evidence_export"}, 2
    prow = conn.execute("SELECT project_id FROM projects WHERE project_id = ?", (pid,)).fetchone()
    if prow is None:
        return {"ok": False, "error": "project_not_found", "project_id": pid}, 2

    if evidence_dir:
        ev_root = os.path.realpath(evidence_dir)
    else:
        ev_root = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(db_path)), "evidence"))

    rep = build_period_report(conn, db_path, period=period, project_id=pid, deterministic=True)
    entries = {}
    entries["reports/report.md"] = render_report_markdown(rep).encode("utf-8")
    entries["reports/report.html"] = render_report_html(rep).encode("utf-8")
    entries["reports/report.json"] = (json.dumps(rep, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    for fname, content in render_report_csv_tables(rep).items():
        entries[f"reports/csv/{fname}"] = content.encode("utf-8")

    ev_rows = conn.execute(
        "SELECT sha256, media_type, redacted_label, stored_path, size_bytes, quality "
        "FROM evidence WHERE project_id = ? ORDER BY sha256",
        (pid,),
    ).fetchall()

    manifest = []
    for er in ev_rows:
        sha = er["sha256"].lower()
        stored = er["stored_path"]
        if not stored or not isinstance(stored, str):
            return {"ok": False, "error": "evidence_path_missing", "sha256": sha}, 2
        cand = stored if os.path.isabs(stored) else os.path.join(ev_root, stored)
        real_target = os.path.realpath(cand)
        try:
            inside = os.path.commonpath([ev_root, real_target]) == ev_root
        except ValueError:
            inside = False
        if not inside or real_target == ev_root:
            return {"ok": False, "error": "evidence_path_outside_root", "sha256": sha}, 2
        if not os.path.isfile(real_target):
            return {"ok": False, "error": "evidence_file_not_found", "sha256": sha}, 2
        with open(real_target, "rb") as fh:
            raw_bytes = fh.read()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != sha:
            return {"ok": False, "error": "evidence_hash_mismatch", "sha256": sha}, 2

        safe_label = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(er["redacted_label"] or f"evidence-{sha[:12]}"))
        if not safe_label:
            safe_label = f"evidence-{sha[:12]}"
        arcname = f"evidence/{sha[:12]}-{safe_label}"
        if _is_text_evidence(er["media_type"], safe_label):
            out_bytes = redact_text(raw_bytes.decode("utf-8", errors="replace")).encode("utf-8")
        else:
            out_bytes = raw_bytes
        entries[arcname] = out_bytes
        manifest.append({
            "source_sha256": sha,
            "archive_sha256": hashlib.sha256(out_bytes).hexdigest(),
            "archive_path": arcname,
            "media_type": er["media_type"] or "application/octet-stream",
            "redacted_label": redact_text(er["redacted_label"] or safe_label),
            "size_bytes": len(out_bytes),
            "quality": er["quality"],
        })

    entries["evidence/manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")

    sum_lines = []
    for arcname in sorted(entries.keys()):
        digest = hashlib.sha256(entries[arcname]).hexdigest()
        sum_lines.append(f"{digest}  {arcname}")
    entries["SHA256SUMS"] = ("\n".join(sum_lines) + "\n").encode("utf-8")

    out_abs = os.path.abspath(out_zip_path)
    out_parent = os.path.dirname(out_abs)
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)
    tmp_zip = out_abs + f".tmp.{os.getpid()}"
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname in sorted(entries.keys()):
                zi = zipfile.ZipInfo(filename=arcname, date_time=_FIXED_ZIP_DT)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.create_system = 0
                zi.external_attr = 0o644 << 16
                zf.writestr(zi, entries[arcname])
        os.replace(tmp_zip, out_abs)
    finally:
        if os.path.exists(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass

    with open(out_abs, "rb") as fh:
        zip_sha256 = hashlib.sha256(fh.read()).hexdigest()

    return {
        "ok": True,
        "project_id": pid,
        "out_zip": redact_text(out_abs),
        "zip_sha256": zip_sha256,
        "files_count": len(entries),
        "evidence_count": len(manifest),
    }, 0


def export_evidence_zip(db_path, project_id, out_zip_path, evidence_dir=None, period="all"):
    """Open DB and export deterministic redacted evidence ZIP."""
    abs_db = os.path.abspath(db_path)
    if not os.path.isfile(abs_db):
        return {
            "ok": False,
            "error": "telemetry database not found; run agyctl telemetry ingest first",
            "db_path": redact_text(abs_db),
        }, 2
    conn = connect(abs_db, auto_migrate=True)
    try:
        return export_evidence_zip_from_conn(
            conn,
            abs_db,
            project_id=project_id,
            out_zip_path=out_zip_path,
            evidence_dir=evidence_dir,
            period=period,
        )
    finally:
        conn.close()
