"""CLI dispatch helpers for `agyctl telemetry ingest|report|export-evidence|where`."""

import json
import os
import sys

sys.dont_write_bytecode = True

from .analytics import compute_model_advice
from .export import (
    build_period_report,
    export_evidence_zip,
    render_report_html,
    render_report_markdown,
    resolve_project_id,
    write_report_files,
)
from .ingest import ingest_all
from .redact import redact_text
from .report import build_report, format_report_text
from .schema import connect, get_schema_version, resolve_db_path


def _emit(payload, rc=0, as_json=True, text_formatter=None):
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(text_formatter(payload) if text_formatter else json.dumps(payload, indent=2, ensure_ascii=False))
    return rc


def run_where(db_override=None, data_dir=None, data_dir_source=None, runs_dir=None, guard_runs_dir=None, as_json=False):
    db_path = resolve_db_path(db_override=db_override, resolved_data_dir=data_dir)
    db_exists = os.path.isfile(db_path)
    schema_ver = None
    if db_exists:
        try:
            conn = connect(db_path, auto_migrate=False)
            try:
                schema_ver = get_schema_version(conn)
            finally:
                conn.close()
        except Exception:
            schema_ver = None
    payload = {
        "ok": True,
        "db_path": redact_text(db_path),
        "db_exists": db_exists,
        "schema_version": schema_ver,
        "data_dir": redact_text(data_dir) if data_dir else None,
        "data_dir_source": data_dir_source,
        "runs_dir": redact_text(runs_dir) if runs_dir else None,
        "guard_runs_dir": redact_text(guard_runs_dir) if guard_runs_dir else None,
    }

    def _fmt(d):
        return "\n".join([
            f"db_path: {d['db_path']} (exists={d['db_exists']}, schema_version={d['schema_version']})",
            f"data_dir: {d['data_dir'] or '-'} (source={d['data_dir_source'] or '-'})",
            f"runs_dir: {d['runs_dir'] or '-'}",
            f"guard_runs_dir: {d['guard_runs_dir'] or '-'}",
        ])

    return _emit(payload, 0, as_json=as_json, text_formatter=_fmt)


def run_ingest(
    db_override=None,
    data_dir=None,
    transcript_roots=None,
    projects=None,
    runs_dir=None,
    guard_runs_dir=None,
    as_json=False,
):
    db_path = resolve_db_path(db_override=db_override, resolved_data_dir=data_dir)
    res = ingest_all(
        db_path=db_path,
        data_dir=data_dir,
        transcript_roots=transcript_roots,
        projects=projects,
        runs_dir=runs_dir,
        guard_runs_dir=guard_runs_dir,
    )

    def _fmt(d):
        ins = ", ".join(f"{k}={v}" for k, v in d["rows_inserted"].items() if v) or "none"
        upd = ", ".join(f"{k}={v}" for k, v in d["rows_updated"].items() if v) or "none"
        unc = ", ".join(f"{k}={v}" for k, v in d["rows_unchanged"].items() if v) or "none"
        lines = [
            f"Telemetry Ingest OK (db: {d['db_path']})",
            f"  files: scanned={d['files_scanned']} skipped_unchanged={d['files_skipped_unchanged']} malformed_files={d['malformed_files']} malformed_lines={d['malformed_lines']}",
            f"  rows_inserted ({d['totals']['inserted']}): {ins}",
            f"  rows_updated ({d['totals']['updated']}): {upd}",
            f"  rows_unchanged ({d['totals']['unchanged']}): {unc}",
        ]
        for mf in d.get("malformed_file_details") or ():
            lines.append(f"  malformed_file: {mf['name']} ({mf['source_kind']}) - {mf['reason']}")
        return "\n".join(lines)

    return _emit(res, 0, as_json=as_json, text_formatter=_fmt)


