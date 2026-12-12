"""Read-only telemetry reporting (stdlib only, zero network, zero model calls)."""

import datetime
import os
import sys

sys.dont_write_bytecode = True

from .redact import project_hash, redact_text
from .schema import connect, get_schema_version

QUOTA_CAVEAT = "Account-wide (may include other usage)"


def _parse_utc_dt(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime.datetime):
        dt = val
        return dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt.astimezone(datetime.timezone.utc)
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
            return dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt.astimezone(datetime.timezone.utc)
        except ValueError:
            return None
    return None


def _in_period_dt(ts_str, start_dt, end_dt):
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
    disp_names = project_display_map(conn)
    transitions, snaps_by_pool = compute_quota_consumption(conn, disp_names, return_snaps=True)
    consumption_totals = summarize_quota_consumption(transitions, snaps_by_pool)
    return {
        "snapshots_total": total_rows,
        "latest": items,
        "consumption_totals": consumption_totals,
        "caveat": QUOTA_CAVEAT,
        "quality": q,
    }


def _eval_pair_delta(prev_val, curr_val, kind):
    """Evaluate one window delta (before - after) for dispatch_pair, between_pairs, or standalone."""
    if prev_val is None or curr_val is None:
        return None, None, "unavailable", False
    raw = round(float(prev_val) - float(curr_val), 6)
    if kind == "dispatch_pair":
        if raw < 0:
            return 0.0, round(-raw, 6), "replenished_during_dispatch", True
        return raw, None, "consumed", False
    if kind == "between_pairs":
        if raw < 0:
            return None, round(-raw, 6), "replenished", False
        if raw > 0:
            return None, None, "outside_dispatch", False
        return None, None, "unchanged", False
    # standalone
    if raw < 0:
        return None, round(-raw, 6), "replenished", False
    return raw, None, "consumed", False


