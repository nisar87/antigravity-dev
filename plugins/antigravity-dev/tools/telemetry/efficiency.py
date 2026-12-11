"""Deterministic efficiency intelligence rules with documented thresholds and evidence links (stdlib only)."""

import datetime
import json
import sys

sys.dont_write_bytecode = True

from .redact import redact_text
from .report import project_display_map

# Documented deterministic thresholds for every rule
THRESHOLDS = {
    "EFF-01": {"responses_warn": 12, "responses_high": 25},
    "EFF-02": {"min_repeats": 3},
    "EFF-03": {"min_short_responses": 4, "max_output_tokens": 60, "max_gap_s": 90.0},
    "EFF-04": {"min_session_responses": 5, "avg_cache_read_warn": 120000, "max_cache_read_warn": 250000},
    "EFF-05": {"corrections_warn": 2, "corrections_high": 3},
    "EFF-06": {"disagreement_flag": 1},
    "EFF-07": {"guarded": 0},
    "EFF-08": {"min_total_calls": 4, "utility_ratio_warn": 0.35},
    "EFF-09": {"idle_gap_min_s": 1800.0, "idle_gap_high_s": 3600.0, "session_boundary_max_s": 14400.0},
}

RULES_CATALOG = [
    {
        "rule_id": "EFF-01",
        "name": "Supervisor responses per iteration",
        "threshold": "> 12 responses per iteration (> 25 high)",
        "default_severity": "medium",
        "description": "High supervisor turn count within an iteration suggests excessive back-and-forth or manual polling.",
    },
    {
        "rule_id": "EFF-02",
        "name": "Repeated identical tool commands",
        "threshold": ">= 3 identical command hashes in one session",
        "default_severity": "medium",
        "description": "Repeated identical tool invocations in the same session indicate retry loops or redundant reads.",
    },
    {
        "rule_id": "EFF-03",
        "name": "Polling patterns during dispatch wait",
        "threshold": ">= 4 short responses (< 60 output tokens, <= 90s gap) during a dispatch",
        "default_severity": "medium",
        "description": "Frequent short supervisor responses while a dispatch is running indicate manual sleep/status polling.",
    },
    {
        "rule_id": "EFF-04",
        "name": "Unusually high cache reads per response",
        "threshold": "> 120,000 avg cache read tokens/response (session >= 5 responses) or > 250,000 peak",
        "default_severity": "medium",
        "description": "Very large context cache reads per supervisor turn inflate latency and token overhead.",
    },
    {
        "rule_id": "EFF-05",
        "name": "Iterations needing > 1 correction",
        "threshold": "correction_count > 1 (>= 3 high)",
        "default_severity": "medium",
        "description": "Multiple correction loops on the same iteration indicate unclear brief or insufficient model tier.",
    },
    {
        "rule_id": "EFF-06",
        "name": "Wrapper / guard disagreements",
        "threshold": "disagreement_flag == 1",
        "default_severity": "high",
        "description": "Wrapper state/exit/end time disagreed with authoritative agy-guard.exe process telemetry.",
    },
    {
        "rule_id": "EFF-07",
        "name": "Unguarded dispatches",
        "threshold": "guarded == 0 (wrapper argv0 != agy-guard.exe)",
        "default_severity": "high",
        "description": "Developer CLI executed without Job-Object guard isolation and environment scrubbing.",
    },
    {
        "rule_id": "EFF-08",
        "name": "Utility calls ratio",
        "threshold": "utility_calls / total_calls > 0.35 (when total_calls >= 4)",
        "default_severity": "low",
        "description": "High fraction of utility/quota probe invocations relative to real coding dispatches.",
    },
    {
        "rule_id": "EFF-09",
        "name": "Idle gaps inside active sessions",
        "threshold": "> 1800s (30m) and <= 14400s (4h) between consecutive session responses (> 3600s medium)",
        "default_severity": "low",
        "description": "Long intra-session pauses increase cache expiry and total wall-clock delivery time.",
    },
]


