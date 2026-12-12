"""Local read-only HTTP dashboard server (`agyctl dashboard`, stdlib only)."""

import datetime
import hashlib
import hmac
import http.cookies
import http.server
import importlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser

sys.dont_write_bytecode = True

from .analytics import build_models_analytics_payload, build_quality_payload
from .efficiency import evaluate_efficiency_rules
from .export import (
    VALID_PERIODS,
    build_period_report,
    export_evidence_zip_from_conn,
    render_report_csv_tables,
    render_report_html,
    render_report_markdown,
    resolve_project_id,
)
from .ingest import ingest_all, record_live_usage_snapshot
from .redact import redact_text
from .report import (
    QUOTA_CAVEAT,
    _query_quota_latest,
    build_report_from_conn,
    compute_quota_consumption,
    project_display_map,
    summarize_quota_consumption,
)
from .schema import open_readonly

CSP_HEADER = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'none'"
)

_COOKIE_NAME = "agydash_sid"
_SHA256_RE = re.compile(r"^/api/evidence/([0-9a-fA-F]{64})$")
_PROJECT_RE = re.compile(r"^/api/project/([0-9a-fA-F]{8,64})$")
_REPORT_DL_RE = re.compile(r"^/api/reports/download/([A-Za-z0-9_-]{16,64})$")

_SAFE_EVIDENCE_MEDIA_TYPES = {
    "application/json": "application/json; charset=utf-8",
    "text/plain": "text/plain; charset=utf-8",
    "text/csv": "text/csv; charset=utf-8",
    "application/zip": "application/zip",
    "image/png": "image/png",
    "application/octet-stream": "application/octet-stream",
}

_STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def _load_static_bytes(filename):
    path = os.path.join(_STATIC_DIR, filename)
    with open(path, "rb") as fh:
        return fh.read()


_INDEX_HTML = _load_static_bytes("index.html")

# Fixed in-package allowlist: no filesystem path from an HTTP request ever reaches open().
_STATIC_ASSETS = {
    "/static/style.css": ("text/css; charset=utf-8", _load_static_bytes("style.css")),
    "/static/app.js": ("application/javascript; charset=utf-8", _load_static_bytes("app.js")),
    "/static/components.js": ("application/javascript; charset=utf-8", _load_static_bytes("components.js")),
    "/static/charts.js": ("application/javascript; charset=utf-8", _load_static_bytes("charts.js")),
    "/static/views.js": ("application/javascript; charset=utf-8", _load_static_bytes("views.js")),
}


def validate_bind_host(host):
    """Enforce strictly loopback 127.0.0.1 bind host."""
    h = str(host or "").strip()
    if h != "127.0.0.1":
        raise ValueError(f"dashboard server must bind only to 127.0.0.1, got {host!r}")
    return "127.0.0.1"


def _json_bytes(payload):
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    raw = raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return raw.encode("utf-8")


def _has_traversal_syntax(raw_path):
    """Detect path traversal markers in raw or percent-decoded URL paths."""
    if "\\" in raw_path or "\x00" in raw_path:
        return True
    decoded = urllib.parse.unquote(raw_path)
    if "\\" in decoded or "\x00" in decoded:
        return True
    for part in decoded.split("/"):
        if part in ("..", "."):
            return True
    return False


def _query_dispatches_list(conn, project_id=None, kind=None):
    clauses = []
    params = []
    if project_id:
        clauses.append("d.project_id = ?")
        params.append(project_id)
    if kind in ("dispatch", "utility"):
        clauses.append("COALESCE(d.dispatch_kind, 'dispatch') = ?")
        params.append(kind)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    disp_names = project_display_map(conn)
    has_md = (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_decisions'").fetchone()
        is not None
    )
    d_cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
    if has_md and "decision_id" in d_cols:
        md_select = (
            ", md.decision_id AS md_decision_id, md.utc AS md_utc, md.policy_version AS md_policy_version, "
            "md.complexity AS md_complexity, md.failures AS md_failures, md.category AS md_category, "
            "md.learned_from AS md_learned_from, md.start_index AS md_start_index, "
            "md.selected_model AS md_selected_model, md.selected_pool AS md_selected_pool, "
            "md.selection_reason AS md_selection_reason, md.outcome AS md_outcome, "
            "md.resume_after_utc AS md_resume_after_utc, md.candidates_json AS md_candidates_json, "
            "md.quota_snapshot_json AS md_quota_snapshot_json"
        )
        md_join = "LEFT JOIN model_decisions md ON md.decision_id = d.decision_id"
    else:
        md_select = ""
        md_join = ""
    rows = conn.execute(
        f"""
        SELECT d.*, p.name AS project_name,
               u.input_tokens AS agy_input_tokens,
               u.output_tokens AS agy_output_tokens,
               u.thinking_tokens AS agy_thinking_tokens,
               u.cache_read_tokens AS agy_cache_read_tokens,
               u.reported_total_tokens AS agy_reported_total_tokens,
               u.computed_total_tokens AS agy_computed_total_tokens,
               u.total_mismatch AS agy_total_mismatch,
               u.quality AS agy_quality
               {md_select}
        FROM dispatches d
        LEFT JOIN projects p ON p.project_id = d.project_id
        LEFT JOIN agy_usage u ON u.dispatch_id = d.dispatch_id
        {md_join}
        {where}
        ORDER BY COALESCE(d.guard_started_utc, d.wrapper_started_utc, '') DESC, d.dispatch_id DESC
        """,
        tuple(params),
    ).fetchall()
    items = []
    dispatch_count = 0
    utility_count = 0
    for r in rows:
        dkind = r["dispatch_kind"] if ("dispatch_kind" in r.keys() and r["dispatch_kind"]) else "dispatch"
        if dkind == "utility":
            utility_count += 1
        else:
            dispatch_count += 1
        pid = r["project_id"]
        pname = r["project_name"]
        pdisp = disp_names.get(pid, pname) if pid else pname
        item = {
            "dispatch_id": r["dispatch_id"],
            "project_id": pid,
            "project_name": pname,
            "project_display_name": pdisp,
            "iteration_id": r["iteration_id"],
            "run_id": r["run_id"],
            "guard_pid": r["guard_pid"],
            "dispatch_kind": dkind,
            "args_preview": r["args_preview"] if "args_preview" in r.keys() else None,
            "requested_model": r["requested_model"],
            "actual_model": r["actual_model"],
            "selection_reason": r["selection_reason"],
            "decision_id": r["decision_id"] if "decision_id" in r.keys() else None,
            "selection_decision": None,
            "selection_decision_note": "No selection decision recorded (manual choice)",
            "risk_class": r["risk_class"],
            "guarded": r["guarded"],
            "security_flag": int(r["security_flag"] or 0),
            "security_reason": r["security_reason"],
            "authoritative_status": r["authoritative_status"],
            "disagreement_flag": int(r["disagreement_flag"] or 0),
            "disagreement_reason": r["disagreement_reason"],
            "guard_state": r["guard_state"],
            "guard_started_utc": r["guard_started_utc"],
            "guard_ended_utc": r["guard_ended_utc"],
            "guard_ended_quality": r["guard_ended_quality"],
            "guard_exit_code": r["guard_exit_code"],
            "guard_duration_s": r["guard_duration_s"],
            "guard_quality": r["guard_quality"],
            "wrapper_argv0": r["wrapper_argv0"],
            "wrapper_state": r["wrapper_state"],
            "wrapper_verdict": r["wrapper_verdict"],
            "wrapper_exit_code": r["wrapper_exit_code"],
            "wrapper_started_utc": r["wrapper_started_utc"],
            "wrapper_ended_utc": r["wrapper_ended_utc"],
            "wrapper_duration_s": r["wrapper_duration_s"],
            "wrapper_quality": r["wrapper_quality"],
            "time_source": r["time_source"],
            "quality": r["quality"],
        }
        if "md_decision_id" in r.keys() and r["md_decision_id"]:
            try:
                md_cands = json.loads(r["md_candidates_json"] or "[]")
            except ValueError:
                md_cands = []
            try:
                md_qsnap = json.loads(r["md_quota_snapshot_json"] or "{}")
            except ValueError:
                md_qsnap = {}
            item["selection_decision"] = {
                "decision_id": r["md_decision_id"],
                "utc": r["md_utc"],
                "policy_version": r["md_policy_version"],
                "complexity": r["md_complexity"],
                "failures": r["md_failures"],
                "category": r["md_category"],
                "learned_from": r["md_learned_from"],
                "start_index": r["md_start_index"],
                "selected_model": r["md_selected_model"],
                "selected_pool": r["md_selected_pool"],
                "selection_reason": r["md_selection_reason"],
                "outcome": r["md_outcome"],
                "resume_after_utc": r["md_resume_after_utc"],
                "candidates": md_cands,
                "quota_snapshot": md_qsnap,
            }
            item["selection_decision_note"] = None
        if r["agy_computed_total_tokens"] is not None:
            item["agy_usage"] = {
                "input_tokens": int(r["agy_input_tokens"] or 0),
                "output_tokens": int(r["agy_output_tokens"] or 0),
                "thinking_tokens": int(r["agy_thinking_tokens"] or 0),
                "cache_read_tokens": int(r["agy_cache_read_tokens"] or 0),
                "reported_total_tokens": int(r["agy_reported_total_tokens"] or 0),
                "computed_total_tokens": int(r["agy_computed_total_tokens"] or 0),
                "total_mismatch": int(r["agy_total_mismatch"] or 0),
                "quality": r["agy_quality"] or "reported",
            }
        else:
            item["agy_usage"] = None
        items.append(item)
    overall_q = "measured" if any(x["guard_quality"] == "measured" for x in items) else ("reported" if items else "unavailable")
    return {
        "ok": True,
        "project_id": project_id,
        "count": len(items),
        "dispatch_count": dispatch_count,
        "utility_count": utility_count,
        "quality": overall_q,
        "dispatches": items,
    }