def compute_quota_consumption(conn, disp_names, start_dt=None, end_dt=None, project_id=None, return_snaps=False):
    """Compute canonical per-dispatch max(0, before - after) consumption and separate replenishment."""
    q_cols = {r[1] for r in conn.execute("PRAGMA table_info(quota_snapshots)").fetchall()}
    has_role_cols = "snapshot_role" in q_cols and "pair_key" in q_cols
    sel_role = "snapshot_role, pair_key, iteration_num," if has_role_cols else "'standalone' AS snapshot_role, NULL AS pair_key, NULL AS iteration_num,"
    all_snaps = conn.execute(
        f"""
        SELECT snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining,
               attributable_dispatch_id, attribution_status, {sel_role} quality
        FROM quota_snapshots
        ORDER BY pool, captured_utc ASC, rowid ASC
        """
    ).fetchall()

    all_disps = conn.execute(
        """
        SELECT d.dispatch_id, d.project_id, d.run_id, d.iteration_id,
               i.iter_num,
               COALESCE(d.guard_started_utc, d.wrapper_started_utc) AS start_utc,
               COALESCE(d.guard_ended_utc, d.wrapper_ended_utc) AS end_utc,
               d.guard_state
        FROM dispatches d
        LEFT JOIN iterations i ON i.iteration_id = d.iteration_id
        WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
        """
    ).fetchall()

    disp_windows = []
    for d in all_disps:
        st_dt = _parse_utc_dt(d["start_utc"])
        if st_dt is None:
            continue
        en_dt = _parse_utc_dt(d["end_utc"])
        disp_windows.append({
            "dispatch_id": d["dispatch_id"],
            "project_id": d["project_id"],
            "run_id": d["run_id"],
            "iter_num": d["iter_num"],
            "start_dt": st_dt,
            "end_dt": en_dt,
            "running": (d["guard_state"] or "").lower() == "running",
        })

    by_pool = {}
    for s in all_snaps:
        if not _in_period_dt(s["captured_utc"], start_dt, end_dt):
            continue
        by_pool.setdefault(s["pool"], []).append(s)

    def _resolve_attribution(prev_s, curr_s, kind):
        if kind == "between_pairs":
            return "unattributable", None, None
        prev_dt = _parse_utc_dt(prev_s["captured_utc"])
        curr_dt = _parse_utc_dt(curr_s["captured_utc"])
        overlapping = []
        if prev_dt is not None and curr_dt is not None:
            for dw in disp_windows:
                d_end = curr_dt if (dw["end_dt"] is None and dw["running"]) else (dw["end_dt"] or dw["start_dt"])
                if dw["start_dt"] <= curr_dt and d_end >= prev_dt:
                    overlapping.append(dw)
        if len(overlapping) == 1:
            only = overlapping[0]
            if project_id is None or only["project_id"] == project_id:
                pid = only["project_id"]
                return "attributable", (only["run_id"] or only["dispatch_id"]), (disp_names.get(pid, pid) if pid else None)
        pk = curr_s["pair_key"] or prev_s["pair_key"]
        if pk and ":it:" in pk:
            proj_part, _, it_part = pk.partition(":it:")
            try:
                it_n = int(it_part)
            except ValueError:
                it_n = None
            if it_n is not None:
                cands = [dw for dw in disp_windows if dw["project_id"] == proj_part and dw["iter_num"] == it_n]
                if len(cands) == 1 and (project_id is None or cands[0]["project_id"] == project_id):
                    only = cands[0]
                    pid = only["project_id"]
                    return "attributable", (only["run_id"] or only["dispatch_id"]), (disp_names.get(pid, pid) if pid else None)
        if curr_s["attribution_status"] == "attributable" and curr_s["attributable_dispatch_id"] and len(overlapping) == 0:
            drow = conn.execute(
                "SELECT dispatch_id, project_id, run_id FROM dispatches WHERE dispatch_id = ?",
                (curr_s["attributable_dispatch_id"],),
            ).fetchone()
            if drow is not None and (project_id is None or drow["project_id"] == project_id):
                pid = drow["project_id"]
                return "attributable", (drow["run_id"] or drow["dispatch_id"]), (disp_names.get(pid, pid) if pid else None)
        return "unattributable", None, None

    def _build_transition(pool, prev_s, curr_s, kind):
        w_prev, w_curr = prev_s["weekly_remaining"], curr_s["weekly_remaining"]
        h_prev, h_curr = prev_s["h5_remaining"], curr_s["h5_remaining"]
        w_delta, w_repl, w_stat, w_flag = _eval_pair_delta(w_prev, w_curr, kind)
        h_delta, h_repl, h_stat, h_flag = _eval_pair_delta(h_prev, h_curr, kind)
        if kind == "standalone" and curr_s["attribution_status"] == "attributable":
            if w_stat == "replenished":
                w_stat, w_delta, w_flag = "replenished_during_dispatch", 0.0, True
            if h_stat == "replenished":
                h_stat, h_delta, h_flag = "replenished_during_dispatch", 0.0, True
        attr_status, attr_dispatch, attr_project = _resolve_attribution(prev_s, curr_s, kind)
        qual = "measured" if (prev_s["quality"] == "measured" and curr_s["quality"] == "measured") else "reported"
        flagged = bool(w_flag or h_flag)
        return {
            "pool": pool,
            "transition_kind": kind,
            "from_utc": prev_s["captured_utc"],
            "to_utc": curr_s["captured_utc"],
            "weekly_start": w_prev,
            "weekly_end": w_curr,
            "weekly_consumed": w_delta,
            "weekly_replenished": w_repl,
            "weekly_status": w_stat,
            "h5_start": h_prev,
            "h5_end": h_curr,
            "h5_consumed": h_delta,
            "h5_replenished": h_repl,
            "h5_status": h_stat,
            "flagged": flagged,
            "flag_reason": "replenished_during_dispatch" if flagged else None,
            "attribution_status": attr_status,
            "attributable_dispatch_id": attr_dispatch,
            "attributable_project": attr_project,
            "caveat": QUOTA_CAVEAT,
            "quality": qual,
        }

    transitions = []
    for pool in sorted(by_pool.keys()):
        snaps = by_pool[pool]
        paired_by_key = {}
        for s in snaps:
            sr = s["snapshot_role"] or "standalone"
            pk = s["pair_key"]
            if pk and sr in ("before", "after"):
                paired_by_key.setdefault(pk, {})[sr] = s

        complete_pairs = []
        paired_ids = set()
        for pk, d in paired_by_key.items():
            if "before" in d and "after" in d:
                b_s, a_s = d["before"], d["after"]
                complete_pairs.append((b_s, a_s))
                paired_ids.add(b_s["snapshot_id"])
                paired_ids.add(a_s["snapshot_id"])

        if complete_pairs:
            complete_pairs.sort(key=lambda pr: (pr[0]["captured_utc"], pr[1]["captured_utc"]))
            pair_windows = [(_parse_utc_dt(b_s["captured_utc"]), _parse_utc_dt(a_s["captured_utc"])) for b_s, a_s in complete_pairs]
            units = [{"kind": "pair", "start": b_s, "end": a_s} for b_s, a_s in complete_pairs]
            for s in snaps:
                if s["snapshot_id"] in paired_ids:
                    continue
                s_dt = _parse_utc_dt(s["captured_utc"])
                inside_pair = s_dt is not None and any(
                    b_dt is not None and a_dt is not None and b_dt <= s_dt <= a_dt
                    for b_dt, a_dt in pair_windows
                )
                if not inside_pair:
                    units.append({"kind": "snap", "start": s, "end": s})
            units.sort(key=lambda u: (u["start"]["captured_utc"], u["end"]["captured_utc"]))
            for idx, u in enumerate(units):
                if idx > 0:
                    prev_end = units[idx - 1]["end"]
                    curr_start = u["start"]
                    if _parse_utc_dt(prev_end["captured_utc"]) and _parse_utc_dt(curr_start["captured_utc"]):
                        gap_kind = "between_pairs" if (units[idx - 1]["kind"] == "pair" or u["kind"] == "pair") else "standalone"
                        transitions.append(_build_transition(pool, prev_end, curr_start, gap_kind))
                if u["kind"] == "pair":
                    transitions.append(_build_transition(pool, u["start"], u["end"], "dispatch_pair"))
        else:
            for idx in range(1, len(snaps)):
                prev_s = snaps[idx - 1]
                curr_s = snaps[idx]
                if _parse_utc_dt(prev_s["captured_utc"]) is None or _parse_utc_dt(curr_s["captured_utc"]) is None:
                    continue
                transitions.append(_build_transition(pool, prev_s, curr_s, "standalone"))

    if return_snaps:
        return transitions, by_pool
    return transitions