def run_report(
    db_override=None,
    data_dir=None,
    project_filter=None,
    period="all",
    report_format=None,
    out_dir=None,
    now_utc=None,
    as_json=False,
):
    db_path = resolve_db_path(db_override=db_override, resolved_data_dir=data_dir)
    p_norm = (period or "all").strip().lower()
    fmt_norm = report_format.strip().lower() if isinstance(report_format, str) and report_format.strip() else None

    # Legacy invocation: no --format, no --out, default period 'all'
    if fmt_norm is None and out_dir is None and p_norm == "all" and now_utc is None:
        pf = None if (project_filter and str(project_filter).strip().lower() == "all") else project_filter
        rep, rc = build_report(db_path=db_path, project_filter=pf)
        return _emit(rep, rc, as_json=as_json, text_formatter=format_report_text)

    abs_db = os.path.abspath(db_path)
    if not os.path.isfile(abs_db):
        err = {
            "ok": False,
            "error": "telemetry database not found; run agyctl telemetry ingest first",
            "db_path": redact_text(abs_db),
        }
        return _emit(err, 2, as_json=as_json, text_formatter=lambda d: f"error: {d['error']}")

    if fmt_norm == "csv" and not out_dir:
        err = {"ok": False, "error": "--out <dir> is required when --format csv"}
        return _emit(err, 2, as_json=as_json, text_formatter=lambda d: f"error: {d['error']}")

    conn = connect(abs_db, auto_migrate=True)
    try:
        pid = resolve_project_id(conn, project_filter)
        rep = build_period_report(
            conn,
            abs_db,
            period=p_norm,
            project_id=pid,
            now_utc=now_utc,
            deterministic=bool(now_utc is not None),
        )
    finally:
        conn.close()

    eff_fmt = fmt_norm or ("json" if as_json else "md")
    if out_dir:
        written = write_report_files(rep, eff_fmt, out_dir)
        payload = {
            "ok": True,
            "period": rep["period"],
            "project_id": rep["project_id"],
            "format": eff_fmt,
            "out_dir": redact_text(os.path.abspath(out_dir)),
            "files": [redact_text(p) for p in written],
        }
        return _emit(
            payload,
            0,
            as_json=as_json,
            text_formatter=lambda d: "\n".join([f"Wrote {d['format']} report ({d['period']}):"] + [f"  {f}" for f in d["files"]]),
        )

    if as_json or eff_fmt == "json":
        return _emit(rep, 0, as_json=True)
    if eff_fmt == "md":
        print(render_report_markdown(rep))
        return 0
    if eff_fmt == "html":
        print(render_report_html(rep))
        return 0
    return 2


def run_export_evidence(
    db_override=None,
    data_dir=None,
    project_id=None,
    out_zip=None,
    evidence_dir=None,
    period="all",
    as_json=False,
):
    db_path = resolve_db_path(db_override=db_override, resolved_data_dir=data_dir)
    ev_dir = evidence_dir or (os.path.join(data_dir, "evidence") if data_dir else None)
    res, rc = export_evidence_zip(
        db_path=db_path,
        project_id=project_id,
        out_zip_path=out_zip,
        evidence_dir=ev_dir,
        period=period,
    )

    def _fmt(d):
        if not d.get("ok"):
            return f"error: {d.get('error') or 'export failed'}"
        return (
            f"Exported evidence ZIP: {d['out_zip']} "
            f"(files={d['files_count']}, evidence={d['evidence_count']}, sha256={d['zip_sha256']})"
        )

    return _emit(res, rc, as_json=as_json, text_formatter=_fmt)


def run_model_advice(
    db_override=None,
    data_dir=None,
    project_filter=None,
    category=None,
    risk_class=None,
    size_band=None,
    policy_path=None,
    as_json=False,
):
    db_path = resolve_db_path(db_override=db_override, resolved_data_dir=data_dir)
    abs_db = os.path.abspath(db_path)
    if not os.path.isfile(abs_db):
        err = {
            "ok": False,
            "error": "telemetry database not found; run agyctl telemetry ingest first",
            "db_path": redact_text(abs_db),
        }
        return _emit(err, 2, as_json=as_json, text_formatter=lambda d: f"error: {d['error']}")

    conn = connect(abs_db, auto_migrate=True)
    try:
        pid = resolve_project_id(conn, project_filter)
        res = compute_model_advice(
            conn,
            policy_path=policy_path,
            project_id=pid,
            category=category,
            risk_class=risk_class,
            size_band=size_band,
        )
    finally:
        conn.close()

    def _fmt(d):
        approval_status = d.get("policy_approval_status") or "proposed policy - not approved by the user"
        lines = [
            f"Model Advice (SUGGESTIONS ONLY, config_modified=False, policy={d.get('policy_version')}, {approval_status})",
        ]
        if not d.get("advice"):
            lines.append("  (no activity slices recorded)")
            return "\n".join(lines)
        for item in d["advice"]:
            reasons = "; ".join(item.get("reasons") or [])
            lines.append(
                f"  - [{item['task_category']}/{item['risk_class']}/{item['size_band']}] "
                f"n={item['sample_size']} ({item['data_status']}) "
                f"policy={item['current_policy_model']} -> suggested={item['recommended_model']} "
                f"action={item['action']} ({reasons})"
            )
        return "\n".join(lines)

    return _emit(res, 0, as_json=as_json, text_formatter=_fmt)