def _query_live_state(conn, project_id=None):
    where_proj = " AND d.project_id = ?" if project_id else ""
    params = (project_id,) if project_id else ()
    disp_names = project_display_map(conn)
    running_rows = conn.execute(
        f"""
        SELECT d.*, p.name AS project_name
        FROM dispatches d
        LEFT JOIN projects p ON p.project_id = d.project_id
        WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
          AND (
            d.guard_state = 'running'
            OR d.authoritative_status = 'running'
            OR (d.guard_state IS NULL AND d.wrapper_state = 'running')
          )
        {where_proj}
        ORDER BY COALESCE(d.guard_started_utc, d.wrapper_started_utc, '') DESC, d.dispatch_id DESC
        """,
        params,
    ).fetchall()
    running = [
        {
            "dispatch_id": r["dispatch_id"],
            "project_id": r["project_id"],
            "project_name": r["project_name"],
            "project_display_name": disp_names.get(r["project_id"], r["project_name"]) if r["project_id"] else r["project_name"],
            "run_id": r["run_id"],
            "guard_pid": r["guard_pid"],
            "requested_model": r["requested_model"],
            "actual_model": r["actual_model"],
            "selection_reason": r["selection_reason"],
            "decision_id": r["decision_id"] if "decision_id" in r.keys() else None,
            "selection_decision": None,
            "selection_decision_note": "No selection decision recorded (manual choice)",
            "risk_class": r["risk_class"],
            "guarded": r["guarded"],
            "security_flag": int(r["security_flag"] or 0),
            "security_reason": r["security_reason"],
            "disagreement_flag": int(r["disagreement_flag"] or 0),
            "disagreement_reason": r["disagreement_reason"],
            "guard_state": r["guard_state"],
            "wrapper_state": r["wrapper_state"],
            "authoritative_status": r["authoritative_status"],
            "guard_started_utc": r["guard_started_utc"],
            "wrapper_started_utc": r["wrapper_started_utc"],
            "guard_quality": r["guard_quality"],
            "wrapper_quality": r["wrapper_quality"],
            "quality": r["quality"],
        }
        for r in running_rows
    ]

    latest_quota = _query_quota_latest(conn)
    blocked_pools = [q for q in latest_quota["latest"] if q.get("blocked")]

    err_rows = conn.execute(
        """
        SELECT error_id, file_name, redacted_path, source_kind, error_kind, reason, recorded_utc, quality
        FROM ingest_errors
        ORDER BY recorded_utc DESC, file_name
        LIMIT 20
        """
    ).fetchall()
    ingest_errs = [dict(r) for r in err_rows]

    flag_rows = conn.execute(
        f"""
        SELECT d.dispatch_id, d.project_id, p.name AS project_name, d.run_id,
               d.requested_model, d.actual_model, d.guarded,
               d.security_flag, d.security_reason,
               d.disagreement_flag, d.disagreement_reason,
               d.authoritative_status, d.guard_exit_code,
               d.guard_started_utc, d.quality
        FROM dispatches d
        LEFT JOIN projects p ON p.project_id = d.project_id
        WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
          AND (
            d.security_flag = 1
            OR d.disagreement_flag = 1
            OR (d.guard_exit_code IS NOT NULL AND d.guard_exit_code != 0)
          )
        {where_proj}
        ORDER BY COALESCE(d.guard_started_utc, d.wrapper_started_utc, '') DESC, d.dispatch_id DESC
        LIMIT 20
        """,
        params,
    ).fetchall()
    flagged_dispatches = [
        dict(r, project_display_name=disp_names.get(r["project_id"], r["project_name"]) if r["project_id"] else r["project_name"])
        for r in flag_rows
    ]

    inv_where = "WHERE project_id = ?" if project_id else ""
    pending_approvals = [
        {
            "kind": r["kind"],
            "actor": r["actor"],
            "reason": r["reason"],
            "timestamp_utc": r["timestamp_utc"],
            "project_id": r["project_id"],
            "quality": r["quality"],
        }
        for r in conn.execute(
            f"""
            SELECT project_id, kind, actor, reason, timestamp_utc, quality
            FROM interventions
            {inv_where}
            ORDER BY COALESCE(timestamp_utc, '') DESC
            LIMIT 20
            """,
            params,
        ).fetchall()
    ]
    find_where = "WHERE status = 'open'" + (" AND project_id = ?" if project_id else "")
    open_findings = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT finding_id, project_id, iteration_id, severity, category, origin, status, file_ref, quality
            FROM findings
            {find_where}
            ORDER BY finding_id DESC
            LIMIT 20
            """,
            params,
        ).fetchall()
    ]

    if any(x.get("guard_quality") == "measured" for x in running) or ingest_errs:
        overall_q = "measured"
    elif running or blocked_pools or flagged_dispatches or pending_approvals or open_findings:
        overall_q = "reported"
    else:
        overall_q = "unavailable"

    return {
        "ok": True,
        "project_id": project_id,
        "server_utc": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "running_dispatches": running,
        "blocked_pools": blocked_pools,
        "pending_approvals": pending_approvals,
        "open_findings": open_findings,
        "ingest_errors": ingest_errs,
        "flagged_dispatches": flagged_dispatches,
        "quality": overall_q,
    }


def _query_tokens_grouped(conn, group, project_id=None):
    items = []
    disp_names = project_display_map(conn)
    if group == "project":
        p_where = "WHERE p.project_id = ?" if project_id else ""
        p_params = (project_id,) if project_id else ()
        rows = conn.execute(
            f"""
            SELECT p.project_id, p.name,
                   COALESCE(c.resp_cnt, 0) AS responses,
                   COALESCE(c.in_tok, 0) AS c_in,
                   COALESCE(c.out_tok, 0) AS c_out,
                   COALESCE(c.think_tok, 0) AS c_think,
                   COALESCE(c.cache_read, 0) AS c_cache_read,
                   COALESCE(c.cache_write, 0) AS c_cache_write,
                   COALESCE(c.cache_write_5m, 0) AS c_cache_write_5m,
                   COALESCE(c.cache_write_1h, 0) AS c_cache_write_1h,
                   COALESCE(a.runs, 0) AS agy_runs,
                   COALESCE(a.a_in, 0) AS a_in,
                   COALESCE(a.a_out, 0) AS a_out,
                   COALESCE(a.a_think, 0) AS a_think,
                   COALESCE(a.a_cache_read, 0) AS a_cache_read
            FROM projects p
            LEFT JOIN (
                SELECT project_id, COUNT(*) AS resp_cnt,
                       SUM(input_tokens) AS in_tok, SUM(output_tokens) AS out_tok,
                       SUM(thinking_tokens) AS think_tok, SUM(cache_read_tokens) AS cache_read,
                       SUM(cache_write_tokens) AS cache_write,
                       SUM(cache_write_5m_tokens) AS cache_write_5m,
                       SUM(cache_write_1h_tokens) AS cache_write_1h
                FROM claude_responses
                GROUP BY project_id
            ) c ON c.project_id = p.project_id
            LEFT JOIN (
                SELECT d.project_id, COUNT(*) AS runs,
                       SUM(u.input_tokens) AS a_in, SUM(u.output_tokens) AS a_out,
                       SUM(u.thinking_tokens) AS a_think, SUM(u.cache_read_tokens) AS a_cache_read
                FROM agy_usage u
                JOIN dispatches d ON d.dispatch_id = u.dispatch_id
                WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
                GROUP BY d.project_id
            ) a ON a.project_id = p.project_id
            {p_where}
            ORDER BY p.name, p.project_id
            """,
            p_params,
        ).fetchall()
        for r in rows:
            has_c = int(r["responses"]) > 0
            has_a = int(r["agy_runs"]) > 0
            lbl = disp_names.get(r["project_id"], r["name"])
            items.append({
                "group_key": r["project_id"],
                "group_label": lbl,
                "source": "claude",
                "responses": int(r["responses"]),
                "input_tokens": int(r["c_in"]),
                "output_tokens": int(r["c_out"]),
                "thinking_tokens": int(r["c_think"]),
                "cache_read_tokens": int(r["c_cache_read"]),
                "cache_write_tokens": int(r["c_cache_write"]),
                "cache_write_5m_tokens": int(r["c_cache_write_5m"]),
                "cache_write_1h_tokens": int(r["c_cache_write_1h"]),
                "cache_write_quality": "measured" if has_c else "unavailable",
                "quality": "measured" if has_c else "unavailable",
            })
            items.append({
                "group_key": r["project_id"],
                "group_label": lbl,
                "source": "agy",
                "runs": int(r["agy_runs"]),
                "input_tokens": int(r["a_in"]),
                "output_tokens": int(r["a_out"]),
                "thinking_tokens": int(r["a_think"]),
                "cache_read_tokens": int(r["a_cache_read"]),
                "cache_write_tokens": None,
                "cache_write_quality": "unavailable",
                "quality": "reported" if has_a else "unavailable",
            })
    elif group == "model":
        c_where = "WHERE project_id = ?" if project_id else ""
        c_params = (project_id,) if project_id else ()
        c_rows = conn.execute(
            f"""
            SELECT COALESCE(model, 'unknown') AS model_name,
                   COUNT(*) AS cnt,
                   COALESCE(SUM(input_tokens), 0) AS in_tok,
                   COALESCE(SUM(output_tokens), 0) AS out_tok,
                   COALESCE(SUM(thinking_tokens), 0) AS think_tok,
                   COALESCE(SUM(cache_read_tokens), 0) AS cache_read,
                   COALESCE(SUM(cache_write_tokens), 0) AS cache_write,
                   COALESCE(SUM(cache_write_5m_tokens), 0) AS cache_write_5m,
                   COALESCE(SUM(cache_write_1h_tokens), 0) AS cache_write_1h
            FROM claude_responses
            {c_where}
            GROUP BY COALESCE(model, 'unknown')
            ORDER BY model_name
            """,
            c_params,
        ).fetchall()
        for r in c_rows:
            items.append({
                "group_key": r["model_name"],
                "group_label": r["model_name"],
                "source": "claude",
                "responses": int(r["cnt"]),
                "input_tokens": int(r["in_tok"]),
                "output_tokens": int(r["out_tok"]),
                "thinking_tokens": int(r["think_tok"]),
                "cache_read_tokens": int(r["cache_read"]),
                "cache_write_tokens": int(r["cache_write"]),
                "cache_write_5m_tokens": int(r["cache_write_5m"]),
                "cache_write_1h_tokens": int(r["cache_write_1h"]),
                "cache_write_quality": "measured",
                "quality": "measured",
            })
        a_where = "WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'" + (" AND d.project_id = ?" if project_id else "")
        a_rows = conn.execute(
            f"""
            SELECT COALESCE(d.actual_model, d.requested_model, 'unknown') AS model_name,
                   COUNT(*) AS cnt,
                   COALESCE(SUM(u.input_tokens), 0) AS in_tok,
                   COALESCE(SUM(u.output_tokens), 0) AS out_tok,
                   COALESCE(SUM(u.thinking_tokens), 0) AS think_tok,
                   COALESCE(SUM(u.cache_read_tokens), 0) AS cache_read
            FROM agy_usage u
            JOIN dispatches d ON d.dispatch_id = u.dispatch_id
            {a_where}
            GROUP BY COALESCE(d.actual_model, d.requested_model, 'unknown')
            ORDER BY model_name
            """,
            c_params,
        ).fetchall()
        for r in a_rows:
            items.append({
                "group_key": r["model_name"],
                "group_label": r["model_name"],
                "source": "agy",
                "runs": int(r["cnt"]),
                "input_tokens": int(r["in_tok"]),
                "output_tokens": int(r["out_tok"]),
                "thinking_tokens": int(r["think_tok"]),
                "cache_read_tokens": int(r["cache_read"]),
                "cache_write_tokens": None,
                "cache_write_quality": "unavailable",
                "quality": "reported",
            })
    elif group == "phase":
        ph_where = "WHERE project_id = ?" if project_id else ""
        ph_params = (project_id,) if project_id else ()
        rows = conn.execute(
            f"""
            SELECT COALESCE(phase, 'unknown') AS phase_name,
                   COUNT(*) AS cnt,
                   COALESCE(SUM(COALESCE(dev_tokens, 0)), 0) AS dev_tok,
                   COALESCE(SUM(COALESCE(supervision_tokens, 0)), 0) AS sup_tok,
                   MAX(CASE WHEN dev_tokens IS NOT NULL THEN 1 ELSE 0 END) AS has_dev,
                   MAX(CASE WHEN supervision_tokens IS NOT NULL THEN 1 ELSE 0 END) AS has_sup
            FROM activities
            {ph_where}
            GROUP BY COALESCE(phase, 'unknown')
            ORDER BY phase_name
            """,
            ph_params,
        ).fetchall()
        for r in rows:
            has_dev = bool(r["has_dev"])
            has_sup = bool(r["has_sup"])
            q = "measured" if has_sup else ("reported" if has_dev else "unavailable")
            items.append({
                "group_key": r["phase_name"],
                "group_label": r["phase_name"],
                "source": "activities",
                "count": int(r["cnt"]),
                "input_tokens": None,
                "output_tokens": int(r["dev_tok"]) + int(r["sup_tok"]),
                "thinking_tokens": None,
                "cache_read_tokens": None,
                "cache_write_tokens": None,
                "cache_write_quality": "unavailable",
                "dev_tokens": int(r["dev_tok"]) if has_dev else None,
                "dev_tokens_quality": "reported" if has_dev else "unavailable",
                "supervision_tokens": int(r["sup_tok"]) if has_sup else None,
                "supervision_tokens_quality": "measured" if has_sup else "unavailable",
                "quality": q,
            })
    elif group == "iteration":
        it_where = "WHERE i.project_id = ?" if project_id else ""
        it_params = (project_id,) if project_id else ()
        rows = conn.execute(
            f"""
            SELECT i.iteration_id, i.project_id, p.name AS project_name, i.iter_num,
                   COUNT(d.dispatch_id) AS dispatches,
                   COALESCE(SUM(u.input_tokens), 0) AS in_tok,
                   COALESCE(SUM(u.output_tokens), 0) AS out_tok,
                   COALESCE(SUM(u.thinking_tokens), 0) AS think_tok,
                   COALESCE(SUM(u.cache_read_tokens), 0) AS cache_read,
                   COUNT(u.dispatch_id) AS agy_runs
            FROM iterations i
            JOIN projects p ON p.project_id = i.project_id
            LEFT JOIN dispatches d ON d.iteration_id = i.iteration_id AND COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
            LEFT JOIN agy_usage u ON u.dispatch_id = d.dispatch_id
            {it_where}
            GROUP BY i.iteration_id, i.project_id, p.name, i.iter_num
            ORDER BY p.name, i.iter_num
            """,
            it_params,
        ).fetchall()
        sup_rows = conn.execute(
            f"""
            SELECT iteration_id,
                   COALESCE(SUM(COALESCE(supervision_tokens, 0)), 0) AS sup_tok,
                   MAX(CASE WHEN supervision_tokens IS NOT NULL THEN 1 ELSE 0 END) AS has_sup
            FROM activities
            WHERE iteration_id IS NOT NULL {"AND project_id = ?" if project_id else ""}
            GROUP BY iteration_id
            """,
            it_params,
        ).fetchall()
        sup_map = {r["iteration_id"]: (int(r["sup_tok"]), bool(r["has_sup"])) for r in sup_rows}
        for r in rows:
            has_agy = int(r["agy_runs"]) > 0
            pdisp = disp_names.get(r["project_id"], r["project_name"])
            label = f"{pdisp}#iter{r['iter_num']}"
            items.append({
                "group_key": r["iteration_id"],
                "group_label": label,
                "project_id": r["project_id"],
                "iter_num": int(r["iter_num"]),
                "source": "agy",
                "dispatches": int(r["dispatches"]),
                "input_tokens": int(r["in_tok"]),
                "output_tokens": int(r["out_tok"]),
                "thinking_tokens": int(r["think_tok"]),
                "cache_read_tokens": int(r["cache_read"]),
                "cache_write_tokens": None,
                "cache_write_quality": "unavailable",
                "quality": "reported" if has_agy else "unavailable",
            })
            sup_tok, has_sup = sup_map.get(r["iteration_id"], (0, False))
            items.append({
                "group_key": r["iteration_id"],
                "group_label": label,
                "project_id": r["project_id"],
                "iter_num": int(r["iter_num"]),
                "source": "claude",
                "input_tokens": None,
                "output_tokens": sup_tok if has_sup else None,
                "thinking_tokens": None,
                "cache_read_tokens": None,
                "cache_write_tokens": None,
                "cache_write_quality": "unavailable",
                "quality": "measured" if has_sup else "unavailable",
            })

    overall_q = "unavailable"
    if any(it.get("quality") == "measured" for it in items):
        overall_q = "measured"
    elif any(it.get("quality") == "reported" for it in items):
        overall_q = "reported"
    return {"ok": True, "group": group, "project_id": project_id, "quality": overall_q, "items": items}


class DashboardConfig:
    """Configuration for the local read-only dashboard server."""

    def __init__(
        self,
        db_path,
        data_dir=None,
        transcript_roots=None,
        projects=None,
        runs_dir=None,
        guard_runs_dir=None,
        evidence_dir=None,
        host="127.0.0.1",
        port=0,
        idle_timeout_s=1200.0,
        refresh_cooldown_s=5.0,
        usage_fetcher=None,
    ):
        self.host = validate_bind_host(host)
        self.port = int(port)
        if self.port < 0 or self.port > 65535:
            raise ValueError(f"invalid port: {port!r}")
        self.db_path = os.path.abspath(db_path)
        self.data_dir = os.path.abspath(data_dir) if data_dir else None
        self.transcript_roots = list(transcript_roots or ())
        self.projects = list(projects or ())
        self.runs_dir = os.path.abspath(runs_dir) if runs_dir else None
        self.guard_runs_dir = os.path.abspath(guard_runs_dir) if guard_runs_dir else None
        if evidence_dir:
            self.evidence_dir = os.path.abspath(evidence_dir)
        elif self.data_dir:
            self.evidence_dir = os.path.abspath(os.path.join(self.data_dir, "evidence"))
        else:
            self.evidence_dir = os.path.abspath(os.path.join(os.path.dirname(self.db_path), "evidence"))
        self.idle_timeout_s = float(idle_timeout_s)
        self.refresh_cooldown_s = float(refresh_cooldown_s)
        self.usage_fetcher = usage_fetcher


class _DashboardHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        # Suppress noisy default stderr logging; structured errors stay internal.
        return

    def _add_security_headers(self, extra_headers=None):
        self.send_header("Content-Security-Policy", CSP_HEADER)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Connection", "close")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)

    def _send_bytes(self, status, content_type, body, extra_headers=None):
        payload = body if self.command != "HEAD" else b""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._add_security_headers(extra_headers=extra_headers)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def _send_json(self, status, obj, extra_headers=None):
        body = _json_bytes(obj)
        self._send_bytes(status, "application/json; charset=utf-8", body, extra_headers=extra_headers)

    def _check_transport_and_headers(self):
        # Strictly reject non-loopback peer address.
        peer_ip = self.client_address[0] if self.client_address else ""
        if peer_ip != "127.0.0.1":
            self._send_json(403, {"ok": False, "error": "non_loopback_peer_rejected"})
            return False

        port = self.server.server_port
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host_headers = self.headers.get_all("Host") or []
        if len(host_headers) != 1 or host_headers[0].strip().lower() not in allowed_hosts:
            self._send_json(403, {"ok": False, "error": "invalid_host_header"})
            return False

        allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        origin = self.headers.get("Origin")
        if origin is not None:
            if origin.strip().lower() not in allowed_origins:
                self._send_json(403, {"ok": False, "error": "invalid_origin_header"})
                return False

        referer = self.headers.get("Referer")
        if referer is not None:
            try:
                ref_parts = urllib.parse.urlsplit(referer.strip())
            except ValueError:
                self._send_json(403, {"ok": False, "error": "invalid_referer_header"})
                return False
            ref_origin = f"{ref_parts.scheme.lower()}://{ref_parts.netloc.lower()}"
            if ref_parts.scheme.lower() != "http" or ref_origin not in allowed_origins:
                self._send_json(403, {"ok": False, "error": "invalid_referer_header"})
                return False

        return True

    def _has_valid_cookie(self):
        raw_cookie = self.headers.get("Cookie")
        if not raw_cookie:
            return False
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw_cookie)
        except http.cookies.CookieError:
            return False
        morsel = jar.get(_COOKIE_NAME)
        if morsel is None:
            return False
        return hmac.compare_digest(morsel.value, self.server.session_secret)

    def _authenticate(self, parsed):
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        token_vals = qs.get("token")
        if self._has_valid_cookie():
            self.server.touch_activity()
            return True

        if token_vals and len(token_vals) == 1 and self.command == "GET":
            supplied = token_vals[0]
            if self.server.consume_one_time_token(supplied):
                self.server.touch_activity()
                clean_items = [(k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True) if k != "token"]
                clean_q = urllib.parse.urlencode(clean_items)
                clean_path = parsed.path or "/"
                if clean_q:
                    clean_path = f"{clean_path}?{clean_q}"
                cookie_hdr = f"{_COOKIE_NAME}={self.server.session_secret}; HttpOnly; SameSite=Strict; Path=/"
                self._send_bytes(
                    302,
                    "text/plain; charset=utf-8",
                    b"Redirecting...",
                    extra_headers={"Location": clean_path, "Set-Cookie": cookie_hdr},
                )
                return False

        self._send_json(401, {"ok": False, "error": "authentication_required"})
        return False

    def _handle_disallowed_method(self):
        if not self._check_transport_and_headers():
            return
        self._send_json(
            405,
            {"ok": False, "error": "method_not_allowed"},
            extra_headers={"Allow": "GET, HEAD"},
        )

    def send_error(self, code, message=None, explain=None):
        if code == 501:
            self._handle_disallowed_method()
            return
        self._send_json(int(code), {"ok": False, "error": str(message or f"http_{code}")})

    do_POST = _handle_disallowed_method
    do_PUT = _handle_disallowed_method
    do_DELETE = _handle_disallowed_method
    do_PATCH = _handle_disallowed_method
    do_OPTIONS = _handle_disallowed_method
    do_TRACE = _handle_disallowed_method
    do_CONNECT = _handle_disallowed_method

    def do_HEAD(self):
        self._handle_read()

    def do_GET(self):
        self._handle_read()

    def _handle_read(self):
        if not self._check_transport_and_headers():
            return

        parsed = urllib.parse.urlsplit(self.path)
        if _has_traversal_syntax(parsed.path):
            self._send_json(403, {"ok": False, "error": "path_traversal_refused"})
            return

        if not self._authenticate(parsed):
            return

        path = parsed.path or "/"
        if path == "/":
            self._send_bytes(200, "text/html; charset=utf-8", _INDEX_HTML)
            return

        if path in _STATIC_ASSETS:
            ctype, data = _STATIC_ASSETS[path]
            self._send_bytes(200, ctype, data)
            return

        if path == "/api/refresh":
            if self.command == "HEAD":
                self._send_json(405, {"ok": False, "error": "method_not_allowed"}, extra_headers={"Allow": "GET"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            q_val = (qs.get("quota") or ["0"])[0].strip().lower()
            include_quota = q_val in ("1", "true", "yes")
            status, payload, extra = self.server.run_refresh(include_quota=include_quota)
            self._send_json(status, payload, extra_headers=extra)
            return

        ev_m = _SHA256_RE.match(path)
        if ev_m:
            self._serve_evidence(ev_m.group(1).lower())
            return

        dl_m = _REPORT_DL_RE.match(path)
        if dl_m:
            self._serve_report_download(dl_m.group(1))
            return

        try:
            conn = open_readonly(self.server.config.db_path)
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"db_open_failed: {type(exc).__name__}"})
            return

        try:
            if path == "/api/overview":
                rep, _ = build_report_from_conn(conn, self.server.config.db_path)
                rep["projects_count"] = len(rep.get("projects") or ())
                cur_row = conn.execute("SELECT MAX(updated_utc) AS ts FROM ingest_cursors").fetchone()
                err_row = conn.execute("SELECT MAX(recorded_utc) AS ts FROM ingest_errors").fetchone()
                candidates = [
                    x for x in (
                        getattr(self.server, "last_refresh_utc", None),
                        cur_row["ts"] if cur_row else None,
                        err_row["ts"] if err_row else None,
                    ) if x
                ]
                last_ingest = max(candidates) if candidates else None
                rep["last_ingest_utc"] = last_ingest
                rep["last_ingest_quality"] = "measured" if last_ingest else "unavailable"
                rep["refresh_cooldown_s"] = self.server.config.refresh_cooldown_s
                rep["server_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
                self._send_json(200, rep)
                return

            if path == "/api/projects":
                rep, _ = build_report_from_conn(conn, self.server.config.db_path)
                projs = rep.get("projects") or []
                proj_meta = {
                    r["project_id"]: r
                    for r in conn.execute(
                        "SELECT project_id, primary_language, created_utc, last_used_utc FROM projects"
                    ).fetchall()
                }
                for p in projs:
                    meta = proj_meta.get(p["project_id"])
                    if meta is not None:
                        p["primary_language"] = meta["primary_language"]
                        p["created_utc"] = meta["created_utc"]
                        p["last_used_utc"] = meta["last_used_utc"]
                q = "measured" if any(p["quality"] == "measured" for p in projs) else ("declared" if projs else "unavailable")
                self._send_json(200, {"ok": True, "count": len(projs), "quality": q, "projects": projs})
                return

            pm = _PROJECT_RE.match(path)
            if pm:
                pid = pm.group(1).lower()
                prow = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
                if prow is None:
                    self._send_json(404, {"ok": False, "error": "project_not_found"})
                    return
                rep, _ = build_report_from_conn(conn, self.server.config.db_path, project_filter=None)
                match = next((p for p in rep["projects"] if p["project_id"] == pid), None)
                iters = [
                    {
                        "iteration_id": r["iteration_id"],
                        "iter_num": r["iter_num"],
                        "started_utc": r["started_utc"],
                        "ended_utc": r["ended_utc"],
                        "outcome": r["outcome"],
                        "correction_count": r["correction_count"],
                        "quality": r["quality"],
                    }
                    for r in conn.execute(
                        "SELECT * FROM iterations WHERE project_id = ? ORDER BY iter_num", (pid,)
                    ).fetchall()
                ]
                acts = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM activities WHERE project_id = ? ORDER BY recorded_utc DESC, activity_id",
                        (pid,),
                    ).fetchall()
                ]
                dispatches = _query_dispatches_list(conn, project_id=pid)["dispatches"]
                sessions = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT session_id, started_utc, ended_utc, claude_version, plugin_version, quality "
                        "FROM sessions WHERE project_id = ? ORDER BY COALESCE(started_utc, '') DESC, session_id",
                        (pid,),
                    ).fetchall()
                ]
                tr_cols = {r[1] for r in conn.execute("PRAGMA table_info(test_runs)").fetchall()}
                tr_role_sel = "role, recorded_utc, verified_ref," if "role" in tr_cols else "'supervisor_intermediate' AS role, NULL AS recorded_utc, NULL AS verified_ref,"
                test_runs = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT test_run_id, iteration_id, command, execution_kind, passed, failed, errors, skipped, "
                        f"duration_s, exit_code, {tr_role_sel} quality FROM test_runs WHERE project_id = ? "
                        "ORDER BY COALESCE(recorded_utc, '') DESC, test_run_id DESC",
                        (pid,),
                    ).fetchall()
                ]
                for tr in test_runs:
                    try:
                        tr["parts"] = [
                            dict(pr)
                            for pr in conn.execute(
                                "SELECT part_id, test_run_id, part_index, assembly, passed, failed, errors, skipped, "
                                "total, duration_s, quality FROM test_run_parts WHERE test_run_id = ? ORDER BY part_index ASC",
                                (tr["test_run_id"],),
                            ).fetchall()
                        ]
                    except sqlite3.OperationalError:
                        tr["parts"] = []
                final_verified_runs = [t for t in test_runs if t.get("role") == "final_verified"]
                final_verified_test_run = final_verified_runs[0] if final_verified_runs else None
                findings = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT finding_id, iteration_id, severity, category, origin, status, resolved_iteration_id, "
                        "file_ref, quality FROM findings WHERE project_id = ? ORDER BY finding_id DESC",
                        (pid,),
                    ).fetchall()
                ]
                interventions = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT intervention_id, iteration_id, kind, actor, reason, timestamp_utc, quality "
                        "FROM interventions WHERE project_id = ? ORDER BY COALESCE(timestamp_utc, '') DESC",
                        (pid,),
                    ).fetchall()
                ]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "project": {
                            **(match or {}),
                            "primary_language": prow["primary_language"],
                            "created_utc": prow["created_utc"],
                            "last_used_utc": prow["last_used_utc"],
                            "iterations": iters,
                            "activities": acts,
                            "dispatches_list": dispatches,
                            "sessions": sessions,
                            "test_runs": test_runs,
                            "final_verified_test_run": final_verified_test_run,
                            "final_verified_message": None if final_verified_test_run else "No final verified test result recorded",
                            "findings": findings,
                            "interventions": interventions,
                        },
                    },
                )
                return

            if path == "/api/live":
                qs = urllib.parse.parse_qs(parsed.query)
                proj_filter = (qs.get("project") or [None])[0]
                if proj_filter is not None and not proj_filter.strip():
                    proj_filter = None
                self._send_json(200, _query_live_state(conn, project_id=proj_filter))
                return

            if path == "/api/dispatches":
                qs = urllib.parse.parse_qs(parsed.query)
                proj_filter = (qs.get("project") or [None])[0]
                if proj_filter is not None and not proj_filter.strip():
                    proj_filter = None
                kind_filter = (qs.get("kind") or [None])[0]
                if kind_filter not in ("dispatch", "utility"):
                    kind_filter = None
                self._send_json(200, _query_dispatches_list(conn, project_id=proj_filter, kind=kind_filter))
                return

            if path == "/api/tokens":
                qs = urllib.parse.parse_qs(parsed.query)
                grp = (qs.get("group") or ["project"])[0] or "project"
                if grp not in ("project", "model", "phase", "iteration"):
                    self._send_json(400, {"ok": False, "error": "invalid_group_parameter"})
                    return
                proj_filter = (qs.get("project") or [None])[0]
                if proj_filter is not None and not proj_filter.strip():
                    proj_filter = None
                self._send_json(200, _query_tokens_grouped(conn, grp, project_id=proj_filter))
                return

            if path == "/api/quota":
                latest_info = _query_quota_latest(conn)
                disp_names = project_display_map(conn)
                consumption, snaps_by_pool = compute_quota_consumption(conn, disp_names, return_snaps=True)
                consumption_totals = summarize_quota_consumption(consumption, snaps_by_pool)
                q_cols = {r[1] for r in conn.execute("PRAGMA table_info(quota_snapshots)").fetchall()}
                role_sel = "snapshot_role, pair_key, iteration_num," if "snapshot_role" in q_cols else "'standalone' AS snapshot_role, NULL AS pair_key, NULL AS iteration_num,"
                rows = conn.execute(
                    f"""
                    SELECT snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining,
                           reset_utc, weekly_reset_utc, h5_reset_utc,
                           blocked, source_kind, attribution_status, {role_sel} quality
                    FROM quota_snapshots
                    ORDER BY captured_utc DESC, pool
                    LIMIT 100
                    """
                ).fetchall()
                snaps = [
                    {
                        "snapshot_id": r["snapshot_id"],
                        "captured_utc": r["captured_utc"],
                        "pool": r["pool"],
                        "weekly_remaining": r["weekly_remaining"],
                        "h5_remaining": r["h5_remaining"],
                        "reset_utc": r["reset_utc"] or r["h5_reset_utc"] or r["weekly_reset_utc"],
                        "weekly_reset_utc": r["weekly_reset_utc"] or r["reset_utc"],
                        "h5_reset_utc": r["h5_reset_utc"] or r["reset_utc"],
                        "blocked": bool(r["blocked"]),
                        "source_kind": r["source_kind"],
                        "attribution_status": r["attribution_status"],
                        "snapshot_role": r["snapshot_role"],
                        "pair_key": r["pair_key"],
                        "iteration_num": r["iteration_num"],
                        "quality": r["quality"],
                    }
                    for r in rows
                ]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "server_utc": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
                        "snapshots_total": latest_info["snapshots_total"],
                        "latest": latest_info["latest"],
                        "snapshots": snaps,
                        "consumption": consumption,
                        "consumption_totals": consumption_totals,
                        "caveat": QUOTA_CAVEAT,
                        "quality": latest_info["quality"],
                    },
                )
                return

            if path == "/api/ingest-errors":
                rows = conn.execute(
                    """
                    SELECT error_id, path_hash, redacted_path, file_name, source_kind,
                           error_kind, reason, line_count, recorded_utc, quality
                    FROM ingest_errors
                    ORDER BY recorded_utc DESC, file_name
                    """
                ).fetchall()
                errs = [dict(r) for r in rows]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "count": len(errs),
                        "quality": "measured" if errs else "unavailable",
                        "errors": errs,
                    },
                )
                return

            if path == "/api/reports":
                qs = urllib.parse.parse_qs(parsed.query)
                period = (qs.get("period") or ["all"])[0].strip().lower()
                if period not in VALID_PERIODS:
                    self._send_json(400, {"ok": False, "error": "invalid_period_parameter"})
                    return
                raw_proj = (qs.get("project") or ["all"])[0].strip()
                proj_id = None
                if raw_proj and raw_proj.lower() != "all":
                    proj_id = resolve_project_id(conn, raw_proj)
                    prow = conn.execute("SELECT project_id FROM projects WHERE project_id = ?", (proj_id,)).fetchone()
                    if prow is None:
                        self._send_json(404, {"ok": False, "error": "project_not_found"})
                        return
                payload = self.server.generate_report_artifacts(conn, period=period, project_id=proj_id)
                self._send_json(200, payload)
                return

            if path == "/api/models":
                qs = urllib.parse.parse_qs(parsed.query)
                proj_filter = (qs.get("project") or [None])[0]
                if proj_filter is not None and not proj_filter.strip():
                    proj_filter = None
                self._send_json(200, build_models_analytics_payload(conn, project_id=proj_filter))
                return

            if path == "/api/efficiency":
                qs = urllib.parse.parse_qs(parsed.query)
                proj_filter = (qs.get("project") or [None])[0]
                if proj_filter is not None and not proj_filter.strip():
                    proj_filter = None
                self._send_json(200, evaluate_efficiency_rules(conn, project_id=proj_filter))
                return

            if path == "/api/quality":
                qs = urllib.parse.parse_qs(parsed.query)
                proj_filter = (qs.get("project") or [None])[0]
                if proj_filter is not None and not proj_filter.strip():
                    proj_filter = None
                self._send_json(200, build_quality_payload(conn, project_id=proj_filter))
                return

            self._send_json(404, {"ok": False, "error": "not_found"})
        finally:
            conn.close()

    def _serve_evidence(self, sha256_hex_str):
        try:
            conn = open_readonly(self.server.config.db_path)
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"db_open_failed: {type(exc).__name__}"})
            return

        try:
            row = conn.execute(
                "SELECT sha256, media_type, redacted_label, stored_path, size_bytes, quality FROM evidence WHERE sha256 = ?",
                (sha256_hex_str,),
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            self._send_json(404, {"ok": False, "error": "evidence_not_found"})
            return

        stored = row["stored_path"]
        if not stored or not isinstance(stored, str):
            self._send_json(404, {"ok": False, "error": "evidence_path_missing"})
            return

        ev_root = os.path.realpath(self.server.config.evidence_dir)
        cand = stored if os.path.isabs(stored) else os.path.join(ev_root, stored)
        real_target = os.path.realpath(cand)

        try:
            inside = os.path.commonpath([ev_root, real_target]) == ev_root
        except ValueError:
            inside = False
        if not inside or real_target == ev_root:
            self._send_json(403, {"ok": False, "error": "evidence_path_outside_root"})
            return

        if not os.path.isfile(real_target):
            self._send_json(404, {"ok": False, "error": "evidence_file_not_found"})
            return

        with open(real_target, "rb") as fh:
            data = fh.read()
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != sha256_hex_str:
            self._send_json(403, {"ok": False, "error": "evidence_hash_mismatch"})
            return

        raw_mt = (row["media_type"] or "").split(";", 1)[0].strip().lower()
        ctype = _SAFE_EVIDENCE_MEDIA_TYPES.get(raw_mt, "application/octet-stream")
        safe_label = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(row["redacted_label"] or f"evidence-{sha256_hex_str[:12]}"))
        if not safe_label:
            safe_label = f"evidence-{sha256_hex_str[:12]}"
        self._send_bytes(
            200,
            ctype,
            data,
            extra_headers={
                "Content-Disposition": f'attachment; filename="{safe_label}"',
                "X-Evidence-SHA256": sha256_hex_str,
                "X-Telemetry-Quality": row["quality"],
            },
        )

    def _serve_report_download(self, opaque_id):
        meta = self.server.get_report_artifact(opaque_id)
        if meta is None:
            self._send_json(404, {"ok": False, "error": "report_artifact_not_found"})
            return

        root_real = os.path.realpath(self.server.report_temp_dir)
        target_real = os.path.realpath(meta["path"])
        try:
            inside = os.path.commonpath([root_real, target_real]) == root_real
        except ValueError:
            inside = False
        if not inside or target_real == root_real:
            self._send_json(403, {"ok": False, "error": "report_artifact_outside_root"})
            return
        if not os.path.isfile(target_real):
            self._send_json(404, {"ok": False, "error": "report_artifact_missing"})
            return

        with open(target_real, "rb") as fh:
            data = fh.read()
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(meta["filename"])) or "report"
        self._send_bytes(
            200,
            meta["content_type"],
            data,
            extra_headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
        )


class DashboardHTTPServer(http.server.ThreadingHTTPServer):
    """Strict 127.0.0.1 ThreadingHTTPServer with one-time token auth and idle auto-shutdown."""

    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, config):
        self.config = config
        validate_bind_host(config.host)
        self.one_time_token = secrets.token_urlsafe(32)
        self.session_secret = secrets.token_urlsafe(32)
        self._token_used = False
        self._auth_lock = threading.Lock()
        self._ingest_lock = threading.Lock()
        self._last_refresh_mono = None
        self.last_refresh_utc = None
        self._activity_lock = threading.Lock()
        self._last_activity_mono = time.monotonic()
        self._stop_event = threading.Event()
        self._report_lock = threading.Lock()
        self.report_temp_dir = tempfile.mkdtemp(prefix="agydash-reports-")
        self._report_artifacts = {}
        super().__init__((config.host, config.port), _DashboardHandler)

    @property
    def launch_url(self):
        return f"http://127.0.0.1:{self.server_port}/?token={self.one_time_token}"

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server_port}"

    def consume_one_time_token(self, candidate):
        if not isinstance(candidate, str) or not candidate:
            return False
        with self._auth_lock:
            if self._token_used:
                return False
            if hmac.compare_digest(candidate, self.one_time_token):
                self._token_used = True
                return True
            return False

    def touch_activity(self):
        with self._activity_lock:
            self._last_activity_mono = time.monotonic()

    def idle_elapsed(self):
        with self._activity_lock:
            return time.monotonic() - self._last_activity_mono

    def run_startup_ingest(self):
        with self._ingest_lock:
            res = ingest_all(
                db_path=self.config.db_path,
                data_dir=self.config.data_dir,
                transcript_roots=self.config.transcript_roots,
                projects=self.config.projects,
                runs_dir=self.config.runs_dir,
                guard_runs_dir=self.config.guard_runs_dir,
            )
            self._last_refresh_mono = time.monotonic()
            self.last_refresh_utc = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
            return res

    def _invoke_usage_fetcher(self):
        if callable(self.config.usage_fetcher):
            return self.config.usage_fetcher()
        tools_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        mod = importlib.import_module("agyctl")
        return mod.fetch_usage()

    def run_refresh(self, include_quota=False):
        with self._ingest_lock:
            now = time.monotonic()
            if self._last_refresh_mono is not None:
                elapsed = now - self._last_refresh_mono
                if elapsed < self.config.refresh_cooldown_s:
                    retry_after = max(1, int(round(self.config.refresh_cooldown_s - elapsed)))
                    return (
                        429,
                        {"ok": False, "error": "rate_limited", "retry_after_s": retry_after},
                        {"Retry-After": str(retry_after)},
                    )
            res = ingest_all(
                db_path=self.config.db_path,
                data_dir=self.config.data_dir,
                transcript_roots=self.config.transcript_roots,
                projects=self.config.projects,
                runs_dir=self.config.runs_dir,
                guard_runs_dir=self.config.guard_runs_dir,
            )
            if include_quota:
                try:
                    usage = self._invoke_usage_fetcher()
                except Exception as exc:
                    usage = {"status": "unknown", "error": f"{type(exc).__name__}: {exc}"}
                if isinstance(usage, dict) and usage.get("status") == "known" and usage.get("pools"):
                    try:
                        rec_info = record_live_usage_snapshot(self.config.db_path, usage)
                        res["quota_refresh"] = {
                            "ok": True,
                            "captured_utc": rec_info["captured_utc"],
                            "pools_recorded": rec_info["pools_recorded"],
                            "quality": "measured",
                        }
                    except Exception as exc:
                        res["quota_refresh"] = {
                            "ok": False,
                            "error": f"snapshot record failed: {type(exc).__name__}: {exc}",
                        }
                else:
                    err_msg = (usage or {}).get("error") if isinstance(usage, dict) else "usage fetch failed"
                    res["quota_refresh"] = {
                        "ok": False,
                        "error": redact_text(str(err_msg or "usage status unknown")),
                        "attempts": (usage or {}).get("attempts") if isinstance(usage, dict) else None,
                    }
            self._last_refresh_mono = time.monotonic()
            self.last_refresh_utc = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
            return 200, res, None

    def start_idle_watchdog(self):
        if self.config.idle_timeout_s <= 0:
            return None

        def _watch():
            poll = min(0.5, max(0.05, self.config.idle_timeout_s / 5.0))
            while not self._stop_event.wait(poll):
                if self.idle_elapsed() >= self.config.idle_timeout_s:
                    self._stop_event.set()
                    try:
                        self.shutdown()
                    except Exception:
                        pass
                    return

        t = threading.Thread(target=_watch, name="dashboard-idle-watchdog", daemon=True)
        t.start()
        return t

    def get_report_artifact(self, opaque_id):
        with self._report_lock:
            item = self._report_artifacts.get(opaque_id)
            return dict(item) if item is not None else None

    def generate_report_artifacts(self, conn, period="all", project_id=None):
        rep = build_period_report(conn, self.config.db_path, period=period, project_id=project_id)
        with self._report_lock:
            os.makedirs(self.report_temp_dir, exist_ok=True)
            gen_dir = tempfile.mkdtemp(prefix="gen-", dir=self.report_temp_dir)

            files_spec = [
                ("Markdown (.md)", "md", "report.md", "text/markdown; charset=utf-8", render_report_markdown(rep).encode("utf-8")),
                ("HTML (.html)", "html", "report.html", "text/html; charset=utf-8", render_report_html(rep).encode("utf-8")),
                ("JSON (.json)", "json", "report.json", "application/json; charset=utf-8", (json.dumps(rep, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")),
            ]
            for csv_name, csv_text in sorted(render_report_csv_tables(rep).items()):
                files_spec.append((f"CSV: {csv_name}", "csv", csv_name, "text/csv; charset=utf-8", csv_text.encode("utf-8")))

            downloads = []
            for label, fmt, fname, ctype, raw_bytes in files_spec:
                fpath = os.path.join(gen_dir, fname)
                with open(fpath, "wb") as fh:
                    fh.write(raw_bytes)
                oid = secrets.token_urlsafe(18)
                self._report_artifacts[oid] = {"path": fpath, "filename": fname, "content_type": ctype}
                downloads.append({
                    "id": oid,
                    "label": label,
                    "format": fmt,
                    "filename": fname,
                    "size_bytes": len(raw_bytes),
                    "url": f"/api/reports/download/{oid}",
                })

            evidence_error = None
            if project_id is not None:
                zip_name = f"evidence-{project_id[:8]}.zip"
                zip_path = os.path.join(gen_dir, zip_name)
                exp_res, exp_rc = export_evidence_zip_from_conn(
                    conn,
                    self.config.db_path,
                    project_id=project_id,
                    out_zip_path=zip_path,
                    evidence_dir=self.config.evidence_dir,
                    period=period,
                )
                if exp_rc == 0 and os.path.isfile(zip_path):
                    oid = secrets.token_urlsafe(18)
                    self._report_artifacts[oid] = {
                        "path": zip_path,
                        "filename": zip_name,
                        "content_type": "application/zip",
                    }
                    downloads.append({
                        "id": oid,
                        "label": "Evidence Bundle (.zip + SHA256SUMS)",
                        "format": "zip",
                        "filename": zip_name,
                        "size_bytes": os.path.getsize(zip_path),
                        "sha256": exp_res.get("zip_sha256"),
                        "url": f"/api/reports/download/{oid}",
                    })
                else:
                    evidence_error = exp_res.get("error") or "evidence_export_failed"

            return {
                "ok": True,
                "report": rep,
                "downloads": downloads,
                "evidence_error": evidence_error,
            }

    def stop(self):
        self._stop_event.set()
        try:
            self.shutdown()
        except Exception:
            pass
        try:
            self.server_close()
        except Exception:
            pass
        with self._report_lock:
            self._report_artifacts.clear()
            if self.report_temp_dir and os.path.isdir(self.report_temp_dir):
                shutil.rmtree(self.report_temp_dir, ignore_errors=True)


def create_dashboard_server(config, run_ingest=True):
    """Create a DashboardHTTPServer, optionally running the startup ingest first."""
    srv = DashboardHTTPServer(config)
    if run_ingest:
        srv.run_startup_ingest()
    return srv


def serve_dashboard(
    db_path,
    data_dir=None,
    transcript_roots=None,
    projects=None,
    runs_dir=None,
    guard_runs_dir=None,
    evidence_dir=None,
    host="127.0.0.1",
    port=0,
    idle_timeout_s=1200.0,
    refresh_cooldown_s=5.0,
    no_browser=False,
    out_stream=None,
    usage_fetcher=None,
):
    """Start the local dashboard server, print its URL, open browser, and serve until idle/Ctrl+C."""
    cfg = DashboardConfig(
        db_path=db_path,
        data_dir=data_dir,
        transcript_roots=transcript_roots,
        projects=projects,
        runs_dir=runs_dir,
        guard_runs_dir=guard_runs_dir,
        evidence_dir=evidence_dir,
        host=host,
        port=port,
        idle_timeout_s=idle_timeout_s,
        refresh_cooldown_s=refresh_cooldown_s,
        usage_fetcher=usage_fetcher,
    )
    srv = create_dashboard_server(cfg, run_ingest=True)
    stream = out_stream or sys.stdout
    url = srv.launch_url
    print(f"antigravity-dev dashboard: {url}", file=stream, flush=True)
    print(f"db (read-only): {redact_text(cfg.db_path)} | idle_timeout={int(cfg.idle_timeout_s)}s", file=stream, flush=True)
    if not no_browser:
        try:
            webbrowser.open(url, new=2)
        except Exception:
            pass
    srv.start_idle_watchdog()
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0