def _parse_ts(val):
    if not val or not isinstance(val, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(val.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _add_finding(
    findings,
    rule_id,
    severity,
    title,
    summary,
    observed_value,
    threshold_text,
    project_id,
    project_name,
    evidence_route,
    evidence_refs,
    quality="measured",
):
    findings.append({
        "rule_id": rule_id,
        "severity": severity,
        "title": title,
        "summary": redact_text(summary),
        "observed_value": observed_value,
        "threshold": threshold_text,
        "project_id": project_id,
        "project_name": redact_text(project_name or "global"),
        "evidence_route": evidence_route,
        "evidence_refs": [redact_text(str(x)) for x in (evidence_refs or [])],
        "quality": quality,
    })


def evaluate_efficiency_rules(conn, project_id=None):
    """Run all 9 deterministic efficiency rules and return findings + documented rule catalog."""
    disp_names = project_display_map(conn)
    findings = []

    p_where = "WHERE project_id = ?" if project_id is not None else ""
    p_params = (project_id,) if project_id is not None else ()

    # EFF-01: Supervisor responses per iteration
    act_rows = conn.execute(
        f"""
        SELECT activity_id, project_id, iteration_id, supervision_responses,
               brief_utc, verdict_utc, quality
        FROM activities
        {p_where}
        """,
        p_params,
    ).fetchall()
    for r in act_rows:
        pid = r["project_id"]
        pname = disp_names.get(pid, pid or "global")
        cnt = r["supervision_responses"]
        if cnt is None and pid and r["brief_utc"] and r["verdict_utc"]:
            crow = conn.execute(
                "SELECT COUNT(*) AS cnt FROM claude_responses WHERE project_id = ? AND timestamp_utc >= ? AND timestamp_utc <= ?",
                (pid, r["brief_utc"], r["verdict_utc"]),
            ).fetchone()
            cnt = int(crow["cnt"]) if crow else 0
        if cnt is not None and int(cnt) > THRESHOLDS["EFF-01"]["responses_warn"]:
            sev = "high" if int(cnt) > THRESHOLDS["EFF-01"]["responses_high"] else "medium"
            _add_finding(
                findings,
                "EFF-01",
                sev,
                "High supervisor responses per iteration",
                f"{pname}: {cnt} supervisor responses in iteration window (threshold > {THRESHOLDS['EFF-01']['responses_warn']}).",
                int(cnt),
                f"> {THRESHOLDS['EFF-01']['responses_warn']} responses",
                pid,
                pname,
                f"#project/{pid}" if pid else "#tokens",
                [r["iteration_id"] or r["activity_id"]],
                quality="measured",
            )

    # EFF-02: Repeated identical tool commands (from hashed tool inputs per session)
    sess_rows = conn.execute(
        f"""
        SELECT session_id, project_id, command_hashes_json
        FROM claude_responses
        {p_where}
        """,
        p_params,
    ).fetchall()
    cmds_by_sess = {}
    sess_proj = {}
    for r in sess_rows:
        sid = r["session_id"]
        sess_proj[sid] = r["project_id"]
        try:
            hashes = json.loads(r["command_hashes_json"] or "[]")
        except ValueError:
            hashes = []
        if isinstance(hashes, list):
            counts = cmds_by_sess.setdefault(sid, {})
            for h in hashes:
                if h:
                    counts[h] = counts.get(h, 0) + 1
    for sid, counts in sorted(cmds_by_sess.items()):
        top = [(h, c) for h, c in counts.items() if c >= THRESHOLDS["EFF-02"]["min_repeats"]]
        if top:
            top.sort(key=lambda kv: (-kv[1], kv[0]))
            best_h, best_c = top[0]
            pid = sess_proj.get(sid)
            pname = disp_names.get(pid, pid or "global")
            _add_finding(
                findings,
                "EFF-02",
                "medium",
                "Repeated identical tool commands",
                f"{pname}: identical tool command hash {best_h[:10]} repeated {best_c} times in session {sid[:16]}.",
                best_c,
                f">= {THRESHOLDS['EFF-02']['min_repeats']} identical commands",
                pid,
                pname,
                "#tokens",
                [f"session:{sid[:16]}", f"cmd:{best_h[:12]}"],
                quality="measured",
            )

    # EFF-03: Polling patterns during dispatch wait
    disp_rows = conn.execute(
        f"""
        SELECT dispatch_id, project_id, run_id,
               COALESCE(guard_started_utc, wrapper_started_utc) AS st_utc,
               COALESCE(guard_ended_utc, wrapper_ended_utc) AS en_utc,
               disagreement_flag, disagreement_reason, guarded, security_flag, security_reason,
               COALESCE(dispatch_kind, 'dispatch') AS dispatch_kind, quality
        FROM dispatches
        {p_where}
        """,
        p_params,
    ).fetchall()
    for d in disp_rows:
        if d["dispatch_kind"] != "dispatch":
            continue
        pid = d["project_id"]
        pname = disp_names.get(pid, pid or "global")
        st_utc, en_utc = d["st_utc"], d["en_utc"]
        if pid and st_utc and en_utc:
            c_in = conn.execute(
                """
                SELECT request_id, timestamp_utc, output_tokens, has_tool_use
                FROM claude_responses
                WHERE project_id = ? AND timestamp_utc >= ? AND timestamp_utc <= ?
                ORDER BY timestamp_utc ASC
                """,
                (pid, st_utc, en_utc),
            ).fetchall()
            short_streak = 0
            max_streak = 0
            prev_ts = None
            for cr in c_in:
                ts = _parse_ts(cr["timestamp_utc"])
                is_short = int(cr["output_tokens"] or 0) < THRESHOLDS["EFF-03"]["max_output_tokens"]
                if is_short and (prev_ts is None or (ts is not None and (ts - prev_ts) <= THRESHOLDS["EFF-03"]["max_gap_s"])):
                    short_streak += 1
                    max_streak = max(max_streak, short_streak)
                elif is_short:
                    short_streak = 1
                else:
                    short_streak = 0
                prev_ts = ts
            if max_streak >= THRESHOLDS["EFF-03"]["min_short_responses"]:
                _add_finding(
                    findings,
                    "EFF-03",
                    "medium",
                    "Polling pattern during dispatch wait",
                    f"{pname}: {max_streak} consecutive short responses (< {THRESHOLDS['EFF-03']['max_output_tokens']} output tokens) during dispatch {d['run_id'] or d['dispatch_id']}.",
                    max_streak,
                    f">= {THRESHOLDS['EFF-03']['min_short_responses']} short responses",
                    pid,
                    pname,
                    "#dispatches",
                    [d["run_id"] or d["dispatch_id"]],
                    quality="measured",
                )

        # EFF-06: Wrapper / guard disagreements
        if int(d["disagreement_flag"] or 0) == 1:
            _add_finding(
                findings,
                "EFF-06",
                "high",
                "Wrapper vs guard disagreement",
                f"{pname}: {d['disagreement_reason'] or 'wrapper disagreed with guard'} ({d['run_id'] or d['dispatch_id']}).",
                1,
                "disagreement_flag == 1",
                pid,
                pname,
                "#dispatches",
                [d["run_id"] or d["dispatch_id"]],
                quality=d["quality"] or "measured",
            )

        # EFF-07: Unguarded dispatches
        if d["guarded"] == 0 or int(d["security_flag"] or 0) == 1:
            _add_finding(
                findings,
                "EFF-07",
                "high",
                "Unguarded dispatch detected",
                f"{pname}: {d['security_reason'] or 'executed without agy-guard.exe'} ({d['run_id'] or d['dispatch_id']}).",
                1,
                "guarded == 0",
                pid,
                pname,
                "#dispatches",
                [d["run_id"] or d["dispatch_id"]],
                quality=d["quality"] or "reported",
            )

    # EFF-04: Unusually high cache reads per response
    cache_rows = conn.execute(
        f"""
        SELECT session_id, project_id,
               COUNT(*) AS cnt,
               AVG(cache_read_tokens) AS avg_cr,
               MAX(cache_read_tokens) AS max_cr
        FROM claude_responses
        {p_where}
        GROUP BY session_id, project_id
        """,
        p_params,
    ).fetchall()
    for r in cache_rows:
        cnt = int(r["cnt"] or 0)
        avg_cr = float(r["avg_cr"] or 0.0)
        max_cr = int(r["max_cr"] or 0)
        if (cnt >= THRESHOLDS["EFF-04"]["min_session_responses"] and avg_cr > THRESHOLDS["EFF-04"]["avg_cache_read_warn"]) or (
            max_cr > THRESHOLDS["EFF-04"]["max_cache_read_warn"]
        ):
            pid = r["project_id"]
            pname = disp_names.get(pid, pid or "global")
            _add_finding(
                findings,
                "EFF-04",
                "medium",
                "High cache read tokens per response",
                f"{pname}: session {r['session_id'][:16]} avg cache read {round(avg_cr):,}/response (peak {max_cr:,}).",
                round(avg_cr),
                f"> {THRESHOLDS['EFF-04']['avg_cache_read_warn']:,} avg or > {THRESHOLDS['EFF-04']['max_cache_read_warn']:,} peak",
                pid,
                pname,
                "#tokens",
                [f"session:{r['session_id'][:16]}"],
                quality="measured",
            )

    # EFF-05: Iterations needing > 1 correction
    it_rows = conn.execute(
        f"""
        SELECT iteration_id, project_id, iter_num, correction_count, quality
        FROM iterations
        WHERE correction_count > 1 {"AND project_id = ?" if project_id is not None else ""}
        """,
        p_params,
    ).fetchall()
    for r in it_rows:
        pid = r["project_id"]
        pname = disp_names.get(pid, pid or "global")
        cc = int(r["correction_count"])
        sev = "high" if cc >= THRESHOLDS["EFF-05"]["corrections_high"] else "medium"
        _add_finding(
            findings,
            "EFF-05",
            sev,
            "Iteration needed multiple corrections",
            f"{pname}: iteration {r['iter_num']} recorded {cc} corrections (threshold > 1).",
            cc,
            "> 1 correction",
            pid,
            pname,
            "#quality",
            [r["iteration_id"]],
            quality=r["quality"] or "reported",
        )

    # EFF-08: Utility calls ratio per project
    util_counts = {}
    for d in disp_rows:
        pid = d["project_id"]
        ent = util_counts.setdefault(pid, {"dispatch": 0, "utility": 0})
        if d["dispatch_kind"] == "utility":
            ent["utility"] += 1
        else:
            ent["dispatch"] += 1
    for pid, counts in sorted(util_counts.items(), key=lambda kv: str(kv[0] or "")):
        tot = counts["dispatch"] + counts["utility"]
        if tot >= THRESHOLDS["EFF-08"]["min_total_calls"]:
            ratio = counts["utility"] / tot
            if ratio > THRESHOLDS["EFF-08"]["utility_ratio_warn"]:
                pname = disp_names.get(pid, pid or "global")
                _add_finding(
                    findings,
                    "EFF-08",
                    "low",
                    "High utility call ratio",
                    f"{pname}: {counts['utility']}/{tot} ({ratio:.1%}) calls were utility/quota probes.",
                    round(ratio, 4),
                    f"> {THRESHOLDS['EFF-08']['utility_ratio_warn']:.0%} utility calls",
                    pid,
                    pname,
                    "#dispatches",
                    [f"utility={counts['utility']}", f"total={tot}"],
                    quality="measured",
                )

    # EFF-09: Idle gaps within active sessions
    resp_ts_rows = conn.execute(
        f"""
        SELECT session_id, project_id, timestamp_utc, request_id
        FROM claude_responses
        WHERE timestamp_utc IS NOT NULL {"AND project_id = ?" if project_id is not None else ""}
        ORDER BY session_id, timestamp_utc ASC
        """,
        p_params,
    ).fetchall()
    prev_sid = None
    prev_t = None
    for r in resp_ts_rows:
        sid = r["session_id"]
        ts = _parse_ts(r["timestamp_utc"])
        if sid == prev_sid and prev_t is not None and ts is not None:
            gap = ts - prev_t
            if THRESHOLDS["EFF-09"]["idle_gap_min_s"] < gap <= THRESHOLDS["EFF-09"]["session_boundary_max_s"]:
                pid = r["project_id"]
                pname = disp_names.get(pid, pid or "global")
                sev = "medium" if gap > THRESHOLDS["EFF-09"]["idle_gap_high_s"] else "low"
                _add_finding(
                    findings,
                    "EFF-09",
                    sev,
                    "Intra-session idle gap detected",
                    f"{pname}: {int(gap)}s idle gap in session {sid[:16]} before {r['timestamp_utc']}.",
                    round(gap, 1),
                    f"> {int(THRESHOLDS['EFF-09']['idle_gap_min_s'])}s and <= {int(THRESHOLDS['EFF-09']['session_boundary_max_s'])}s",
                    pid,
                    pname,
                    "#live",
                    [f"session:{sid[:16]}", r["timestamp_utc"]],
                    quality="measured",
                )
        prev_sid = sid
        prev_t = ts

    sev_rank = {"high": 0, "medium": 1, "low": 2, "info": 3}
    findings.sort(key=lambda f: (sev_rank.get(f["severity"], 9), f["rule_id"], f["project_name"]))

    by_sev = {"high": 0, "medium": 0, "low": 0}
    for f in findings:
        if f["severity"] in by_sev:
            by_sev[f["severity"]] += 1

    return {
        "ok": True,
        "project_id": project_id,
        "count": len(findings),
        "by_severity": by_sev,
        "findings": findings,
        "rules_catalog": RULES_CATALOG,
        "thresholds": THRESHOLDS,
        "quality": "measured" if findings else "unavailable",
    }