def summarize_quota_consumption(transitions, snaps_by_pool=None):
    """Aggregate canonical consumed, replenished, net change, and flagged dispatch pairs per pool."""
    snaps_by_pool = snaps_by_pool or {}
    totals_map = {}
    for q in transitions:
        pool = q["pool"]
        ent = totals_map.setdefault(pool, {
            "pool": pool,
            "weekly_consumed_total": 0.0,
            "h5_consumed_total": 0.0,
            "weekly_replenished_total": 0.0,
            "h5_replenished_total": 0.0,
            "weekly_net_change": None,
            "h5_net_change": None,
            "consumed_transitions": 0,
            "replenished_transitions": 0,
            "replenished_during_dispatch_count": 0,
            "flagged": False,
            "caveat": QUOTA_CAVEAT,
            "quality": q["quality"],
        })
        if q.get("weekly_consumed") is not None:
            ent["weekly_consumed_total"] = round(ent["weekly_consumed_total"] + float(q["weekly_consumed"]), 6)
        if q.get("h5_consumed") is not None:
            ent["h5_consumed_total"] = round(ent["h5_consumed_total"] + float(q["h5_consumed"]), 6)
        if q.get("weekly_replenished") is not None:
            ent["weekly_replenished_total"] = round(ent["weekly_replenished_total"] + float(q["weekly_replenished"]), 6)
        if q.get("h5_replenished") is not None:
            ent["h5_replenished_total"] = round(ent["h5_replenished_total"] + float(q["h5_replenished"]), 6)
        if q.get("weekly_status") in ("replenished", "replenished_during_dispatch") or q.get("h5_status") in ("replenished", "replenished_during_dispatch"):
            ent["replenished_transitions"] += 1
        if q.get("weekly_status") == "consumed" or q.get("h5_status") == "consumed":
            ent["consumed_transitions"] += 1
        if q.get("flagged"):
            ent["replenished_during_dispatch_count"] += 1
            ent["flagged"] = True
        if q["quality"] != "measured":
            ent["quality"] = "reported"

    for pool, ent in totals_map.items():
        psnaps = snaps_by_pool.get(pool) or []
        if len(psnaps) >= 2:
            f_w, l_w = psnaps[0]["weekly_remaining"], psnaps[-1]["weekly_remaining"]
            f_h, l_h = psnaps[0]["h5_remaining"], psnaps[-1]["h5_remaining"]
            if f_w is not None and l_w is not None:
                ent["weekly_net_change"] = round(float(f_w) - float(l_w), 6)
            if f_h is not None and l_h is not None:
                ent["h5_net_change"] = round(float(f_h) - float(l_h), 6)

    return [totals_map[k] for k in sorted(totals_map)]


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
        tr_cols = {r[1] for r in conn.execute("PRAGMA table_info(test_runs)").fetchall()}
        role_sel = "role, recorded_utc, verified_ref," if "role" in tr_cols else "'supervisor_intermediate' AS role, NULL AS recorded_utc, NULL AS verified_ref,"
        tr_rows_p = conn.execute(
            f"SELECT test_run_id, command, passed, failed, errors, skipped, exit_code, {role_sel} quality "
            "FROM test_runs WHERE project_id = ? ORDER BY COALESCE(recorded_utc, '') ASC, test_run_id ASC",
            (pid,),
        ).fetchall()
        final_runs_p = [dict(r) for r in tr_rows_p if r["role"] == "final_verified"]
        inter_runs_p = [dict(r) for r in tr_rows_p if r["role"] == "supervisor_intermediate"]
        dev_runs_p = [dict(r) for r in tr_rows_p if r["role"] == "developer_reported"]
        final_p = final_runs_p[-1] if final_runs_p else None
        tests_summary = {
            "final_verified": final_p,
            "final_message": None if final_p else "No final verified test result recorded",
            "supervisor_intermediate_count": len(inter_runs_p),
            "developer_reported_count": len(dev_runs_p),
        }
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
            "tests_summary": tests_summary,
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
    if g["quota"].get("consumption_totals"):
        lines.append(f"  Quota consumption ({QUOTA_CAVEAT}):")
        for tot in g["quota"]["consumption_totals"]:
            w_net = f"{tot['weekly_net_change']:.6f}" if tot.get("weekly_net_change") is not None else "unavailable"
            h_net = f"{tot['h5_net_change']:.6f}" if tot.get("h5_net_change") is not None else "unavailable"
            flag_s = f" flagged={tot['replenished_during_dispatch_count']}" if tot.get("flagged") else ""
            lines.append(
                f"    - {tot['pool']}: weekly_consumed={tot['weekly_consumed_total']:.6f} "
                f"weekly_replenished={tot['weekly_replenished_total']:.6f} weekly_net_change={w_net} "
                f"5h_consumed={tot['h5_consumed_total']:.6f} 5h_replenished={tot['h5_replenished_total']:.6f} "
                f"5h_net_change={h_net}{flag_s} [quality={tot['quality']}]"
            )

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
        ts = p.get("tests_summary") or {}
        fv = ts.get("final_verified")
        if fv:
            cnt_s = f"{fv['passed']} passed, {fv['failed']} failed" if fv.get("passed") is not None else f"exit={fv.get('exit_code')} (counts unavailable)"
            lines.append(f"    Final verified test: {cnt_s} [role=final_verified, quality={fv.get('quality')}]")
        else:
            lines.append(f"    Final verified test: {ts.get('final_message') or 'No final verified test result recorded'}")
        if ts.get("supervisor_intermediate_count") or ts.get("developer_reported_count"):
            lines.append(
                f"    Other test runs: supervisor_intermediate={ts.get('supervisor_intermediate_count', 0)}, "
                f"developer_reported={ts.get('developer_reported_count', 0)}"
            )
    return "\n".join(lines)
