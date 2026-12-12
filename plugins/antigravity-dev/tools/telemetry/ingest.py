"""Incremental, resumable, idempotent telemetry ingester (stdlib only)."""

import datetime
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys

sys.dont_write_bytecode = True

from .analytics import classify_task, is_valid_commit_sha
from .redact import (
    norm_path,
    path_key,
    project_display_name,
    project_hash,
    redact_text,
    sha256_hex,
)
from .schema import connect, derive_dispatch_fields


_TRACKED_TABLES = (
    "projects",
    "sessions",
    "tasks",
    "iterations",
    "phase_events",
    "claude_responses",
    "dispatches",
    "agy_usage",
    "quota_snapshots",
    "model_decisions",
    "test_runs",
    "test_failures",
    "findings",
    "interventions",
    "activities",
)

_TABLE_PKS = {
    "projects": "project_id",
    "sessions": "session_id",
    "tasks": "task_id",
    "iterations": "iteration_id",
    "phase_events": "event_id",
    "claude_responses": "request_id",
    "dispatches": "dispatch_id",
    "agy_usage": "dispatch_id",
    "quota_snapshots": "snapshot_id",
    "model_decisions": "decision_id",
    "test_runs": "test_run_id",
    "test_failures": "failure_id",
    "findings": "finding_id",
    "interventions": "intervention_id",
    "activities": "activity_id",
}


class _RowTracker:
    """Track pre-run row snapshots so ingest reports inserted/updated/unchanged row counts."""

    def __init__(self):
        self.initial = {}

    def snapshot(self, conn, table, pk_val):
        if pk_val is None:
            return
        key = (table, str(pk_val))
        if key in self.initial:
            return
        pk_col = _TABLE_PKS[table]
        row = conn.execute(f"SELECT * FROM {table} WHERE {pk_col} = ?", (pk_val,)).fetchone()
        self.initial[key] = tuple(row) if row is not None else None

    def finalize(self, conn, stats):
        for (table, pk_val), init_tuple in self.initial.items():
            pk_col = _TABLE_PKS[table]
            row = conn.execute(f"SELECT * FROM {table} WHERE {pk_col} = ?", (pk_val,)).fetchone()
            cur_tuple = tuple(row) if row is not None else None
            if init_tuple is None and cur_tuple is not None:
                stats["rows_inserted"][table] += 1
                stats["totals"]["inserted"] += 1
            elif init_tuple is not None and cur_tuple != init_tuple:
                stats["rows_updated"][table] += 1
                stats["totals"]["updated"] += 1
            elif init_tuple is not None and cur_tuple == init_tuple:
                stats["rows_unchanged"][table] += 1
                stats["totals"]["unchanged"] += 1


def _safe_int(val, default=0):
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_int_opt(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _safe_float_opt(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_iso_utc(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        try:
            dt = datetime.datetime.fromtimestamp(float(val), datetime.timezone.utc)
            return dt.isoformat().replace("+00:00", "Z")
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
            return dt.isoformat().replace("+00:00", "Z")
        except ValueError:
            return None
    return None


def _parse_ts(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def _duration_seconds(start_utc, end_utc):
    ts_a = _parse_ts(start_utc)
    ts_b = _parse_ts(end_utc)
    if ts_a is None or ts_b is None:
        return None
    return round(max(0.0, ts_b - ts_a), 6)


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _file_meta(path):
    st = os.stat(path)
    with open(path, "rb") as fh:
        head = fh.read(4096)
    head_sha = hashlib.sha256(head).hexdigest() if head else ""
    return {
        "file_size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "head_sha256": head_sha,
        "path_hash": sha256_hex(path_key(path)),
        "redacted_path": redact_text(norm_path(path)),
        "file_name": redact_text(os.path.basename(norm_path(path))),
    }


def _record_ingest_error(
    conn,
    meta,
    source_kind,
    error_kind,
    reason,
    stats,
    line_count=0,
    count_as_malformed_file=True,
):
    redacted_reason = redact_text(str(reason or "malformed"))
    error_id = f"{error_kind}:{meta['path_hash']}"
    conn.execute(
        """
        INSERT INTO ingest_errors (
            error_id, path_hash, redacted_path, file_name, source_kind,
            error_kind, reason, line_count, mtime_ns, recorded_utc, quality
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured')
        ON CONFLICT(error_id) DO UPDATE SET
            redacted_path = excluded.redacted_path,
            file_name = excluded.file_name,
            source_kind = excluded.source_kind,
            reason = excluded.reason,
            line_count = excluded.line_count,
            mtime_ns = excluded.mtime_ns,
            recorded_utc = excluded.recorded_utc
        """,
        (
            error_id,
            meta["path_hash"],
            meta["redacted_path"],
            meta["file_name"],
            source_kind,
            error_kind,
            redacted_reason,
            int(line_count),
            int(meta["mtime_ns"]),
            _utc_now_iso(),
        ),
    )
    if count_as_malformed_file:
        stats["malformed_files"] += 1
        stats["malformed_file_details"].append({
            "name": meta["file_name"],
            "path": meta["redacted_path"],
            "source_kind": source_kind,
            "reason": redacted_reason,
        })


def _clear_ingest_error(conn, path_hash, error_kind="malformed_file"):
    conn.execute(
        "DELETE FROM ingest_errors WHERE path_hash = ? AND error_kind = ?",
        (path_hash, error_kind),
    )


def _prefix_head_token(path, byte_offset):
    prefix_len = min(max(0, int(byte_offset)), 4096)
    if prefix_len == 0:
        return "0:"
    with open(path, "rb") as fh:
        chunk = fh.read(prefix_len)
    return f"{len(chunk)}:{hashlib.sha256(chunk).hexdigest()}"


def _head_prefix_matches(path, stored_head, file_size):
    if not stored_head:
        return True
    if ":" not in stored_head:
        return False
    len_s, expected_sha = stored_head.split(":", 1)
    try:
        prefix_len = int(len_s)
    except ValueError:
        return False
    if file_size < prefix_len:
        return False
    if prefix_len == 0:
        return True
    with open(path, "rb") as fh:
        chunk = fh.read(prefix_len)
    return len(chunk) == prefix_len and hashlib.sha256(chunk).hexdigest() == expected_sha


def _get_cursor(conn, p_hash):
    return conn.execute("SELECT * FROM ingest_cursors WHERE path_hash = ?", (p_hash,)).fetchone()


def _upsert_cursor(
    conn,
    meta,
    source_kind,
    byte_offset,
    project_hash_val=None,
    session_id=None,
    malformed_lines=0,
):
    conn.execute(
        """
        INSERT INTO ingest_cursors (
            path_hash, redacted_path, source_kind, byte_offset, mtime_ns, file_size,
            head_sha256, project_hash, session_id, malformed_lines, updated_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path_hash) DO UPDATE SET
            redacted_path = excluded.redacted_path,
            source_kind = excluded.source_kind,
            byte_offset = excluded.byte_offset,
            mtime_ns = excluded.mtime_ns,
            file_size = excluded.file_size,
            head_sha256 = excluded.head_sha256,
            project_hash = COALESCE(excluded.project_hash, ingest_cursors.project_hash),
            session_id = COALESCE(excluded.session_id, ingest_cursors.session_id),
            malformed_lines = excluded.malformed_lines,
            updated_utc = excluded.updated_utc
        """,
        (
            meta["path_hash"],
            meta["redacted_path"],
            source_kind,
            int(byte_offset),
            int(meta["mtime_ns"]),
            int(meta["file_size"]),
            meta["head_sha256"],
            project_hash_val,
            session_id,
            int(malformed_lines),
            _utc_now_iso(),
        ),
    )


def _ensure_project(conn, proj_path, quality="declared", last_used_utc=None, tracker=None):
    if not proj_path or not str(proj_path).strip():
        return None
    norm = norm_path(proj_path)
    p_hash = project_hash(norm)
    if tracker is not None:
        tracker.snapshot(conn, "projects", p_hash)
    name = project_display_name(norm)
    redacted = redact_text(norm)
    now_iso = _utc_now_iso()
    conn.execute(
        """
        INSERT INTO projects (
            project_id, name, path_hash, redacted_path, created_utc, last_used_utc, quality
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(project_id) DO UPDATE SET
            name = excluded.name,
            redacted_path = excluded.redacted_path,
            last_used_utc = COALESCE(excluded.last_used_utc, projects.last_used_utc)
        """,
        (p_hash, name, p_hash, redacted, now_iso, last_used_utc, quality),
    )
    return p_hash


def _ensure_iteration(conn, project_id, iter_num, quality="declared", tracker=None):
    if project_id is None or iter_num is None:
        return None
    iter_id = f"{project_id}:iter:{int(iter_num)}"
    if tracker is not None:
        tracker.snapshot(conn, "iterations", iter_id)
    conn.execute(
        """
        INSERT OR IGNORE INTO iterations (
            iteration_id, project_id, iter_num, quality
        ) VALUES (?, ?, ?, ?)
        """,
        (iter_id, project_id, int(iter_num), quality),
    )
    return iter_id


def _load_registered_projects(data_dir, explicit_projects):
    """Return ordered list of (norm_path, last_used_utc) for registered + explicit projects."""
    seen = {}
    ordered = []

    def _add(p, last_used=None):
        if not p or not str(p).strip():
            return
        np = norm_path(p)
        k = path_key(np)
        if k not in seen:
            seen[k] = {"path": np, "last_used_utc": last_used}
            ordered.append(seen[k])
        elif last_used and not seen[k]["last_used_utc"]:
            seen[k]["last_used_utc"] = last_used

    if data_dir:
        reg_path = os.path.join(data_dir, "projects.json")
        if os.path.isfile(reg_path):
            try:
                with open(reg_path, "r", encoding="utf-8", errors="replace") as fh:
                    reg = json.load(fh)
                if isinstance(reg, dict) and isinstance(reg.get("projects"), list):
                    for item in reg["projects"]:
                        if isinstance(item, dict) and item.get("path"):
                            _add(item["path"], _to_iso_utc(item.get("last_used_utc")))
            except Exception:
                pass

    for p in explicit_projects or ():
        _add(p, None)

    return ordered


def _collect_state_files(data_dir, registered_projects):
    """Collect state.json paths from <data_dir>/projects/*/state.json and known projects."""
    paths = []
    seen = set()

    def _add_file(p):
        if p and os.path.isfile(p):
            k = path_key(p)
            if k not in seen:
                seen.add(k)
                paths.append(os.path.abspath(p))

    if data_dir:
        mirror_glob = os.path.join(data_dir, "projects", "*", "state.json")
        for sp in sorted(glob.glob(mirror_glob)):
            _add_file(sp)
    for item in registered_projects:
        sp = os.path.join(item["path"], ".agent-runs", "antigravity-dev", "state.json")
        _add_file(sp)
    return paths


def _extract_transcript_usage(obj):
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict):
        return None

    details = usage.get("output_tokens_details")
    thinking = 0
    if isinstance(details, dict) and details.get("thinking_tokens") is not None:
        thinking = _safe_int(details.get("thinking_tokens"))
    elif usage.get("thinking_tokens") is not None:
        thinking = _safe_int(usage.get("thinking_tokens"))

    cc = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    cw5 = _safe_int(cc.get("ephemeral_5m_input_tokens"))
    cw1h = _safe_int(cc.get("ephemeral_1h_input_tokens"))
    cwt = (
        _safe_int(usage.get("cache_creation_input_tokens"))
        if usage.get("cache_creation_input_tokens") is not None
        else (cw5 + cw1h)
    )

    tool_hashes = []
    command_hashes = []
    anon_tools = 0
    content = msg.get("content")
    if isinstance(content, list):
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "tool_use":
                tid = blk.get("id")
                if isinstance(tid, str) and tid:
                    tool_hashes.append(sha256_hex(tid, length=16))
                else:
                    anon_tools += 1
                tname = str(blk.get("name") or "").strip()
                tinp = blk.get("input")
                if isinstance(tinp, dict):
                    cmd_key_str = ""
                    if isinstance(tinp.get("command"), str):
                        cmd_key_str = tinp["command"].strip()
                    elif isinstance(tinp.get("CommandLine"), str):
                        cmd_key_str = tinp["CommandLine"].strip()
                    elif isinstance(tinp.get("file_path"), str) or isinstance(tinp.get("Path"), str):
                        cmd_key_str = str(tinp.get("file_path") or tinp.get("Path") or "").strip()
                    else:
                        cmd_key_str = json.dumps(tinp, sort_keys=True, ensure_ascii=False)[:300]
                    if tname or cmd_key_str:
                        command_hashes.append(sha256_hex(f"{tname}:{cmd_key_str}", length=16))

    model = msg.get("model")
    model_str = model.strip() if isinstance(model, str) and model.strip() else None
    ts_utc = _to_iso_utc(obj.get("timestamp"))
    return {
        "message_id": msg.get("id") if isinstance(msg.get("id"), str) else None,
        "model": model_str,
        "timestamp_utc": ts_utc,
        "input_tokens": _safe_int(usage.get("input_tokens")),
        "output_tokens": _safe_int(usage.get("output_tokens")),
        "thinking_tokens": thinking,
        "cache_read_tokens": _safe_int(usage.get("cache_read_input_tokens")),
        "cache_write_tokens": cwt,
        "cache_write_5m_tokens": cw5,
        "cache_write_1h_tokens": cw1h,
        "tool_hashes": tool_hashes,
        "command_hashes": command_hashes,
        "anon_tools": anon_tools,
    }


def _upsert_claude_response(conn, req_id, session_id, project_id, payload, tracker=None):
    if tracker is not None:
        tracker.snapshot(conn, "claude_responses", req_id)
    existing = conn.execute(
        "SELECT tool_id_hashes_json, command_hashes_json, tool_use_count, model, timestamp_utc FROM claude_responses WHERE request_id = ?",
        (req_id,),
    ).fetchone()
    cmd_hashes = payload.get("command_hashes") or []
    if existing is not None:
        try:
            old_hashes = json.loads(existing["tool_id_hashes_json"] or "[]")
            if not isinstance(old_hashes, list):
                old_hashes = []
        except ValueError:
            old_hashes = []
        try:
            old_cmds = json.loads(existing["command_hashes_json"] or "[]")
            if not isinstance(old_cmds, list):
                old_cmds = []
        except ValueError:
            old_cmds = []
        old_set = set(old_hashes)
        anon_prior = max(0, int(existing["tool_use_count"]) - len(old_set))
        merged = sorted(old_set | set(payload["tool_hashes"]))
        merged_cmds = cmd_hashes if cmd_hashes else old_cmds
        tool_count = len(merged) + anon_prior + payload["anon_tools"]
        has_tool = 1 if tool_count > 0 else 0
        model_val = payload["model"] or existing["model"]
        ts_val = payload["timestamp_utc"] or existing["timestamp_utc"]
        conn.execute(
            """
            UPDATE claude_responses SET
                session_id = ?,
                project_id = ?,
                message_id = COALESCE(?, message_id),
                timestamp_utc = ?,
                model = ?,
                input_tokens = ?,
                output_tokens = ?,
                thinking_tokens = ?,
                cache_read_tokens = ?,
                cache_write_tokens = ?,
                cache_write_5m_tokens = ?,
                cache_write_1h_tokens = ?,
                tool_use_count = ?,
                tool_id_hashes_json = ?,
                command_hashes_json = ?,
                has_tool_use = ?,
                quality = 'measured'
            WHERE request_id = ?
            """,
            (
                session_id,
                project_id,
                payload["message_id"],
                ts_val,
                model_val,
                payload["input_tokens"],
                payload["output_tokens"],
                payload["thinking_tokens"],
                payload["cache_read_tokens"],
                payload["cache_write_tokens"],
                payload["cache_write_5m_tokens"],
                payload["cache_write_1h_tokens"],
                tool_count,
                json.dumps(merged),
                json.dumps(merged_cmds),
                has_tool,
                req_id,
            ),
        )
    else:
        unique_hashes = sorted(set(payload["tool_hashes"]))
        tool_count = len(unique_hashes) + payload["anon_tools"]
        has_tool = 1 if tool_count > 0 else 0
        conn.execute(
            """
            INSERT INTO claude_responses (
                request_id, session_id, project_id, message_id, timestamp_utc, model,
                input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                cache_write_tokens, cache_write_5m_tokens, cache_write_1h_tokens,
                tool_use_count, tool_id_hashes_json, command_hashes_json, has_tool_use, quality
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured')
            """,
            (
                req_id,
                session_id,
                project_id,
                payload["message_id"],
                payload["timestamp_utc"],
                payload["model"],
                payload["input_tokens"],
                payload["output_tokens"],
                payload["thinking_tokens"],
                payload["cache_read_tokens"],
                payload["cache_write_tokens"],
                payload["cache_write_5m_tokens"],
                payload["cache_write_1h_tokens"],
                tool_count,
                json.dumps(unique_hashes),
                json.dumps(cmd_hashes),
                has_tool,
            ),
        )


def _ingest_transcript_file(conn, path, allowed_project_keys, allowed_project_hashes, stats, tracker=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    start_offset = 0
    malformed_total = 0
    known_proj_hash = None
    known_session_id = None

    if cur is not None:
        same_head = _head_prefix_matches(path, cur["head_sha256"], meta["file_size"])
        if same_head and meta["file_size"] >= cur["byte_offset"]:
            if (
                meta["file_size"] == cur["file_size"]
                and meta["mtime_ns"] == cur["mtime_ns"]
                and cur["byte_offset"] == meta["file_size"]
            ):
                if cur["project_hash"] in allowed_project_hashes:
                    has_sess = conn.execute(
                        "SELECT 1 FROM sessions WHERE source_jsonl_hash = ?",
                        (meta["path_hash"],),
                    ).fetchone()
                    if has_sess is not None:
                        stats["files_skipped_unchanged"] += 1
                        return
                else:
                    stats["files_skipped_unchanged"] += 1
                    return
            start_offset = int(cur["byte_offset"])
            malformed_total = int(cur["malformed_lines"])
            known_proj_hash = cur["project_hash"]
            known_session_id = cur["session_id"]
            if known_proj_hash in allowed_project_hashes and start_offset > 0:
                has_sess = conn.execute(
                    "SELECT 1 FROM sessions WHERE source_jsonl_hash = ?",
                    (meta["path_hash"],),
                ).fetchone()
                if has_sess is None:
                    start_offset = 0
                    malformed_total = 0

    stats["files_scanned"] += 1

    if known_proj_hash and known_proj_hash in allowed_project_hashes and known_session_id is None:
        sess_row = conn.execute(
            "SELECT session_id FROM sessions WHERE source_jsonl_hash = ?",
            (meta["path_hash"],),
        ).fetchone()
        if sess_row is not None:
            known_session_id = sess_row["session_id"]

    observed_cwd = None
    observed_session_id = known_session_id
    observed_version = None
    min_ts = None
    max_ts = None
    pending_records = []
    offset = start_offset
    saw_malformed_new = 0

    try:
        with open(path, "rb") as fh:
            fh.seek(start_offset)
            while True:
                line_start = offset
                raw_line = fh.readline()
                if not raw_line:
                    break
                if not raw_line.endswith(b"\n"):
                    # Partial last line: do not consume, do not advance offset.
                    break
                offset += len(raw_line)
                s = raw_line.decode("utf-8", errors="replace").strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    saw_malformed_new += 1
                    continue
                if not isinstance(obj, dict):
                    saw_malformed_new += 1
                    continue

                if not observed_cwd and isinstance(obj.get("cwd"), str) and obj["cwd"].strip():
                    observed_cwd = obj["cwd"].strip()
                if not observed_session_id:
                    sid = obj.get("sessionId") or obj.get("session_id")
                    if isinstance(sid, str) and sid.strip():
                        observed_session_id = sid.strip()
                if not observed_version and isinstance(obj.get("version"), str) and obj["version"].strip():
                    observed_version = obj["version"].strip()

                ts_iso = _to_iso_utc(obj.get("timestamp"))
                if ts_iso:
                    if min_ts is None or ts_iso < min_ts:
                        min_ts = ts_iso
                    if max_ts is None or ts_iso > max_ts:
                        max_ts = ts_iso

                if obj.get("type") == "assistant":
                    payload = _extract_transcript_usage(obj)
                    if payload is not None:
                        msg = obj.get("message") or {}
                        req_id = (
                            obj.get("requestId")
                            or obj.get("request_id")
                            or msg.get("id")
                            or f"line:{meta['path_hash'][:12]}:{line_start}"
                        )
                        pending_records.append((str(req_id), payload))
    except OSError as exc:
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "claude_transcript",
                "malformed_file",
                f"unreadable transcript: {type(exc).__name__}: {exc}",
                stats,
            )
            _upsert_cursor(conn, meta, "claude_transcript", start_offset, malformed_lines=malformed_total)
        return

    malformed_total += saw_malformed_new
    stats["malformed_lines"] += saw_malformed_new
    meta_cur = dict(meta, head_sha256=_prefix_head_token(path, offset))

    target_project_id = None
    if observed_cwd:
        ckey = path_key(observed_cwd)
        chash = project_hash(observed_cwd)
        if ckey in allowed_project_keys:
            target_project_id = chash
        else:
            with conn:
                _upsert_cursor(
                    conn,
                    meta_cur,
                    "claude_transcript",
                    offset,
                    project_hash_val=chash,
                    session_id=observed_session_id,
                    malformed_lines=malformed_total,
                )
            return
    elif known_proj_hash and known_proj_hash in allowed_project_hashes:
        target_project_id = known_proj_hash
    else:
        if pending_records:
            # Do not advance past unattributed assistant responses if cwd has not appeared yet.
            return
        with conn:
            _upsert_cursor(
                conn,
                meta_cur,
                "claude_transcript",
                offset,
                project_hash_val=known_proj_hash,
                session_id=observed_session_id,
                malformed_lines=malformed_total,
            )
        return

    session_id = observed_session_id or (
        os.path.splitext(os.path.basename(path))[0] + ":" + meta["path_hash"][:8]
    )

    with conn:
        _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
        if malformed_total > 0:
            _record_ingest_error(
                conn,
                meta,
                "claude_transcript",
                "malformed_lines",
                f"{malformed_total} malformed JSONL line(s)",
                stats,
                line_count=malformed_total,
                count_as_malformed_file=False,
            )
        else:
            _clear_ingest_error(conn, meta["path_hash"], "malformed_lines")
        if observed_cwd:
            _ensure_project(conn, observed_cwd, quality="measured", tracker=tracker)
        if tracker is not None:
            tracker.snapshot(conn, "sessions", session_id)
        conn.execute(
            """
            INSERT INTO sessions (
                session_id, project_id, started_utc, ended_utc, claude_version, source_jsonl_hash, quality
            ) VALUES (?, ?, ?, ?, ?, ?, 'measured')
            ON CONFLICT(session_id) DO UPDATE SET
                project_id = COALESCE(excluded.project_id, sessions.project_id),
                started_utc = CASE
                    WHEN sessions.started_utc IS NULL THEN excluded.started_utc
                    WHEN excluded.started_utc IS NOT NULL AND excluded.started_utc < sessions.started_utc THEN excluded.started_utc
                    ELSE sessions.started_utc
                END,
                ended_utc = CASE
                    WHEN sessions.ended_utc IS NULL THEN excluded.ended_utc
                    WHEN excluded.ended_utc IS NOT NULL AND excluded.ended_utc > sessions.ended_utc THEN excluded.ended_utc
                    ELSE sessions.ended_utc
                END,
                claude_version = COALESCE(excluded.claude_version, sessions.claude_version),
                source_jsonl_hash = COALESCE(excluded.source_jsonl_hash, sessions.source_jsonl_hash)
            """,
            (session_id, target_project_id, min_ts, max_ts, observed_version, meta["path_hash"]),
        )

        for req_id, payload in pending_records:
            _upsert_claude_response(conn, req_id, session_id, target_project_id, payload, tracker=tracker)

        _upsert_cursor(
            conn,
            meta_cur,
            "claude_transcript",
            offset,
            project_hash_val=target_project_id,
            session_id=session_id,
            malformed_lines=malformed_total,
        )


def _compute_disagreement(row):
    """Evaluate wrapper vs guard disagreement; guard always wins."""
    if not row["guard_state"] and not row["guard_started_utc"]:
        return 0, None
    if not row["wrapper_state"] and not row["wrapper_argv0"] and row["wrapper_exit_code"] is None:
        return 0, None

    reasons = []
    argv0 = (row["wrapper_argv0"] or "").strip().lower()
    if argv0 and argv0 != "agy-guard.exe":
        reasons.append(f"wrapper argv0={argv0} != agy-guard.exe")

    w_state = (row["wrapper_state"] or "").strip().lower()
    g_state = (row["guard_state"] or "").strip().lower()
    w_exit = row["wrapper_exit_code"]
    g_exit = row["guard_exit_code"]

    if w_exit is not None and g_exit is not None and int(w_exit) != int(g_exit):
        reasons.append(f"wrapper exit_code={w_exit} != guard exit_code={g_exit}")

    w_done = w_state in ("finished", "completed", "exited", "done")
    if w_done and g_state in ("running", "crashed", "cancelled", "killed", "stale_record"):
        reasons.append(f"wrapper state={w_state} != guard state={g_state}")
    if w_done and w_exit is None and g_exit is not None:
        reasons.append(f"wrapper state={w_state} exit_code=null != guard exit_code={g_exit}")
    if w_state in ("cancelled", "failed", "error") and g_state == "exited" and g_exit == 0:
        reasons.append(f"wrapper state={w_state} != guard exited(0)")

    w_end_ts = _parse_ts(row["wrapper_ended_utc"])
    g_end_ts = _parse_ts(row["guard_ended_utc"])
    if w_end_ts is not None and g_end_ts is not None and abs(g_end_ts - w_end_ts) > 10.0:
        reasons.append("wrapper ended_utc differs from guard ended_utc by >10s")

    if reasons:
        return 1, "; ".join(reasons)
    return 0, None


def _refresh_dispatch_derived(conn, dispatch_id):
    row = conn.execute("SELECT * FROM dispatches WHERE dispatch_id = ?", (dispatch_id,)).fetchone()
    if row is None:
        return
    disagree, reason = _compute_disagreement(row)
    derived = derive_dispatch_fields(row)

    conn.execute(
        """
        UPDATE dispatches SET
            guarded = ?,
            security_flag = ?,
            security_reason = ?,
            disagreement_flag = ?,
            disagreement_reason = ?,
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
            disagree,
            reason,
            derived["authoritative_status"],
            derived["time_source"],
            derived["dispatch_kind"],
            derived["quality"],
            dispatch_id,
        ),
    )


def _find_matching_dispatch(conn, run_id=None, guard_pid=None, project_id=None, started_utc=None):
    if run_id:
        row = conn.execute("SELECT * FROM dispatches WHERE run_id = ?", (run_id,)).fetchone()
        if row is not None:
            return row
    if guard_pid is not None:
        rows = conn.execute(
            "SELECT * FROM dispatches WHERE guard_pid = ? ORDER BY COALESCE(guard_started_utc, wrapper_started_utc) DESC",
            (int(guard_pid),),
        ).fetchall()
        s_ts = _parse_ts(started_utc)
        for row in rows:
            if run_id and row["run_id"] and row["run_id"] != run_id:
                continue
            if project_id and row["project_id"] and row["project_id"] != project_id:
                continue
            other_ts = _parse_ts(row["guard_started_utc"] or row["wrapper_started_utc"])
            if s_ts is not None and other_ts is not None and abs(s_ts - other_ts) > 120.0:
                continue
            return row
    return None


def _parse_json_stdout(text):
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    for line in reversed(raw.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return None


def _ingest_agy_stdout(conn, stdout_path, dispatch_id, stats, tracker=None):
    if not stdout_path or not os.path.isfile(stdout_path):
        return
    meta = _file_meta(stdout_path)
    cur = _get_cursor(conn, meta["path_hash"])
    if (
        cur is not None
        and cur["file_size"] == meta["file_size"]
        and cur["mtime_ns"] == meta["mtime_ns"]
        and cur["head_sha256"] == meta["head_sha256"]
    ):
        stats["files_skipped_unchanged"] += 1
        return
    stats["files_scanned"] += 1
    try:
        with open(stdout_path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as exc:
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "agy_stdout",
                "malformed_file",
                f"unreadable agy stdout: {type(exc).__name__}: {exc}",
                stats,
            )
            _upsert_cursor(conn, meta, "agy_stdout", meta["file_size"], malformed_lines=1)
        return

    parsed = _parse_json_stdout(text)
    if parsed is None:
        if text.strip():
            with conn:
                _record_ingest_error(
                    conn,
                    meta,
                    "agy_stdout",
                    "malformed_file",
                    "no valid JSON object found in agy stdout",
                    stats,
                )
                _upsert_cursor(conn, meta, "agy_stdout", meta["file_size"], malformed_lines=1)
        else:
            with conn:
                _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
                _upsert_cursor(conn, meta, "agy_stdout", meta["file_size"], malformed_lines=0)
        return

    raw_u = parsed.get("usage")
    if isinstance(raw_u, dict):
        inp = _safe_int(raw_u.get("input_tokens"))
        outp = _safe_int(raw_u.get("output_tokens"))
        think = _safe_int(raw_u.get("thinking_tokens"))
        cache_read = _safe_int(
            raw_u.get("cache_read_input_tokens")
            if raw_u.get("cache_read_input_tokens") is not None
            else (raw_u.get("cache_read_tokens") if raw_u.get("cache_read_tokens") is not None else raw_u.get("cache_read"))
        )
        computed_total = inp + outp
        raw_total = raw_u.get("total_tokens")
        if raw_total is not None and not isinstance(raw_total, bool):
            reported_total = _safe_int(raw_total)
            mismatch = 1 if reported_total != computed_total else 0
        else:
            reported_total = computed_total
            mismatch = 0

        actual_model = parsed.get("model") if isinstance(parsed.get("model"), str) else None
        with conn:
            _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
            if tracker is not None:
                tracker.snapshot(conn, "agy_usage", dispatch_id)
                if actual_model:
                    tracker.snapshot(conn, "dispatches", dispatch_id)
            conn.execute(
                """
                INSERT INTO agy_usage (
                    dispatch_id, input_tokens, output_tokens, thinking_tokens,
                    cache_read_tokens, reported_total_tokens, computed_total_tokens,
                    total_mismatch, quality
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'reported')
                ON CONFLICT(dispatch_id) DO UPDATE SET
                    input_tokens = excluded.input_tokens,
                    output_tokens = excluded.output_tokens,
                    thinking_tokens = excluded.thinking_tokens,
                    cache_read_tokens = excluded.cache_read_tokens,
                    reported_total_tokens = excluded.reported_total_tokens,
                    computed_total_tokens = excluded.computed_total_tokens,
                    total_mismatch = excluded.total_mismatch,
                    quality = 'reported'
                """,
                (dispatch_id, inp, outp, think, cache_read, reported_total, computed_total, mismatch),
            )
            if actual_model:
                conn.execute(
                    "UPDATE dispatches SET actual_model = COALESCE(?, actual_model) WHERE dispatch_id = ?",
                    (actual_model.strip(), dispatch_id),
                )
            _upsert_cursor(conn, meta, "agy_stdout", meta["file_size"])
    else:
        with conn:
            _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
            _upsert_cursor(conn, meta, "agy_stdout", meta["file_size"])


def _ingest_wrapper_record(conn, path, runs_dir, stats, tracker=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    unchanged = (
        cur is not None
        and cur["file_size"] == meta["file_size"]
        and cur["mtime_ns"] == meta["mtime_ns"]
        and cur["head_sha256"] == meta["head_sha256"]
    )
    if unchanged:
        stats["files_skipped_unchanged"] += 1
        if cur["malformed_lines"]:
            return
    else:
        stats["files_scanned"] += 1

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            rec = json.load(fh)
    except Exception as exc:
        if not unchanged:
            with conn:
                _record_ingest_error(
                    conn,
                    meta,
                    "wrapper_run",
                    "malformed_file",
                    f"invalid JSON: {type(exc).__name__}: {exc}",
                    stats,
                )
                _upsert_cursor(conn, meta, "wrapper_run", meta["file_size"], malformed_lines=1)
        return

    if not isinstance(rec, dict):
        if not unchanged:
            with conn:
                _record_ingest_error(
                    conn,
                    meta,
                    "wrapper_run",
                    "malformed_file",
                    f"expected JSON object, got {type(rec).__name__}",
                    stats,
                )
                _upsert_cursor(conn, meta, "wrapper_run", meta["file_size"], malformed_lines=1)
        return

    run_id = str(rec.get("run_id") or os.path.splitext(os.path.basename(path))[0])
    pid = _safe_int_opt(rec.get("pid"))
    cwd = rec.get("cwd") if isinstance(rec.get("cwd"), str) else None
    argv = rec.get("argv")
    argv0 = None
    w_args_preview = None
    if isinstance(argv, list) and argv and argv[0]:
        argv0 = redact_text(str(argv[0]).replace("\\", "/").rsplit("/", 1)[-1])
        if len(argv) > 1:
            w_args_preview = redact_text(" ".join(str(x) for x in argv[1:]))[:200]
    model = rec.get("model") if isinstance(rec.get("model"), str) else None
    w_state = rec.get("state") if isinstance(rec.get("state"), str) else None
    w_verdict = rec.get("verdict") or rec.get("status") or w_state
    if w_verdict is not None:
        w_verdict = str(w_verdict)
    w_exit = _safe_int_opt(rec.get("exit_code"))
    w_start = _to_iso_utc(rec.get("started_at") or rec.get("started_at_utc") or rec.get("created_at"))
    w_end = _to_iso_utc(rec.get("ended_at") or rec.get("ended_at_utc"))
    w_dur = _safe_float_opt(rec.get("duration_seconds"))
    if w_dur is None:
        w_dur = _duration_seconds(w_start, w_end)

    proj_id = project_hash(cwd) if cwd and cwd.strip() else None
    dispatch_id = None

    if not unchanged:
        with conn:
            _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
            if cwd and cwd.strip():
                proj_id = _ensure_project(conn, cwd, quality="reported", tracker=tracker)
            existing = _find_matching_dispatch(conn, run_id=run_id, guard_pid=pid, project_id=proj_id, started_utc=w_start)
            if existing is not None:
                dispatch_id = existing["dispatch_id"]
                if tracker is not None:
                    tracker.snapshot(conn, "dispatches", dispatch_id)
                conn.execute(
                    """
                    UPDATE dispatches SET
                        project_id = COALESCE(project_id, ?),
                        run_id = COALESCE(run_id, ?),
                        guard_pid = COALESCE(guard_pid, ?),
                        requested_model = COALESCE(?, requested_model),
                        args_preview = COALESCE(args_preview, ?),
                        wrapper_argv0 = ?,
                        wrapper_state = ?,
                        wrapper_verdict = ?,
                        wrapper_exit_code = ?,
                        wrapper_started_utc = ?,
                        wrapper_ended_utc = ?,
                        wrapper_duration_s = ?,
                        wrapper_quality = 'reported'
                    WHERE dispatch_id = ?
                    """,
                    (
                        proj_id,
                        run_id,
                        pid,
                        model,
                        w_args_preview,
                        argv0,
                        w_state,
                        w_verdict,
                        w_exit,
                        w_start,
                        w_end,
                        w_dur,
                        dispatch_id,
                    ),
                )
            else:
                dispatch_id = f"run:{run_id}"
                if tracker is not None:
                    tracker.snapshot(conn, "dispatches", dispatch_id)
                conn.execute(
                    """
                    INSERT INTO dispatches (
                        dispatch_id, project_id, run_id, guard_pid, requested_model, args_preview,
                        wrapper_argv0, wrapper_state, wrapper_verdict, wrapper_exit_code,
                        wrapper_started_utc, wrapper_ended_utc, wrapper_duration_s,
                        wrapper_quality, guard_quality, time_source, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reported', 'unavailable', 'wrapper', 'reported')
                    """,
                    (
                        dispatch_id,
                        proj_id,
                        run_id,
                        pid,
                        model,
                        w_args_preview,
                        argv0,
                        w_state,
                        w_verdict,
                        w_exit,
                        w_start,
                        w_end,
                        w_dur,
                    ),
                )
            _refresh_dispatch_derived(conn, dispatch_id)
            _upsert_cursor(conn, meta, "wrapper_run", meta["file_size"], project_hash_val=proj_id)
    else:
        existing = conn.execute("SELECT dispatch_id FROM dispatches WHERE run_id = ?", (run_id,)).fetchone()
        if existing is not None:
            dispatch_id = existing["dispatch_id"]

    if dispatch_id:
        stdout_cand = rec.get("stdout_path")
        if not (isinstance(stdout_cand, str) and os.path.isfile(stdout_cand)):
            fallback = os.path.join(runs_dir, f"{run_id}.out")
            stdout_cand = fallback if os.path.isfile(fallback) else None
        if stdout_cand:
            _ingest_agy_stdout(conn, stdout_cand, dispatch_id, stats, tracker=tracker)


def _ingest_guard_state(conn, path, stats, tracker=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    if (
        cur is not None
        and cur["file_size"] == meta["file_size"]
        and cur["mtime_ns"] == meta["mtime_ns"]
        and cur["head_sha256"] == meta["head_sha256"]
    ):
        stats["files_skipped_unchanged"] += 1
        return
    stats["files_scanned"] += 1

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            gs = json.load(fh)
    except Exception as exc:
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "guard_state",
                "malformed_file",
                f"invalid JSON: {type(exc).__name__}: {exc}",
                stats,
            )
            _upsert_cursor(conn, meta, "guard_state", meta["file_size"], malformed_lines=1)
        return
    if not isinstance(gs, dict):
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "guard_state",
                "malformed_file",
                f"expected JSON object, got {type(gs).__name__}",
                stats,
            )
            _upsert_cursor(conn, meta, "guard_state", meta["file_size"], malformed_lines=1)
        return

    guard_pid = _safe_int_opt(gs.get("guard_pid"))
    if guard_pid is None:
        guard_pid = _safe_int_opt(os.path.splitext(os.path.basename(path))[0])
    run_id = gs.get("run_id") if isinstance(gs.get("run_id"), str) and gs["run_id"].strip() else None
    cwd = gs.get("cwd") if isinstance(gs.get("cwd"), str) else None
    g_state = gs.get("state") if isinstance(gs.get("state"), str) else None
    g_start = _to_iso_utc(gs.get("started_utc"))
    g_end = _to_iso_utc(gs.get("ended_utc"))
    if g_end is not None:
        g_end_quality = "measured"
    elif (g_state or "").strip().lower() != "running":
        g_end = _to_iso_utc(meta["mtime_ns"] / 1_000_000_000.0)
        g_end_quality = "estimated" if g_end is not None else "unavailable"
    else:
        g_end_quality = "unavailable"
    g_exit = _safe_int_opt(gs.get("exit_code"))
    g_dur = _duration_seconds(g_start, g_end)
    raw_args_prev = gs.get("args_preview")
    g_args_prev = redact_text(raw_args_prev.strip())[:200] if isinstance(raw_args_prev, str) and raw_args_prev.strip() else None

    with conn:
        _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
        proj_id = _ensure_project(conn, cwd, quality="measured", tracker=tracker) if cwd and cwd.strip() else None
        existing = _find_matching_dispatch(
            conn,
            run_id=run_id,
            guard_pid=guard_pid,
            project_id=proj_id,
            started_utc=g_start,
        )
        if existing is not None:
            dispatch_id = existing["dispatch_id"]
            if tracker is not None:
                tracker.snapshot(conn, "dispatches", dispatch_id)
            conn.execute(
                """
                UPDATE dispatches SET
                    project_id = COALESCE(?, project_id),
                    run_id = COALESCE(run_id, ?),
                    guard_pid = COALESCE(?, guard_pid),
                    args_preview = COALESCE(?, args_preview),
                    guard_state = ?,
                    guard_started_utc = ?,
                    guard_ended_utc = ?,
                    guard_ended_quality = ?,
                    guard_exit_code = ?,
                    guard_duration_s = ?,
                    guard_quality = 'measured'
                WHERE dispatch_id = ?
                """,
                (proj_id, run_id, guard_pid, g_args_prev, g_state, g_start, g_end, g_end_quality, g_exit, g_dur, dispatch_id),
            )
        else:
            dispatch_id = f"run:{run_id}" if run_id else f"guard:{guard_pid}:{g_start or meta['path_hash'][:12]}"
            if tracker is not None:
                tracker.snapshot(conn, "dispatches", dispatch_id)
            conn.execute(
                """
                INSERT INTO dispatches (
                    dispatch_id, project_id, run_id, guard_pid, args_preview,
                    guard_state, guard_started_utc, guard_ended_utc, guard_ended_quality,
                    guard_exit_code, guard_duration_s,
                    guard_quality, wrapper_quality, time_source, quality
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured', 'unavailable', 'guard', 'measured')
                """,
                (dispatch_id, proj_id, run_id, guard_pid, g_args_prev, g_state, g_start, g_end, g_end_quality, g_exit, g_dur),
            )
        _refresh_dispatch_derived(conn, dispatch_id)
        _upsert_cursor(conn, meta, "guard_state", meta["file_size"], project_hash_val=proj_id)


def _upsert_quota_snapshot(
    conn,
    snapshot_id,
    captured_utc,
    pool,
    weekly_remaining=None,
    h5_remaining=None,
    reset_utc=None,
    weekly_reset_utc=None,
    h5_reset_utc=None,
    blocked=0,
    source_kind=None,
    quality="reported",
    snapshot_role="standalone",
    pair_key=None,
    iteration_num=None,
    attributable_dispatch_id=None,
    attribution_status="unattributable",
    tracker=None,
):
    eff_reset = reset_utc or h5_reset_utc or weekly_reset_utc
    role_val = snapshot_role if snapshot_role in ("before", "after", "standalone") else "standalone"
    attr_stat = "attributable" if attribution_status == "attributable" else "unattributable"
    if tracker is not None:
        tracker.snapshot(conn, "quota_snapshots", snapshot_id)
    conn.execute(
        """
        INSERT INTO quota_snapshots (
            snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining,
            reset_utc, weekly_reset_utc, h5_reset_utc,
            blocked, source_kind, attributable_dispatch_id, attribution_status,
            snapshot_role, pair_key, iteration_num, quality
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(snapshot_id) DO UPDATE SET
            weekly_remaining = COALESCE(excluded.weekly_remaining, quota_snapshots.weekly_remaining),
            h5_remaining = COALESCE(excluded.h5_remaining, quota_snapshots.h5_remaining),
            reset_utc = COALESCE(excluded.reset_utc, quota_snapshots.reset_utc),
            weekly_reset_utc = COALESCE(excluded.weekly_reset_utc, quota_snapshots.weekly_reset_utc),
            h5_reset_utc = COALESCE(excluded.h5_reset_utc, quota_snapshots.h5_reset_utc),
            blocked = excluded.blocked,
            source_kind = COALESCE(excluded.source_kind, quota_snapshots.source_kind),
            attributable_dispatch_id = COALESCE(excluded.attributable_dispatch_id, quota_snapshots.attributable_dispatch_id),
            attribution_status = CASE
                WHEN excluded.attribution_status = 'attributable' THEN 'attributable'
                ELSE quota_snapshots.attribution_status
            END,
            snapshot_role = CASE
                WHEN excluded.snapshot_role != 'standalone' THEN excluded.snapshot_role
                ELSE quota_snapshots.snapshot_role
            END,
            pair_key = COALESCE(excluded.pair_key, quota_snapshots.pair_key),
            iteration_num = COALESCE(excluded.iteration_num, quota_snapshots.iteration_num),
            quality = CASE
                WHEN excluded.quality = 'measured' THEN 'measured'
                ELSE quota_snapshots.quality
            END
        """,
        (
            snapshot_id,
            captured_utc,
            pool,
            weekly_remaining,
            h5_remaining,
            eff_reset,
            weekly_reset_utc,
            h5_reset_utc,
            int(bool(blocked)),
            source_kind,
            attributable_dispatch_id,
            attr_stat,
            role_val,
            pair_key,
            iteration_num,
            quality,
        ),
    )


def record_live_usage_snapshot(db_path, usage_payload):
    """Record a live fail-closed `fetch_usage` result into quota_snapshots with quality='measured'."""
    if not isinstance(usage_payload, dict) or usage_payload.get("status") != "known":
        raise ValueError("usage_payload must have status=='known'")
    pools = usage_payload.get("pools")
    if not isinstance(pools, dict) or not pools:
        raise ValueError("usage_payload has no pools")
    captured_utc = _to_iso_utc(usage_payload.get("fetched_utc")) or _utc_now_iso()
    conn = connect(db_path, auto_migrate=True)
    recorded = 0
    try:
        with conn:
            for pool_name, pinfo in pools.items():
                if not isinstance(pinfo, dict) or pinfo.get("status") != "known":
                    continue
                w_obj = pinfo.get("weekly") if isinstance(pinfo.get("weekly"), dict) else {}
                h5_obj = pinfo.get("5h") if isinstance(pinfo.get("5h"), dict) else {}
                w_rem = _safe_float_opt(w_obj.get("remaining_fraction"))
                h5_rem = _safe_float_opt(h5_obj.get("remaining_fraction"))
                w_reset = _to_iso_utc(w_obj.get("reset_time") or w_obj.get("reset_utc"))
                h5_reset = _to_iso_utc(h5_obj.get("reset_time") or h5_obj.get("reset_utc"))
                sid = sha256_hex(f"usage|{captured_utc}|{pool_name}", length=24)
                _upsert_quota_snapshot(
                    conn,
                    sid,
                    captured_utc,
                    str(pool_name).strip(),
                    weekly_remaining=w_rem,
                    h5_remaining=h5_rem,
                    reset_utc=h5_reset or w_reset,
                    weekly_reset_utc=w_reset,
                    h5_reset_utc=h5_reset,
                    blocked=1 if (w_rem is not None and w_rem <= 0) or (h5_rem is not None and h5_rem <= 0) else 0,
                    source_kind="fetch_usage",
                    quality="measured",
                )
                recorded += 1
    finally:
        conn.close()
    return {"ok": True, "captured_utc": captured_utc, "pools_recorded": recorded}


def _ingest_quota_file(conn, path, stats, tracker=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    if (
        cur is not None
        and cur["file_size"] == meta["file_size"]
        and cur["mtime_ns"] == meta["mtime_ns"]
        and cur["head_sha256"] == meta["head_sha256"]
    ):
        stats["files_skipped_unchanged"] += 1
        return
    stats["files_scanned"] += 1
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception as exc:
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "quota_json",
                "malformed_file",
                f"invalid JSON: {type(exc).__name__}: {exc}",
                stats,
            )
            _upsert_cursor(conn, meta, "quota_json", meta["file_size"], malformed_lines=1)
        return
    if not isinstance(data, dict):
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "quota_json",
                "malformed_file",
                f"expected JSON object, got {type(data).__name__}",
                stats,
            )
            _upsert_cursor(conn, meta, "quota_json", meta["file_size"], malformed_lines=1)
        return

    mtime_iso = _to_iso_utc(meta["mtime_ns"] / 1_000_000_000.0) or _utc_now_iso()
    with conn:
        _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
        pools = data.get("pools")
        if isinstance(pools, dict):
            file_q = data.get("quality") if data.get("quality") in ("measured", "reported") else "reported"
            for pool_name, ent in pools.items():
                if not isinstance(ent, dict) or not str(pool_name).strip():
                    continue
                cap = _to_iso_utc(ent.get("recorded_utc") or data.get("fetched_utc") or data.get("utc")) or mtime_iso
                w_rem = None
                h5_rem = None
                w_reset = _to_iso_utc(ent.get("weekly_reset_utc") or ent.get("weekly_reset_time"))
                h5_reset = _to_iso_utc(ent.get("h5_reset_utc") or ent.get("h5_reset_time"))
                if isinstance(ent.get("weekly"), dict):
                    w_rem = _safe_float_opt(ent["weekly"].get("remaining_fraction"))
                    w_reset = _to_iso_utc(ent["weekly"].get("reset_time") or ent["weekly"].get("reset_utc")) or w_reset
                elif ent.get("weekly_remaining") is not None:
                    w_rem = _safe_float_opt(ent.get("weekly_remaining"))
                if isinstance(ent.get("5h"), dict):
                    h5_rem = _safe_float_opt(ent["5h"].get("remaining_fraction"))
                    h5_reset = _to_iso_utc(ent["5h"].get("reset_time") or ent["5h"].get("reset_utc")) or h5_reset
                elif ent.get("h5_remaining") is not None:
                    h5_rem = _safe_float_opt(ent.get("h5_remaining"))
                reset_utc = _to_iso_utc(ent.get("reset_utc") or ent.get("reset_time")) or h5_reset or w_reset
                ent_q = ent.get("quality") if ent.get("quality") in ("measured", "reported") else file_q
                sid = sha256_hex(f"quota_pool|{cap}|{pool_name}", length=24)
                _upsert_quota_snapshot(
                    conn,
                    sid,
                    cap,
                    str(pool_name),
                    weekly_remaining=w_rem,
                    h5_remaining=h5_rem,
                    reset_utc=reset_utc,
                    weekly_reset_utc=w_reset,
                    h5_reset_utc=h5_reset,
                    blocked=1 if ent.get("blocked") else 0,
                    source_kind=ent.get("source_kind") or data.get("source_kind") or "quota_json",
                    quality=ent_q,
                    tracker=tracker,
                )

        history = data.get("history")
        if isinstance(history, list):
            for item in history:
                if not isinstance(item, dict) or not item.get("pool"):
                    continue
                cap = _to_iso_utc(item.get("utc")) or mtime_iso
                pool_name = str(item["pool"])
                ev = str(item.get("event") or "event")
                sid = sha256_hex(f"quota_hist|{cap}|{pool_name}|{ev}", length=24)
                _upsert_quota_snapshot(
                    conn,
                    sid,
                    cap,
                    pool_name,
                    reset_utc=_to_iso_utc(item.get("reset_utc")),
                    blocked=1 if ev == "blocked" else 0,
                    source_kind="quota_history",
                    tracker=tracker,
                )

        groups = ((data.get("command") or {}).get("data") or {}).get("groups")
        if isinstance(groups, list):
            cap = _to_iso_utc(data.get("fetched_utc") or data.get("utc")) or mtime_iso
            for g in groups:
                if not isinstance(g, dict) or not g.get("name"):
                    continue
                pool_name = str(g["name"]).strip()
                w_rem = None
                h5_rem = None
                w_reset = None
                h5_reset = None
                for b in g.get("buckets") or []:
                    if not isinstance(b, dict):
                        continue
                    win = b.get("window")
                    if win == "weekly":
                        w_rem = _safe_float_opt(b.get("remaining_fraction"))
                        w_reset = _to_iso_utc(b.get("reset_time") or b.get("reset_utc")) or w_reset
                    elif win == "5h":
                        h5_rem = _safe_float_opt(b.get("remaining_fraction"))
                        h5_reset = _to_iso_utc(b.get("reset_time") or b.get("reset_utc")) or h5_reset
                reset_utc = h5_reset or w_reset
                sid = sha256_hex(f"usage|{cap}|{pool_name}", length=24)
                _upsert_quota_snapshot(
                    conn,
                    sid,
                    cap,
                    pool_name,
                    weekly_remaining=w_rem,
                    h5_remaining=h5_rem,
                    reset_utc=reset_utc,
                    weekly_reset_utc=w_reset,
                    h5_reset_utc=h5_reset,
                    blocked=0,
                    source_kind="usage_json",
                    tracker=tracker,
                )

        _upsert_cursor(conn, meta, "quota_json", meta["file_size"])


def _ingest_model_stats(conn, path, stats, tracker=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    if (
        cur is not None
        and cur["file_size"] == meta["file_size"]
        and cur["mtime_ns"] == meta["mtime_ns"]
        and cur["head_sha256"] == meta["head_sha256"]
    ):
        stats["files_skipped_unchanged"] += 1
        return
    stats["files_scanned"] += 1
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception as exc:
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "model_stats",
                "malformed_file",
                f"invalid JSON: {type(exc).__name__}: {exc}",
                stats,
            )
            _upsert_cursor(conn, meta, "model_stats", meta["file_size"], malformed_lines=1)
        return
    if not isinstance(data, dict):
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "model_stats",
                "malformed_file",
                f"expected JSON object, got {type(data).__name__}",
                stats,
            )
            _upsert_cursor(conn, meta, "model_stats", meta["file_size"], malformed_lines=1)
        return

    bmc = data.get("by_model_category")
    mtime_iso = _to_iso_utc(meta["mtime_ns"] / 1_000_000_000.0) or _utc_now_iso()
    with conn:
        _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
        if isinstance(bmc, dict):
            for key, ent in bmc.items():
                if not isinstance(ent, dict):
                    continue
                model_name = ent.get("model")
                category = ent.get("category") or "general"
                toks = ent.get("tokens") if isinstance(ent.get("tokens"), dict) else None
                if toks is not None:
                    dev_tokens = _safe_int(toks.get("input_tokens")) + _safe_int(toks.get("output_tokens"))
                    dev_q = "reported"
                else:
                    dev_tokens = None
                    dev_q = "unavailable"
                passes = _safe_int_opt(ent.get("passes"))
                fails = _safe_int_opt(ent.get("fails"))
                test_q = "reported" if (passes is not None or fails is not None) else "unavailable"
                act_id = f"model_stats:{key}"
                if tracker is not None:
                    tracker.snapshot(conn, "activities", act_id)
                conn.execute(
                    """
                    INSERT INTO activities (
                        activity_id, requested_model, actual_model, task_category,
                        dev_tokens, dev_tokens_quality, test_pass, test_fail, test_quality,
                        recorded_utc, source_kind, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'model_stats', 'reported')
                    ON CONFLICT(activity_id) DO UPDATE SET
                        requested_model = excluded.requested_model,
                        actual_model = excluded.actual_model,
                        task_category = excluded.task_category,
                        dev_tokens = excluded.dev_tokens,
                        dev_tokens_quality = excluded.dev_tokens_quality,
                        test_pass = excluded.test_pass,
                        test_fail = excluded.test_fail,
                        test_quality = excluded.test_quality,
                        recorded_utc = excluded.recorded_utc
                    """,
                    (act_id, model_name, model_name, category, dev_tokens, dev_q, passes, fails, test_q, mtime_iso),
                )
        _upsert_cursor(conn, meta, "model_stats", meta["file_size"])


def _infer_last_test_context(st, lt, cur_it):
    """Determine (iteration_num, lt_utc, role, verified_ref) for state.json last_test using timestamp/iteration linkage."""
    lt_utc = _to_iso_utc(lt.get("utc"))
    lt_it = _safe_int_opt(lt.get("iteration"))

    checkpoints = {}
    for cp in (st.get("progress") or {}).get("checkpoints") or ():
        if isinstance(cp, dict) and cp.get("iteration") is not None and cp.get("utc"):
            it_c = _safe_int_opt(cp.get("iteration"))
            ts_c = _to_iso_utc(cp.get("utc"))
            if it_c is not None and ts_c:
                checkpoints[it_c] = ts_c

    snap_starts = {}
    for k, v in (st.get("usage_snapshots") or {}).items():
        if isinstance(v, dict) and isinstance(v.get("before"), dict) and v["before"].get("utc"):
            it_s = _safe_int_opt(k)
            ts_s = _to_iso_utc(v["before"].get("utc"))
            if it_s is not None and ts_s:
                snap_starts[it_s] = ts_s

    lr = st.get("last_run") if isinstance(st.get("last_run"), dict) else {}
    lr_it = _safe_int_opt(lr.get("iteration"))
    lr_utc = _to_iso_utc(lr.get("utc"))

    la = st.get("last_audit") if isinstance(st.get("last_audit"), dict) else {}
    la_it = _safe_int_opt(la.get("iteration"))
    la_utc = _to_iso_utc(la.get("utc"))

    reqs = st.get("requirements") if isinstance(st.get("requirements"), dict) else {}
    verified_iters = set()
    for rinfo in reqs.values():
        if isinstance(rinfo, dict) and str(rinfo.get("status") or "").upper() == "VERIFIED":
            vi = _safe_int_opt(rinfo.get("verified_iteration"))
            if vi is not None:
                verified_iters.add(vi)

    if lt_it is None:
        if lt_utc and cur_it is not None:
            cur_start_cands = [t for t in (snap_starts.get(cur_it), checkpoints.get(cur_it - 1)) if t]
            if cur_start_cands and lt_utc < max(cur_start_cands):
                earlier = [k for k, t in snap_starts.items() if k < cur_it and t <= lt_utc]
                lt_it = max(earlier) if earlier else max(1, cur_it - 1)
            else:
                lt_it = cur_it
        else:
            lt_it = cur_it

    has_final_verify = (cur_it is not None) and (
        (la_it == cur_it) or (str(st.get("status") or "").lower() == "done" and cur_it in verified_iters)
    )
    in_final_iter = (lt_it is not None and cur_it is not None and lt_it == cur_it)

    is_final = False
    verified_ref = None
    if has_final_verify and in_final_iter:
        after_final_start = not (lt_utc and snap_starts.get(cur_it) and lt_utc < snap_starts[cur_it])
        after_final_dispatch = True
        if lr_it == cur_it and lr_utc:
            after_final_dispatch = bool(lt_utc and lt_utc >= lr_utc)
        elif lr_utc and not lt_utc:
            after_final_dispatch = False
        if lt_utc and after_final_start and after_final_dispatch:
            is_final = True
            verified_ref = f"last_audit:it{cur_it}" if la_it == cur_it else f"verify:it{cur_it}"

    role = "final_verified" if is_final else "supervisor_intermediate"
    return lt_it, lt_utc, role, verified_ref


def _ingest_project_state(conn, path, stats, tracker=None, state_meta=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    if (
        cur is not None
        and cur["file_size"] == meta["file_size"]
        and cur["mtime_ns"] == meta["mtime_ns"]
        and cur["head_sha256"] == meta["head_sha256"]
    ):
        stats["files_skipped_unchanged"] += 1
        return
    stats["files_scanned"] += 1
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            st = json.load(fh)
    except Exception as exc:
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "project_state",
                "malformed_file",
                f"invalid JSON: {type(exc).__name__}: {exc}",
                stats,
            )
            _upsert_cursor(conn, meta, "project_state", meta["file_size"], malformed_lines=1)
        return
    if not isinstance(st, dict):
        with conn:
            _record_ingest_error(
                conn,
                meta,
                "project_state",
                "malformed_file",
                f"expected JSON object, got {type(st).__name__}",
                stats,
            )
            _upsert_cursor(conn, meta, "project_state", meta["file_size"], malformed_lines=1)
        return

    mtime_iso = _to_iso_utc(meta["mtime_ns"] / 1_000_000_000.0) or _utc_now_iso()
    proj_path = st.get("project")

    with conn:
        _clear_ingest_error(conn, meta["path_hash"], "malformed_file")
        proj_id = _ensure_project(conn, proj_path, quality="declared", tracker=tracker) if proj_path else None

        # Account-wide usage_snapshots (stored WITHOUT project column, deduped by utc+pool)
        snaps = st.get("usage_snapshots")
        if isinstance(snaps, dict):
            for _it_key, labels in snaps.items():
                if not isinstance(labels, dict):
                    continue
                snap_it_num = _safe_int_opt(_it_key)
                for _lbl, snap in labels.items():
                    if not isinstance(snap, dict):
                        continue
                    pools = snap.get("pools")
                    if not isinstance(pools, dict) or not pools:
                        continue
                    cap = _to_iso_utc(snap.get("utc")) or mtime_iso
                    lbl_norm = str(_lbl or "").strip().lower()
                    s_role = lbl_norm if lbl_norm in ("before", "after") else "standalone"
                    p_key = (
                        f"{proj_id}:it:{_it_key}"
                        if (proj_id and s_role in ("before", "after"))
                        else (f"state:it:{_it_key}" if s_role in ("before", "after") else None)
                    )
                    for pool_name, pinfo in pools.items():
                        if not isinstance(pinfo, dict) or not str(pool_name).strip():
                            continue
                        w_raw = pinfo.get("weekly")
                        h5_raw = pinfo.get("5h")
                        w_rem = _safe_float_opt(w_raw.get("remaining_fraction") if isinstance(w_raw, dict) else w_raw)
                        h5_rem = _safe_float_opt(h5_raw.get("remaining_fraction") if isinstance(h5_raw, dict) else h5_raw)
                        w_reset = _to_iso_utc(
                            pinfo.get("weekly_reset_utc")
                            or pinfo.get("weekly_reset_time")
                            or (w_raw.get("reset_time") or w_raw.get("reset_utc") if isinstance(w_raw, dict) else None)
                        )
                        h5_reset = _to_iso_utc(
                            pinfo.get("h5_reset_utc")
                            or pinfo.get("h5_reset_time")
                            or (h5_raw.get("reset_time") or h5_raw.get("reset_utc") if isinstance(h5_raw, dict) else None)
                        )
                        reset_utc = _to_iso_utc(pinfo.get("reset_utc") or pinfo.get("reset_time")) or h5_reset or w_reset
                        sid = sha256_hex(f"usage|{cap}|{pool_name}", length=24)
                        _upsert_quota_snapshot(
                            conn,
                            sid,
                            cap,
                            str(pool_name),
                            weekly_remaining=w_rem,
                            h5_remaining=h5_rem,
                            reset_utc=reset_utc,
                            weekly_reset_utc=w_reset,
                            h5_reset_utc=h5_reset,
                            blocked=0,
                            source_kind="state_usage_snapshot",
                            snapshot_role=s_role,
                            pair_key=p_key,
                            iteration_num=snap_it_num,
                            tracker=tracker,
                        )

        # O4 dispatch records -> dispatches enrichment + activities
        plugin_ver = st.get("plugin_version") if isinstance(st.get("plugin_version"), str) else None
        dispatches = st.get("dispatches")
        if isinstance(dispatches, list) and proj_id:
            for idx, d in enumerate(dispatches):
                if not isinstance(d, dict):
                    continue
                it_num = _safe_int_opt(d.get("iteration"))
                iter_id = _ensure_iteration(conn, proj_id, it_num, quality="declared", tracker=tracker)
                run_id = d.get("run_id") if isinstance(d.get("run_id"), str) and d["run_id"].strip() else None
                decision_id = d.get("decision_id") if isinstance(d.get("decision_id"), str) and d["decision_id"].strip() else None
                model_name = d.get("model") if isinstance(d.get("model"), str) else None
                sel_reason = redact_text(d.get("selection_reason") or "")
                risk_class = d.get("risk_class") if isinstance(d.get("risk_class"), str) else None
                decl_cat = d.get("category") if isinstance(d.get("category"), str) else None
                raw_head = d.get("head") if isinstance(d.get("head"), str) and d["head"].strip() else None
                if raw_head is not None and not is_valid_commit_sha(raw_head):
                    err_hash = sha256_hex(f"invalid_git_range:{meta['path_hash']}:{idx}")
                    err_meta = {
                        "path_hash": err_hash,
                        "redacted_path": meta["redacted_path"],
                        "file_name": meta["file_name"],
                        "mtime_ns": meta["mtime_ns"],
                    }
                    _record_ingest_error(
                        conn,
                        err_meta,
                        "project_state",
                        "invalid_git_range",
                        f"invalid git head_commit skipped: {redact_text(raw_head[:80])}",
                        stats,
                        count_as_malformed_file=False,
                    )
                    commit_head = None
                else:
                    commit_head = raw_head
                    _clear_ingest_error(
                        conn,
                        sha256_hex(f"invalid_git_range:{meta['path_hash']}:{idx}"),
                        "invalid_git_range",
                    )
                raw_paths = d.get("paths") if isinstance(d.get("paths"), list) else []
                decl_paths_json = json.dumps([redact_text(str(p)) for p in raw_paths if str(p).strip()]) if raw_paths else None
                raw_hints = d.get("risk_hints") if isinstance(d.get("risk_hints"), list) else []
                risk_hints_json = json.dumps([redact_text(str(h)) for h in raw_hints if str(h).strip()]) if raw_hints else None
                rec_utc = _to_iso_utc(d.get("utc"))
                brief_utc = _to_iso_utc(d.get("brief_utc"))
                verdict_utc = _to_iso_utc(d.get("verdict_utc"))

                dispatch_id = None
                actual_model = None
                guard_dur = None
                guard_dur_q = "unavailable"
                dev_tokens = None
                dev_tokens_q = "unavailable"
                act_quality = "declared"

                if run_id:
                    drow = conn.execute("SELECT * FROM dispatches WHERE run_id = ?", (run_id,)).fetchone()
                    if drow is not None:
                        dispatch_id = drow["dispatch_id"]
                        if tracker is not None:
                            tracker.snapshot(conn, "dispatches", dispatch_id)
                        conn.execute(
                            """
                            UPDATE dispatches SET
                                project_id = COALESCE(project_id, ?),
                                iteration_id = COALESCE(iteration_id, ?),
                                requested_model = COALESCE(requested_model, ?),
                                selection_reason = COALESCE(?, selection_reason),
                                risk_class = COALESCE(?, risk_class),
                                commit_head = COALESCE(?, commit_head),
                                declared_paths_json = COALESCE(?, declared_paths_json),
                                risk_hints_json = COALESCE(?, risk_hints_json),
                                plugin_version = COALESCE(?, plugin_version),
                                decision_id = COALESCE(?, decision_id)
                            WHERE dispatch_id = ?
                            """,
                            (
                                proj_id, iter_id, model_name, sel_reason, risk_class,
                                commit_head, decl_paths_json, risk_hints_json, plugin_ver, decision_id, dispatch_id,
                            ),
                        )
                        actual_model = drow["actual_model"]
                        if drow["guard_duration_s"] is not None:
                            guard_dur = drow["guard_duration_s"]
                            guard_dur_q = drow["guard_ended_quality"] or "measured"
                            act_quality = "measured" if guard_dur_q == "measured" else "estimated"
                        urow = conn.execute(
                            "SELECT computed_total_tokens FROM agy_usage WHERE dispatch_id = ?",
                            (dispatch_id,),
                        ).fetchone()
                        if urow is not None:
                            dev_tokens = urow["computed_total_tokens"]
                            dev_tokens_q = "reported"

                act_key = run_id or rec_utc or f"idx:{idx}"
                act_id = f"o4_dispatch:{proj_id}:{act_key}"
                if tracker is not None:
                    tracker.snapshot(conn, "activities", act_id)
                conn.execute(
                    """
                    INSERT INTO activities (
                        activity_id, project_id, iteration_id, phase, dispatch_id, decision_id,
                        requested_model, actual_model, selection_reason,
                        task_category, declared_category, computed_risk, declared_risk, risk_hints_json,
                        dev_tokens, dev_tokens_quality,
                        guard_duration_s, guard_duration_quality,
                        plugin_version, brief_utc, verdict_utc,
                        recorded_utc, source_kind, quality
                    ) VALUES (?, ?, ?, 'dispatch', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'o4_dispatch', ?)
                    ON CONFLICT(activity_id) DO UPDATE SET
                        project_id = excluded.project_id,
                        iteration_id = COALESCE(excluded.iteration_id, activities.iteration_id),
                        dispatch_id = COALESCE(excluded.dispatch_id, activities.dispatch_id),
                        decision_id = COALESCE(excluded.decision_id, activities.decision_id),
                        requested_model = COALESCE(excluded.requested_model, activities.requested_model),
                        actual_model = COALESCE(excluded.actual_model, activities.actual_model),
                        selection_reason = COALESCE(excluded.selection_reason, activities.selection_reason),
                        task_category = COALESCE(excluded.task_category, activities.task_category),
                        declared_category = COALESCE(excluded.declared_category, activities.declared_category),
                        computed_risk = COALESCE(excluded.computed_risk, activities.computed_risk),
                        declared_risk = COALESCE(excluded.declared_risk, activities.declared_risk),
                        risk_hints_json = COALESCE(excluded.risk_hints_json, activities.risk_hints_json),
                        dev_tokens = COALESCE(excluded.dev_tokens, activities.dev_tokens),
                        dev_tokens_quality = CASE
                            WHEN excluded.dev_tokens IS NOT NULL THEN excluded.dev_tokens_quality
                            ELSE activities.dev_tokens_quality
                        END,
                        guard_duration_s = COALESCE(excluded.guard_duration_s, activities.guard_duration_s),
                        guard_duration_quality = CASE
                            WHEN excluded.guard_duration_s IS NOT NULL THEN excluded.guard_duration_quality
                            ELSE activities.guard_duration_quality
                        END,
                        plugin_version = COALESCE(excluded.plugin_version, activities.plugin_version),
                        brief_utc = COALESCE(excluded.brief_utc, activities.brief_utc),
                        verdict_utc = COALESCE(excluded.verdict_utc, activities.verdict_utc),
                        recorded_utc = COALESCE(excluded.recorded_utc, activities.recorded_utc),
                        quality = CASE
                            WHEN excluded.quality = 'measured' THEN 'measured'
                            WHEN excluded.quality = 'estimated' AND activities.quality != 'measured' THEN 'estimated'
                            ELSE activities.quality
                        END
                    """,
                    (
                        act_id,
                        proj_id,
                        iter_id,
                        dispatch_id,
                        decision_id,
                        model_name,
                        actual_model,
                        sel_reason,
                        decl_cat,
                        decl_cat,
                        risk_class,
                        risk_class,
                        risk_hints_json,
                        dev_tokens,
                        dev_tokens_q,
                        guard_dur,
                        guard_dur_q,
                        plugin_ver,
                        brief_utc,
                        verdict_utc,
                        rec_utc,
                        act_quality,
                    ),
                )

        # Structured state.json tasks, findings, last_test, phase_events, interventions
        if proj_id:
            cur_it = _safe_int_opt(st.get("iteration"))
            cur_iter_id = _ensure_iteration(conn, proj_id, cur_it, quality="declared", tracker=tracker) if cur_it is not None else None

            reqs = st.get("requirements")
            if isinstance(reqs, dict):
                for rid, rinfo in reqs.items():
                    if not isinstance(rinfo, dict):
                        continue
                    task_id = f"{proj_id}:req:{rid}"
                    if tracker is not None:
                        tracker.snapshot(conn, "tasks", task_id)
                    conn.execute(
                        """
                        INSERT INTO tasks (task_id, project_id, external_ref, title, status, quality)
                        VALUES (?, ?, ?, ?, ?, 'declared')
                        ON CONFLICT(task_id) DO UPDATE SET
                            title = COALESCE(excluded.title, tasks.title),
                            status = COALESCE(excluded.status, tasks.status)
                        """,
                        (task_id, proj_id, str(rid), redact_text(str(rinfo.get("text") or ""))[:300], str(rinfo.get("status") or "OPEN")),
                    )

            findings = st.get("findings")
            if isinstance(findings, dict):
                iter_reopens = {}
                for fid, finfo in findings.items():
                    if not isinstance(finfo, dict):
                        continue
                    hist = finfo.get("history") if isinstance(finfo.get("history"), list) else []
                    opened_it = cur_it
                    closed_it = None
                    for h in hist:
                        if isinstance(h, dict):
                            if h.get("event") == "opened" and h.get("iteration") is not None:
                                opened_it = _safe_int_opt(h.get("iteration"))
                            elif h.get("event") == "closed" and h.get("iteration") is not None:
                                closed_it = _safe_int_opt(h.get("iteration"))
                    f_iter_id = _ensure_iteration(conn, proj_id, opened_it, quality="declared", tracker=tracker) if opened_it is not None else cur_iter_id
                    res_iter_id = _ensure_iteration(conn, proj_id, closed_it, quality="declared", tracker=tracker) if closed_it is not None else None
                    reopens = _safe_int(finfo.get("reopen_count"))
                    if f_iter_id:
                        iter_reopens[f_iter_id] = iter_reopens.get(f_iter_id, 0) + max(1, reopens + 1)
                    db_fid = f"state:{proj_id}:{fid}"
                    if tracker is not None:
                        tracker.snapshot(conn, "findings", db_fid)
                    conn.execute(
                        """
                        INSERT INTO findings (
                            finding_id, iteration_id, project_id, severity, category, origin,
                            status, resolved_iteration_id, finding_code, summary, reopen_count, quality
                        ) VALUES (?, ?, ?, ?, ?, 'supervisor_state', ?, ?, ?, ?, ?, 'reported')
                        ON CONFLICT(finding_id) DO UPDATE SET
                            status = excluded.status,
                            resolved_iteration_id = COALESCE(excluded.resolved_iteration_id, findings.resolved_iteration_id),
                            summary = COALESCE(excluded.summary, findings.summary),
                            reopen_count = excluded.reopen_count
                        """,
                        (
                            db_fid,
                            f_iter_id,
                            proj_id,
                            str(finfo.get("severity") or "medium"),
                            str(finfo.get("category") or "defect"),
                            str(finfo.get("status") or "open"),
                            res_iter_id,
                            str(fid),
                            redact_text(str(finfo.get("text") or ""))[:300],
                            reopens,
                        ),
                    )
                for f_iid, cnt in iter_reopens.items():
                    if tracker is not None:
                        tracker.snapshot(conn, "iterations", f_iid)
                    conn.execute(
                        "UPDATE iterations SET correction_count = MAX(correction_count, ?) WHERE iteration_id = ?",
                        (cnt, f_iid),
                    )

            lt = st.get("last_test")
            if isinstance(lt, dict) and lt.get("command"):
                ec = _safe_int_opt(lt.get("exit_code"))
                lt_it, lt_utc, lt_role, lt_ver_ref = _infer_last_test_context(st, lt, cur_it)
                lt_iter_id = (
                    _ensure_iteration(conn, proj_id, lt_it, quality="declared", tracker=tracker)
                    if lt_it is not None
                    else cur_iter_id
                )
                tr_id = f"state_test:{proj_id}:{lt_it if lt_it is not None else 0}"
                lt_parts = []
                for k in ("summary", "output", "stdout"):
                    v = lt.get(k)
                    if isinstance(v, str) and v.strip():
                        lt_parts.append(v)
                tail_val = lt.get("tail")
                if isinstance(tail_val, list):
                    lt_parts.extend(str(x) for x in tail_val if x is not None)
                elif isinstance(tail_val, str) and tail_val.strip():
                    lt_parts.append(tail_val)
                parsed_lt = _parse_test_log_counts("\n".join(lt_parts)) if lt_parts else {"has_counts": False}
                exp_passed = _safe_int_opt(lt.get("passed"))
                exp_failed = _safe_int_opt(lt.get("failed"))
                if parsed_lt.get("has_counts"):
                    tr_passed = parsed_lt["passed"]
                    tr_failed = parsed_lt["failed"]
                    tr_errors = parsed_lt["errors"]
                    tr_skipped = parsed_lt["skipped"]
                    tr_quality = "reported"
                elif exp_passed is not None and exp_failed is not None and not parsed_lt.get("parts"):
                    tr_passed = exp_passed
                    tr_failed = exp_failed
                    tr_errors = _safe_int(lt.get("errors"))
                    tr_skipped = _safe_int(lt.get("skipped"))
                    tr_quality = "reported"
                else:
                    tr_passed = None
                    tr_failed = None
                    tr_errors = None
                    tr_skipped = None
                    tr_quality = "unavailable"
                tr_dur = _safe_float_opt(lt.get("seconds"))
                if tr_dur is None and parsed_lt.get("duration_s") is not None:
                    tr_dur = parsed_lt.get("duration_s")
                if tracker is not None:
                    tracker.snapshot(conn, "test_runs", tr_id)
                conn.execute(
                    """
                    INSERT INTO test_runs (
                        test_run_id, iteration_id, project_id, command, execution_kind,
                        passed, failed, errors, skipped, duration_s, exit_code,
                        role, recorded_utc, verified_ref, quality
                    ) VALUES (?, ?, ?, ?, 'deterministic_exec', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(test_run_id) DO UPDATE SET
                        iteration_id = excluded.iteration_id,
                        command = excluded.command,
                        passed = excluded.passed,
                        failed = excluded.failed,
                        errors = excluded.errors,
                        skipped = excluded.skipped,
                        duration_s = excluded.duration_s,
                        exit_code = excluded.exit_code,
                        role = excluded.role,
                        recorded_utc = COALESCE(excluded.recorded_utc, test_runs.recorded_utc),
                        verified_ref = excluded.verified_ref,
                        quality = excluded.quality
                    """,
                    (
                        tr_id,
                        lt_iter_id,
                        proj_id,
                        redact_text(str(lt.get("command")))[:200],
                        tr_passed,
                        tr_failed,
                        tr_errors,
                        tr_skipped,
                        tr_dur,
                        ec,
                        lt_role,
                        lt_utc,
                        lt_ver_ref,
                        tr_quality,
                    ),
                )
                _upsert_test_run_parts(conn, tr_id, parsed_lt.get("parts") or [], "reported")

            if state_meta is not None:
                reqs_d = st.get("requirements") if isinstance(st.get("requirements"), dict) else {}
                ver_its = {
                    _safe_int_opt(r.get("verified_iteration"))
                    for r in reqs_d.values()
                    if isinstance(r, dict) and str(r.get("status") or "").upper() == "VERIFIED" and r.get("verified_iteration") is not None
                }
                ver_its.discard(None)
                la_obj = st.get("last_audit") if isinstance(st.get("last_audit"), dict) else None
                la_it_val = _safe_int_opt(la_obj.get("iteration")) if la_obj else None
                if la_it_val is not None and (cur_it is None or la_it_val == cur_it):
                    ver_iid = _ensure_iteration(conn, proj_id, la_it_val, quality="declared", tracker=tracker)
                    if ver_iid:
                        conn.execute(
                            "UPDATE iterations SET outcome = 'verified' WHERE iteration_id = ? AND COALESCE(outcome, '') != 'verified'",
                            (ver_iid,),
                        )
                elif str(st.get("status") or "").lower() == "done" and cur_it is not None and cur_it in ver_its and cur_iter_id:
                    conn.execute(
                        "UPDATE iterations SET outcome = 'verified' WHERE iteration_id = ? AND COALESCE(outcome, '') != 'verified'",
                        (cur_iter_id,),
                    )
                state_meta[proj_id] = {
                    "cur_it": cur_it,
                    "status": st.get("status"),
                    "last_audit": la_obj,
                    "last_run": st.get("last_run") if isinstance(st.get("last_run"), dict) else None,
                    "verified_iters": ver_its,
                }

            pe_list = st.get("phase_events")
            if isinstance(pe_list, list):
                for pidx, pe in enumerate(pe_list):
                    if not isinstance(pe, dict) or not pe.get("phase"):
                        continue
                    pe_it = _safe_int_opt(pe.get("iteration"))
                    pe_iid = _ensure_iteration(conn, proj_id, pe_it, quality="measured", tracker=tracker) if pe_it is not None else cur_iter_id
                    ev_id = f"pe:{proj_id}:{pe_it if pe_it is not None else 0}:{pe['phase']}:{pidx}"
                    st_iso = _to_iso_utc(pe.get("started_utc"))
                    en_iso = _to_iso_utc(pe.get("ended_utc"))
                    dur = _safe_float_opt(pe.get("duration_s"))
                    if dur is None:
                        dur = _duration_seconds(st_iso, en_iso)
                    if tracker is not None:
                        tracker.snapshot(conn, "phase_events", ev_id)
                    conn.execute(
                        """
                        INSERT INTO phase_events (event_id, iteration_id, phase, started_utc, ended_utc, duration_s, quality)
                        VALUES (?, ?, ?, ?, ?, ?, 'measured')
                        ON CONFLICT(event_id) DO UPDATE SET
                            started_utc = COALESCE(excluded.started_utc, phase_events.started_utc),
                            ended_utc = COALESCE(excluded.ended_utc, phase_events.ended_utc),
                            duration_s = COALESCE(excluded.duration_s, phase_events.duration_s)
                        """,
                        (ev_id, pe_iid, str(pe["phase"]), st_iso, en_iso, dur),
                    )

            intv_list = st.get("interventions")
            if isinstance(intv_list, list):
                for iidx, iv in enumerate(intv_list):
                    if not isinstance(iv, dict):
                        continue
                    iv_it = _safe_int_opt(iv.get("iteration"))
                    iv_iid = _ensure_iteration(conn, proj_id, iv_it, quality="reported", tracker=tracker) if iv_it is not None else cur_iter_id
                    iv_ts = _to_iso_utc(iv.get("timestamp_utc") or iv.get("utc")) or mtime_iso
                    iv_id = f"intv:{proj_id}:{iv_ts}:{iidx}"
                    if tracker is not None:
                        tracker.snapshot(conn, "interventions", iv_id)
                    conn.execute(
                        """
                        INSERT INTO interventions (intervention_id, project_id, iteration_id, kind, actor, reason, timestamp_utc, quality)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'reported')
                        ON CONFLICT(intervention_id) DO UPDATE SET
                            kind = excluded.kind,
                            actor = excluded.actor,
                            reason = excluded.reason
                        """,
                        (
                            iv_id,
                            proj_id,
                            iv_iid,
                            str(iv.get("kind") or "manual"),
                            str(iv.get("actor") or "user"),
                            redact_text(str(iv.get("reason") or ""))[:300],
                            iv_ts,
                        ),
                    )

        _upsert_cursor(conn, meta, "project_state", meta["file_size"], project_hash_val=proj_id)


def _upsert_test_run_parts(conn, test_run_id, parts, valid_quality):
    """Replace per-assembly/per-summary-line rows for a test_run."""
    conn.execute("DELETE FROM test_run_parts WHERE test_run_id = ?", (test_run_id,))
    for idx, p in enumerate(parts or []):
        part_id = f"{test_run_id}:part:{idx}"
        q = valid_quality if p.get("valid") else "unavailable"
        conn.execute(
            """
            INSERT INTO test_run_parts (
                part_id, test_run_id, part_index, assembly,
                passed, failed, errors, skipped, total, duration_s, quality
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                part_id,
                test_run_id,
                idx,
                str(p.get("assembly") or f"part-{idx + 1}")[:200],
                p.get("passed"),
                p.get("failed"),
                p.get("errors"),
                p.get("skipped"),
                p.get("total"),
                p.get("duration_s"),
                q,
            ),
        )


def _parse_test_log_counts(text):
    """Deterministic per-summary-line parser for dotnet/pytest/unittest logs.

    Each summary line is parsed as one consistent unit:
    - Never mixes fields across different lines.
    - Verifies passed + failed + errors + skipped == total per line when total is given;
      inconsistent lines are marked valid=False (quality='unavailable') and excluded from totals.
    - Run totals are the SUM of valid parts.
    """
    lines = (text or "").splitlines()
    parts = []
    failing_tests = []
    seen_f = set()
    pending_unittest = None

    for line in lines:
        s = line.strip()
        if not s:
            continue

        # 1. dotnet per-assembly summary line
        m_dotnet = re.search(
            r"(?:Passed|Failed)!\s*-\s*Failed:\s*(\d+),\s*Passed:\s*(\d+)(?:,\s*Skipped:\s*(\d+))?(?:,\s*Total:\s*(\d+))?",
            s,
            re.I,
        )
        if m_dotnet:
            f_cnt = int(m_dotnet.group(1))
            p_cnt = int(m_dotnet.group(2))
            sk_cnt = int(m_dotnet.group(3)) if m_dotnet.group(3) is not None else 0
            tot_cnt = int(m_dotnet.group(4)) if m_dotnet.group(4) is not None else (p_cnt + f_cnt + sk_cnt)
            is_valid = (p_cnt + f_cnt + sk_cnt) == tot_cnt

            rest = s[m_dotnet.end():].strip()
            dur_s = None
            m_dn_dur = re.search(r"Duration:\s*([\d.]+)\s*(ms|s)\b", rest, re.I)
            if m_dn_dur:
                val = float(m_dn_dur.group(1))
                dur_s = (val / 1000.0) if m_dn_dur.group(2).lower() == "ms" else val
                rest = (rest[:m_dn_dur.start()] + rest[m_dn_dur.end():]).strip()

            asm = ""
            m_asm = re.search(r"-\s*(.+)$", rest)
            if m_asm:
                asm = m_asm.group(1).strip()
            elif m_dotnet.start() > 0:
                prefix = s[:m_dotnet.start()].strip().rstrip(":-").strip()
                if prefix:
                    asm = prefix
            if not asm:
                asm = f"dotnet-{len(parts) + 1}"

            parts.append({
                "assembly": asm,
                "passed": p_cnt,
                "failed": f_cnt,
                "errors": 0,
                "skipped": sk_cnt,
                "total": tot_cnt,
                "duration_s": dur_s,
                "valid": is_valid,
                "quality": "reported" if is_valid else "unavailable",
            })
            pending_unittest = None
            continue

        # 2. unittest "Ran N tests in Xs" followed by OK / FAILED (...)
        m_ran = re.match(r"^Ran\s+(\d+)\s+tests?\s+in\s+([\d.]+)s", s)
        if m_ran:
            pending_unittest = {"ran": int(m_ran.group(1)), "duration_s": float(m_ran.group(2))}
            continue

        if pending_unittest is not None:
            m_ut_res = re.match(r"^(OK|FAILED)(?:\s*\(([^)]*)\))?$", s)
            if m_ut_res:
                inner = m_ut_res.group(2) or ""
                m_f = re.search(r"\bfailures?=(\d+)", inner, re.I)
                m_e = re.search(r"\berrors?=(\d+)", inner, re.I)
                m_sk = re.search(r"\bskipped=(\d+)", inner, re.I)
                f_cnt = int(m_f.group(1)) if m_f else 0
                e_cnt = int(m_e.group(1)) if m_e else 0
                sk_cnt = int(m_sk.group(1)) if m_sk else 0
                ran = pending_unittest["ran"]
                p_cnt = ran - f_cnt - e_cnt - sk_cnt
                is_valid = p_cnt >= 0
                parts.append({
                    "assembly": "unittest" if not any(pt["assembly"] == "unittest" for pt in parts) else f"unittest-{len(parts) + 1}",
                    "passed": p_cnt if is_valid else None,
                    "failed": f_cnt,
                    "errors": e_cnt,
                    "skipped": sk_cnt,
                    "total": ran,
                    "duration_s": pending_unittest["duration_s"],
                    "valid": is_valid,
                    "quality": "reported" if is_valid else "unavailable",
                })
                pending_unittest = None
                continue

        # 3. pytest single-line summary (must have at least one count token like "12 passed")
        m_py_any = re.search(r"\b\d+\s+(?:passed|failed|errors?|skipped)\b", s, re.I)
        if m_py_any and not s.startswith("FAILED "):
            m_p = re.search(r"\b(\d+)\s+passed\b", s, re.I)
            m_f = re.search(r"\b(\d+)\s+failed\b", s, re.I)
            m_e = re.search(r"\b(\d+)\s+errors?\b", s, re.I)
            m_sk = re.search(r"\b(\d+)\s+skipped\b", s, re.I)
            p_cnt = int(m_p.group(1)) if m_p else 0
            f_cnt = int(m_f.group(1)) if m_f else 0
            e_cnt = int(m_e.group(1)) if m_e else 0
            sk_cnt = int(m_sk.group(1)) if m_sk else 0
            tot_cnt = p_cnt + f_cnt + e_cnt + sk_cnt
            m_py_dur = re.search(r"\bin\s+([\d.]+)s\b", s)
            dur_s = float(m_py_dur.group(1)) if m_py_dur else None
            parts.append({
                "assembly": "pytest" if not any(pt["assembly"] == "pytest" for pt in parts) else f"pytest-{len(parts) + 1}",
                "passed": p_cnt,
                "failed": f_cnt,
                "errors": e_cnt,
                "skipped": sk_cnt,
                "total": tot_cnt,
                "duration_s": dur_s,
                "valid": True,
                "quality": "reported",
            })

        if re.match(r"^(FAIL|ERROR):\s+\S+", s) or s.startswith("FAILED "):
            tname = s[:160]
            if tname not in seen_f:
                seen_f.add(tname)
                failing_tests.append(tname)

    valid_parts = [p for p in parts if p["valid"]]
    has_invalid = any(not p["valid"] for p in parts)
    durs = [p["duration_s"] for p in (valid_parts or parts) if p["duration_s"] is not None]
    duration_s = sum(durs) if durs else None

    if not valid_parts:
        return {
            "has_counts": False,
            "passed": None,
            "failed": None,
            "errors": None,
            "skipped": None,
            "total": None,
            "duration_s": duration_s,
            "failing_tests": failing_tests,
            "parts": parts,
            "has_invalid_parts": has_invalid,
        }

    return {
        "has_counts": True,
        "passed": sum(p["passed"] for p in valid_parts),
        "failed": sum(p["failed"] for p in valid_parts),
        "errors": sum(p["errors"] for p in valid_parts),
        "skipped": sum(p["skipped"] for p in valid_parts),
        "total": sum(p["total"] for p in valid_parts),
        "duration_s": duration_s,
        "failing_tests": failing_tests,
        "parts": parts,
        "has_invalid_parts": has_invalid,
    }


def _classify_test_failure(test_name, log_text, prior_failures):
    low_all = (test_name + "\n" + (log_text or "")).lower()
    if any(k in low_all for k in ("timed out", "timeoutexpired", "permissionerror", "connectionrefused", "disk full")):
        return "environmental"
    if test_name in prior_failures:
        return "pre-existing"
    return "new"


def _ingest_project_evidence_and_markdown(conn, proj_path, proj_id, stats, tracker=None):
    """Ingest audit-pack evidence folders (measured) and TRACKER/AUDIT-LOG Markdown (imported best-effort)."""
    ev_meta_map = {}
    audit_verdicts = []
    if not proj_path or not proj_id or not os.path.isdir(proj_path):
        return ev_meta_map, audit_verdicts

    prior_failing_names = set()
    for ev_root in (
        os.path.join(proj_path, ".agent-runs", "antigravity-dev", "evidence"),
        os.path.join(proj_path, ".agent-runs", "evidence"),
    ):
        if not os.path.isdir(ev_root):
            continue
        try:
            subdirs = sorted(os.listdir(ev_root), key=lambda x: (0, int(x)) if x.isdigit() else (1, x))
        except OSError:
            continue
        for sub in subdirs:
            sub_dir = os.path.join(ev_root, sub)
            if not os.path.isdir(sub_dir):
                continue
            it_num = int(sub) if sub.isdigit() else None
            with conn:
                iter_id = _ensure_iteration(conn, proj_id, it_num, quality="measured", tracker=tracker) if it_num is not None else None
                diff_stat_path = os.path.join(sub_dir, "diff-stat.txt")
                diff_stat_txt = None
                if os.path.isfile(diff_stat_path):
                    try:
                        with open(diff_stat_path, "r", encoding="utf-8", errors="replace") as fh:
                            diff_stat_txt = fh.read()
                    except OSError:
                        pass
                git_log_path = os.path.join(sub_dir, "git-log.txt")
                commits = []
                if os.path.isfile(git_log_path):
                    try:
                        with open(git_log_path, "r", encoding="utf-8", errors="replace") as fh:
                            commits = [l.strip() for l in fh if l.strip()]
                    except OSError:
                        pass
                ev_meta_map[(proj_id, it_num)] = {"diff_stat": diff_stat_txt, "commits": commits}

                # Ingest test.log if present
                tlog_path = os.path.join(sub_dir, "test.log")
                if os.path.isfile(tlog_path):
                    stats["files_scanned"] += 1
                    try:
                        tlog_mtime = _to_iso_utc(os.stat(tlog_path).st_mtime)
                        with open(tlog_path, "r", encoding="utf-8", errors="replace") as fh:
                            tlog_txt = fh.read()
                        parsed = _parse_test_log_counts(tlog_txt)
                        if parsed["has_counts"]:
                            exit_code = 1 if (parsed["failed"] > 0 or parsed["errors"] > 0) else 0
                            tr_quality = "measured"
                        else:
                            exit_code = 1 if parsed["failing_tests"] else None
                            tr_quality = "unavailable"
                        tr_id = f"ev_test:{proj_id}:{sub}"
                        if tracker is not None:
                            tracker.snapshot(conn, "test_runs", tr_id)
                        conn.execute(
                            """
                            INSERT INTO test_runs (
                                test_run_id, iteration_id, project_id, command, execution_kind,
                                passed, failed, errors, skipped, duration_s, exit_code,
                                role, recorded_utc, quality
                            ) VALUES (?, ?, ?, 'audit-pack test.log', 'deterministic_exec', ?, ?, ?, ?, ?, ?, 'supervisor_intermediate', ?, ?)
                            ON CONFLICT(test_run_id) DO UPDATE SET
                                passed = excluded.passed,
                                failed = excluded.failed,
                                errors = excluded.errors,
                                skipped = excluded.skipped,
                                duration_s = COALESCE(excluded.duration_s, test_runs.duration_s),
                                exit_code = excluded.exit_code,
                                recorded_utc = COALESCE(excluded.recorded_utc, test_runs.recorded_utc),
                                quality = excluded.quality
                            """,
                            (
                                tr_id, iter_id, proj_id,
                                parsed["passed"], parsed["failed"], parsed["errors"], parsed["skipped"],
                                parsed["duration_s"], exit_code, tlog_mtime, tr_quality,
                            ),
                        )
                        _upsert_test_run_parts(conn, tr_id, parsed.get("parts") or [], "measured")
                        for fidx, fname in enumerate(parsed["failing_tests"]):
                            f_cls = _classify_test_failure(fname, tlog_txt, prior_failing_names)
                            fail_id = f"{tr_id}:f:{fidx}"
                            if tracker is not None:
                                tracker.snapshot(conn, "test_failures", fail_id)
                            conn.execute(
                                """
                                INSERT INTO test_failures (failure_id, test_run_id, test_name, classification, summary, quality)
                                VALUES (?, ?, ?, ?, ?, 'measured')
                                ON CONFLICT(failure_id) DO UPDATE SET
                                    classification = excluded.classification,
                                    summary = excluded.summary
                                """,
                                (fail_id, tr_id, redact_text(fname)[:180], f_cls, redact_text(fname)[:240]),
                            )
                        prior_failing_names.update(parsed["failing_tests"])
                    except OSError:
                        pass

                # Ingest structured findings from secret-scan.json, protected-files.json, guard-result.json
                sec_p = os.path.join(sub_dir, "secret-scan.json")
                if os.path.isfile(sec_p):
                    try:
                        with open(sec_p, "r", encoding="utf-8", errors="replace") as fh:
                            sec_items = json.load(fh)
                        if isinstance(sec_items, list):
                            for sidx, item in enumerate(sec_items):
                                if not isinstance(item, dict):
                                    continue
                                fid = f"ev_secret:{proj_id}:{sub}:{sidx}"
                                if tracker is not None:
                                    tracker.snapshot(conn, "findings", fid)
                                conn.execute(
                                    """
                                    INSERT INTO findings (
                                        finding_id, iteration_id, project_id, severity, category, origin,
                                        status, file_ref, finding_code, summary, quality
                                    ) VALUES (?, ?, ?, 'high', 'security', 'audit-pack', 'open', ?, 'SECRET_OR_PII_FOUND', ?, 'measured')
                                    ON CONFLICT(finding_id) DO UPDATE SET
                                        summary = excluded.summary
                                    """,
                                    (
                                        fid, iter_id, proj_id,
                                        redact_text(str(item.get("file") or ""))[:180],
                                        redact_text(str(item.get("kind") or "SECRET_OR_PII_FOUND"))[:240],
                                    ),
                                )
                    except (OSError, ValueError):
                        pass

                prot_p = os.path.join(sub_dir, "protected-files.json")
                if os.path.isfile(prot_p):
                    try:
                        with open(prot_p, "r", encoding="utf-8", errors="replace") as fh:
                            prot_obj = json.load(fh)
                        if isinstance(prot_obj, dict):
                            for pfile, pinfo in prot_obj.items():
                                if isinstance(pinfo, dict) and pinfo.get("changed"):
                                    fid = f"ev_prot:{proj_id}:{sub}:{sha256_hex(pfile, 8)}"
                                    if tracker is not None:
                                        tracker.snapshot(conn, "findings", fid)
                                    conn.execute(
                                        """
                                        INSERT INTO findings (
                                            finding_id, iteration_id, project_id, severity, category, origin,
                                            status, file_ref, finding_code, summary, quality
                                        ) VALUES (?, ?, ?, 'high', 'security', 'audit-pack', 'open', ?, 'PROTECTED_FILE_CHANGED', ?, 'measured')
                                        ON CONFLICT(finding_id) DO NOTHING
                                        """,
                                        (fid, iter_id, proj_id, redact_text(pfile)[:180], f"Protected file modified: {redact_text(pfile)}"),
                                    )
                    except (OSError, ValueError):
                        pass

                grd_p = os.path.join(sub_dir, "guard-result.json")
                if os.path.isfile(grd_p):
                    try:
                        with open(grd_p, "r", encoding="utf-8", errors="replace") as fh:
                            grd_obj = json.load(fh)
                        if isinstance(grd_obj, dict) and grd_obj.get("disagreement"):
                            fid = f"ev_guard:{proj_id}:{sub}"
                            if tracker is not None:
                                tracker.snapshot(conn, "findings", fid)
                            conn.execute(
                                """
                                INSERT INTO findings (
                                    finding_id, iteration_id, project_id, severity, category, origin,
                                    status, finding_code, summary, quality
                                ) VALUES (?, ?, ?, 'medium', 'reliability', 'audit-pack', 'open', 'GUARD_WRAPPER_DISAGREEMENT', ?, 'measured')
                                ON CONFLICT(finding_id) DO UPDATE SET summary = excluded.summary
                                """,
                                (fid, iter_id, proj_id, redact_text("; ".join(grd_obj.get("disagreement_reasons") or ["disagreement"]))[:240]),
                            )
                    except (OSError, ValueError):
                        pass

    # Best-effort import from TRACKER.md and AUDIT-LOG.md / audit-log.md (quality='imported')
    md_candidates = (
        ("tracker", os.path.join(proj_path, ".agent-runs", "antigravity-dev", "TRACKER.md")),
        ("tracker", os.path.join(proj_path, ".agent-runs", "TRACKER.md")),
        ("audit_log", os.path.join(proj_path, ".agent-runs", "antigravity-dev", "AUDIT-LOG.md")),
        ("audit_log", os.path.join(proj_path, ".agent-runs", "audit-log.md")),
    )
    for kind, md_path in md_candidates:
        if not os.path.isfile(md_path):
            continue
        meta = _file_meta(md_path)
        cur = _get_cursor(conn, meta["path_hash"])
        unchanged = (
            cur is not None
            and cur["file_size"] == meta["file_size"]
            and cur["mtime_ns"] == meta["mtime_ns"]
            and cur["head_sha256"] == meta["head_sha256"]
        )
        try:
            with open(md_path, "r", encoding="utf-8", errors="replace") as fh:
                md_text = fh.read(500_000)
        except OSError:
            continue

        if kind == "audit_log":
            # Parse audit verdict records strictly: verified ONLY if 'VERIFIED by Claude' appears verbatim
            for line in md_text.splitlines():
                s = line.strip()
                if not s:
                    continue
                m_ts = re.search(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)", s)
                ts_iso = _to_iso_utc(m_ts.group(1)) if m_ts else None
                m_it = re.search(r"iteration\s+(\d+)", s, re.I)
                it_n = int(m_it.group(1)) if m_it else None
                is_verified_claude = ("VERIFIED by Claude" in s) and ("NOT VERIFIED" not in s)
                is_not_verified = "NOT VERIFIED" in s
                if is_verified_claude or is_not_verified or "VERIFIED" in s:
                    audit_verdicts.append({
                        "project_id": proj_id,
                        "iteration": it_n,
                        "timestamp_utc": ts_iso,
                        "verified_by_claude": is_verified_claude,
                        "outcome": "verified" if is_verified_claude else ("not_verified" if is_not_verified else "unverified_import"),
                        "quality": "imported",
                    })
            if not unchanged:
                stats["files_scanned"] += 1
                with conn:
                    _upsert_cursor(conn, meta, "audit_log_md", meta["file_size"], project_hash_val=proj_id)
            else:
                stats["files_skipped_unchanged"] += 1
            continue

        if unchanged:
            stats["files_skipped_unchanged"] += 1
            continue
        stats["files_scanned"] += 1

        # Parse TRACKER.md findings & requirements tables as quality='imported'
        section = ""
        with conn:
            for line in md_text.splitlines():
                s = line.strip()
                if s.startswith("## "):
                    section = s[3:].strip().lower()
                    continue
                if not s.startswith("|") or s.startswith("| ---"):
                    continue
                cols = [c.strip() for c in s.strip("|").split("|")]
                if not cols or cols[0].lower() in ("id", "iteration"):
                    continue
                if section == "findings" and len(cols) >= 5:
                    fid_raw, req_raw, st_raw, reop_raw, txt_raw = cols[:5]
                    db_fid = f"imp_find:{proj_id}:{fid_raw}"
                    reop_n = int(reop_raw) if reop_raw.isdigit() else 0
                    if tracker is not None:
                        tracker.snapshot(conn, "findings", db_fid)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO findings (
                            finding_id, project_id, severity, category, origin, status,
                            finding_code, summary, reopen_count, quality
                        ) VALUES (?, ?, 'medium', 'imported', 'TRACKER.md', ?, ?, ?, ?, 'imported')
                        """,
                        (db_fid, proj_id, st_raw.lower() or "open", fid_raw, redact_text(txt_raw)[:240], reop_n),
                    )
                elif section in ("", "requirements") and len(cols) >= 3 and re.match(r"^R\d+", cols[0]):
                    rid, rtxt, rst = cols[:3]
                    tid = f"{proj_id}:imp:{rid}"
                    # Never infer verified unless record literally says 'VERIFIED by Claude'
                    is_vc = "VERIFIED by Claude" in s
                    eff_st = "VERIFIED" if is_vc else ("UNVERIFIED_IMPORT" if "VERIFIED" in rst.upper() else rst)
                    if tracker is not None:
                        tracker.snapshot(conn, "tasks", tid)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO tasks (task_id, project_id, external_ref, title, status, quality)
                        VALUES (?, ?, ?, ?, ?, 'imported')
                        """,
                        (tid, proj_id, rid, redact_text(rtxt)[:240], eff_st),
                    )
            _upsert_cursor(conn, meta, "tracker_md", meta["file_size"], project_hash_val=proj_id)

    # Developer iteration reports (iterationN-report.md) -> test_runs with role='developer_reported'
    rep_patterns = (
        os.path.join(proj_path, ".agent-runs", "antigravity-dev", "iteration*-report.md"),
        os.path.join(proj_path, ".agent-runs", "iteration*-report.md"),
    )
    seen_rep_files = set()
    for pat in rep_patterns:
        for rpath in sorted(glob.glob(pat)):
            rk = path_key(rpath)
            if rk in seen_rep_files:
                continue
            seen_rep_files.add(rk)
            meta = _file_meta(rpath)
            cur = _get_cursor(conn, meta["path_hash"])
            if (
                cur is not None
                and cur["file_size"] == meta["file_size"]
                and cur["mtime_ns"] == meta["mtime_ns"]
                and cur["head_sha256"] == meta["head_sha256"]
            ):
                stats["files_skipped_unchanged"] += 1
                continue
            stats["files_scanned"] += 1
            try:
                with open(rpath, "r", encoding="utf-8", errors="replace") as fh:
                    rep_txt = fh.read(500_000)
            except OSError:
                continue
            m_it_num = re.search(r"iteration(\d+)-report\.md$", os.path.basename(rpath), re.I)
            rep_it = int(m_it_num.group(1)) if m_it_num else 0
            parsed_rep = _parse_test_log_counts(rep_txt)
            rep_mtime = _to_iso_utc(meta["mtime_ns"] / 1_000_000_000.0)
            with conn:
                if parsed_rep.get("has_counts"):
                    rep_iid = _ensure_iteration(conn, proj_id, rep_it, quality="reported", tracker=tracker) if rep_it else None
                    tr_id = f"dev_report:{proj_id}:{rep_it}"
                    ec = 1 if (parsed_rep["failed"] > 0 or parsed_rep["errors"] > 0) else 0
                    if tracker is not None:
                        tracker.snapshot(conn, "test_runs", tr_id)
                    conn.execute(
                        """
                        INSERT INTO test_runs (
                            test_run_id, iteration_id, project_id, command, execution_kind,
                            passed, failed, errors, skipped, duration_s, exit_code,
                            role, recorded_utc, quality
                        ) VALUES (?, ?, ?, ?, 'deterministic_exec', ?, ?, ?, ?, ?, ?, 'developer_reported', ?, 'reported')
                        ON CONFLICT(test_run_id) DO UPDATE SET
                            iteration_id = excluded.iteration_id,
                            command = excluded.command,
                            passed = excluded.passed,
                            failed = excluded.failed,
                            errors = excluded.errors,
                            skipped = excluded.skipped,
                            duration_s = COALESCE(excluded.duration_s, test_runs.duration_s),
                            exit_code = excluded.exit_code,
                            role = 'developer_reported',
                            recorded_utc = COALESCE(excluded.recorded_utc, test_runs.recorded_utc),
                            quality = 'reported'
                        """,
                        (
                            tr_id,
                            rep_iid,
                            proj_id,
                            f"dev-report iteration {rep_it}",
                            parsed_rep["passed"],
                            parsed_rep["failed"],
                            parsed_rep["errors"],
                            parsed_rep["skipped"],
                            parsed_rep["duration_s"],
                            ec,
                            rep_mtime,
                        ),
                    )
                    _upsert_test_run_parts(conn, tr_id, parsed_rep.get("parts") or [], "reported")
                _upsert_cursor(conn, meta, "dev_report_md", meta["file_size"], project_hash_val=proj_id)

    return ev_meta_map, audit_verdicts


def _ingest_incidents(conn, data_dir, stats, tracker=None):
    if not data_dir:
        return
    inc_dir = os.path.join(data_dir, "incidents")
    if not os.path.isdir(inc_dir):
        return
    for ipath in sorted(glob.glob(os.path.join(inc_dir, "*.json"))):
        meta = _file_meta(ipath)
        cur = _get_cursor(conn, meta["path_hash"])
        if (
            cur is not None
            and cur["file_size"] == meta["file_size"]
            and cur["mtime_ns"] == meta["mtime_ns"]
            and cur["head_sha256"] == meta["head_sha256"]
        ):
            stats["files_skipped_unchanged"] += 1
            continue
        stats["files_scanned"] += 1
        try:
            with open(ipath, "r", encoding="utf-8", errors="replace") as fh:
                inc = json.load(fh)
        except Exception:
            continue
        if not isinstance(inc, dict):
            continue
        proj_path = inc.get("project") if isinstance(inc.get("project"), str) else None
        with conn:
            proj_id = _ensure_project(conn, proj_path, quality="reported", tracker=tracker) if proj_path else None
            iv_id = f"inc:{meta['path_hash'][:16]}"
            ts = _to_iso_utc(inc.get("utc") or inc.get("created_utc")) or _to_iso_utc(meta["mtime_ns"] / 1_000_000_000.0)
            if tracker is not None:
                tracker.snapshot(conn, "interventions", iv_id)
            conn.execute(
                """
                INSERT INTO interventions (intervention_id, project_id, kind, actor, reason, timestamp_utc, quality)
                VALUES (?, ?, ?, 'system', ?, ?, 'reported')
                ON CONFLICT(intervention_id) DO UPDATE SET
                    kind = excluded.kind,
                    reason = excluded.reason
                """,
                (
                    iv_id,
                    proj_id,
                    str(inc.get("kind") or inc.get("type") or "incident"),
                    redact_text(str(inc.get("summary") or inc.get("reason") or inc.get("kind") or ""))[:240],
                    ts,
                ),
            )
            _upsert_cursor(conn, meta, "incident", meta["file_size"], project_hash_val=proj_id)


def _reconcile_test_run_roles(conn, state_meta, audit_verdicts):
    """Bind final_verified role strictly to supervisor test runs linked to the final verify/outcome record."""
    ver_by_proj = {}
    for av in audit_verdicts or ():
        if av.get("verified_by_claude") and av.get("outcome") == "verified" and av.get("project_id"):
            ver_by_proj.setdefault(av["project_id"], []).append(av)

    proj_ids = {
        r["project_id"]
        for r in conn.execute("SELECT DISTINCT project_id FROM test_runs WHERE project_id IS NOT NULL").fetchall()
    }
    with conn:
        for pid in sorted(proj_ids):
            sm = (state_meta or {}).get(pid)
            final_it = None
            ver_ref = None
            if sm is not None:
                cur_it = sm.get("cur_it")
                la = sm.get("last_audit") or {}
                la_it = _safe_int_opt(la.get("iteration"))
                ver_its = sm.get("verified_iters") or set()
                if la_it is not None and (cur_it is None or la_it == cur_it):
                    final_it = la_it
                    ver_ref = f"last_audit:it{la_it}"
                elif str(sm.get("status") or "").lower() == "done" and cur_it is not None and cur_it in ver_its:
                    final_it = cur_it
                    ver_ref = f"verify:it{cur_it}"
                elif ver_by_proj.get(pid):
                    best = max(ver_by_proj[pid], key=lambda x: (x.get("iteration") or 0, x.get("timestamp_utc") or ""))
                    if best.get("iteration") is not None:
                        final_it = int(best["iteration"])
                        ver_ref = f"audit_log:it{final_it}"
            else:
                # state.json was skipped unchanged on re-ingest: recover final verified iteration from persisted DB state
                ver_it_row = conn.execute(
                    "SELECT iter_num FROM iterations WHERE project_id = ? AND outcome = 'verified' ORDER BY iter_num DESC LIMIT 1",
                    (pid,),
                ).fetchone()
                if ver_it_row is not None:
                    final_it = int(ver_it_row["iter_num"])
                    ver_ref = f"verified:it{final_it}"
                elif ver_by_proj.get(pid):
                    best = max(ver_by_proj[pid], key=lambda x: (x.get("iteration") or 0, x.get("timestamp_utc") or ""))
                    if best.get("iteration") is not None:
                        final_it = int(best["iteration"])
                        ver_ref = f"audit_log:it{final_it}"

            if final_it is None:
                # No final verify/outcome linkage: never promote supervisor runs
                conn.execute(
                    "UPDATE test_runs SET role = 'supervisor_intermediate', verified_ref = NULL "
                    "WHERE project_id = ? AND role != 'developer_reported' AND (role != 'supervisor_intermediate' OR verified_ref IS NOT NULL)",
                    (pid,),
                )
                continue

            ev_final_id = f"ev_test:{pid}:{final_it}"
            ev_row = conn.execute(
                "SELECT test_run_id FROM test_runs WHERE test_run_id = ? AND role != 'developer_reported'",
                (ev_final_id,),
            ).fetchone()
            if ev_row is not None:
                conn.execute(
                    "UPDATE test_runs SET role = 'supervisor_intermediate', verified_ref = NULL "
                    "WHERE project_id = ? AND role != 'developer_reported' AND test_run_id != ? "
                    "AND (role != 'supervisor_intermediate' OR verified_ref IS NOT NULL)",
                    (pid, ev_final_id),
                )
                conn.execute(
                    "UPDATE test_runs SET role = 'final_verified', verified_ref = COALESCE(verified_ref, ?) "
                    "WHERE test_run_id = ? AND (role != 'final_verified' OR verified_ref IS NULL)",
                    (ver_ref, ev_final_id),
                )
            else:
                # Keep state_test:<pid>:<final_it> if _infer_last_test_context bound it by timestamp; demote earlier iterations
                conn.execute(
                    "UPDATE test_runs SET role = 'supervisor_intermediate', verified_ref = NULL "
                    "WHERE project_id = ? AND role != 'developer_reported' AND test_run_id != ? "
                    "AND (role != 'supervisor_intermediate' OR verified_ref IS NOT NULL)",
                    (pid, f"state_test:{pid}:{final_it}"),
                )


def _reconcile_activities(conn, reg_projects, ev_meta_map, audit_verdicts, stats, tracker=None):
    """Populate and enrich activities for all real dispatches with classification, supervision cost, tests, and outcomes."""
    reg_paths = [item["path"] for item in reg_projects if item.get("path")]
    proj_path_by_id = {project_hash(item["path"]): item["path"] for item in reg_projects if item.get("path")}
    verdicts_by_proj = {}
    for av in audit_verdicts:
        verdicts_by_proj.setdefault(av["project_id"], []).append(av)
    for pid in verdicts_by_proj:
        verdicts_by_proj[pid].sort(key=lambda x: (x.get("timestamp_utc") or "", x.get("iteration") or 0))

    sess_ver_rows = conn.execute(
        "SELECT project_id, plugin_version FROM sessions WHERE plugin_version IS NOT NULL ORDER BY started_utc DESC"
    ).fetchall()
    proj_plugin_ver = {}
    for r in sess_ver_rows:
        if r["project_id"] and r["project_id"] not in proj_plugin_ver:
            proj_plugin_ver[r["project_id"]] = r["plugin_version"]

    dispatches = conn.execute(
        """
        SELECT d.*, u.computed_total_tokens AS agy_comp_tok
        FROM dispatches d
        LEFT JOIN agy_usage u ON u.dispatch_id = d.dispatch_id
        WHERE COALESCE(d.dispatch_kind, 'dispatch') = 'dispatch'
        ORDER BY COALESCE(d.project_id, ''), COALESCE(d.guard_started_utc, d.wrapper_started_utc, ''), d.dispatch_id
        """
    ).fetchall()

    # Group dispatches by project to find next dispatch timestamps and previous commit head
    by_proj = {}
    for d in dispatches:
        by_proj.setdefault(d["project_id"], []).append(d)

    # Preload canonical max(0, before - after) attributable quota deltas per dispatch_id
    q_snaps = conn.execute(
        """
        SELECT snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining,
               attributable_dispatch_id, attribution_status, snapshot_role, pair_key, iteration_num, quality
        FROM quota_snapshots
        ORDER BY pool, captured_utc ASC, rowid ASC
        """
    ).fetchall()
    quota_attr_map = {}
    by_pool = {}
    for qs in q_snaps:
        by_pool.setdefault(qs["pool"], []).append(qs)
    for _pool, snaps in by_pool.items():
        # 1. Explicit before/after dispatch pairs keyed by pair_key
        pairs = {}
        for qs in snaps:
            pk = qs["pair_key"]
            sr = qs["snapshot_role"] or "standalone"
            if pk and sr in ("before", "after"):
                pairs.setdefault(pk, {})[sr] = qs
        for pk, pair in pairs.items():
            b_s = pair.get("before")
            a_s = pair.get("after")
            if b_s is None or a_s is None:
                continue
            target_did = a_s["attributable_dispatch_id"] or b_s["attributable_dispatch_id"]
            if not target_did and ":" in pk:
                proj_part, _, it_part = pk.partition(":it:")
                it_n = _safe_int_opt(it_part)
                if proj_part and it_n is not None:
                    cands = [
                        d for d in by_proj.get(proj_part, ())
                        if d["iteration_id"] and conn.execute(
                            "SELECT 1 FROM iterations WHERE iteration_id = ? AND iter_num = ?",
                            (d["iteration_id"], it_n),
                        ).fetchone() is not None
                    ]
                    if len(cands) == 1:
                        target_did = cands[0]["dispatch_id"]
            if not target_did:
                continue
            wd = (
                round(max(0.0, float(b_s["weekly_remaining"]) - float(a_s["weekly_remaining"])), 6)
                if (b_s["weekly_remaining"] is not None and a_s["weekly_remaining"] is not None)
                else None
            )
            hd = (
                round(max(0.0, float(b_s["h5_remaining"]) - float(a_s["h5_remaining"])), 6)
                if (b_s["h5_remaining"] is not None and a_s["h5_remaining"] is not None)
                else None
            )
            q_val = "measured" if (b_s["quality"] == "measured" and a_s["quality"] == "measured") else (a_s["quality"] or "reported")
            quota_attr_map[target_did] = (hd, wd, q_val)

        # 2. Legacy explicit attributable_dispatch_id snapshot links
        for i in range(1, len(snaps)):
            p_s, c_s = snaps[i - 1], snaps[i]
            if c_s["attribution_status"] != "attributable" or not c_s["attributable_dispatch_id"]:
                continue
            if c_s["attributable_dispatch_id"] in quota_attr_map:
                continue
            wd = (
                round(max(0.0, float(p_s["weekly_remaining"]) - float(c_s["weekly_remaining"])), 6)
                if (p_s["weekly_remaining"] is not None and c_s["weekly_remaining"] is not None)
                else None
            )
            hd = (
                round(max(0.0, float(p_s["h5_remaining"]) - float(c_s["h5_remaining"])), 6)
                if (p_s["h5_remaining"] is not None and c_s["h5_remaining"] is not None)
                else None
            )
            quota_attr_map[c_s["attributable_dispatch_id"]] = (hd, wd, c_s["quality"] or "reported")

    with conn:
        for pid, plist in by_proj.items():
            repo_path = proj_path_by_id.get(pid)
            p_verdicts = verdicts_by_proj.get(pid, [])
            prev_head = None

            for idx, d in enumerate(plist):
                did = d["dispatch_id"]
                run_id = d["run_id"]
                iid = d["iteration_id"]
                it_num = None
                iter_corr = 0
                if iid:
                    it_row = conn.execute("SELECT iter_num, correction_count FROM iterations WHERE iteration_id = ?", (iid,)).fetchone()
                    if it_row is not None:
                        it_num = it_row["iter_num"]
                        iter_corr = int(it_row["correction_count"] or 0)

                start_utc = d["guard_started_utc"] or d["wrapper_started_utc"]
                end_utc = d["guard_ended_utc"] or d["wrapper_ended_utc"]
                next_start = None
                if idx + 1 < len(plist):
                    next_start = plist[idx + 1]["guard_started_utc"] or plist[idx + 1]["wrapper_started_utc"]

                # Existing activity row (prefer o4_dispatch match)
                act_row = conn.execute(
                    "SELECT * FROM activities WHERE dispatch_id = ? ORDER BY CASE WHEN source_kind='o4_dispatch' THEN 0 ELSE 1 END LIMIT 1",
                    (did,),
                ).fetchone()
                act_id = act_row["activity_id"] if act_row is not None else f"dispatch:{did}"

                # Window [brief_utc, verdict_utc] for supervision token attribution
                brief_utc = act_row["brief_utc"] if (act_row and act_row["brief_utc"]) else None
                verdict_utc = act_row["verdict_utc"] if (act_row and act_row["verdict_utc"]) else None
                if iid:
                    pe_brief = conn.execute(
                        "SELECT MIN(started_utc) AS ts FROM phase_events WHERE iteration_id = ? AND phase = 'brief'",
                        (iid,),
                    ).fetchone()
                    if pe_brief and pe_brief["ts"]:
                        brief_utc = pe_brief["ts"]
                    pe_verdict = conn.execute(
                        "SELECT MAX(COALESCE(ended_utc, started_utc)) AS ts FROM phase_events WHERE iteration_id = ? AND phase IN ('verify','verdict')",
                        (iid,),
                    ).fetchone()
                    if pe_verdict and pe_verdict["ts"]:
                        verdict_utc = pe_verdict["ts"]
                if not brief_utc:
                    brief_utc = start_utc

                matched_verdict = None
                for av in p_verdicts:
                    if it_num is not None and av.get("iteration") == it_num:
                        matched_verdict = av
                        break
                    av_ts = av.get("timestamp_utc")
                    if av_ts and start_utc and av_ts >= start_utc and (not next_start or av_ts <= next_start):
                        matched_verdict = av
                        break

                if not verdict_utc:
                    if matched_verdict and matched_verdict.get("timestamp_utc"):
                        verdict_utc = matched_verdict["timestamp_utc"]
                    elif next_start:
                        verdict_utc = next_start
                    else:
                        verdict_utc = end_utc

                # Claude supervision tokens in [brief_utc, verdict_utc]
                sup_tokens = None
                sup_resps = None
                sup_cache_read = None
                sup_q = "unavailable"
                if pid and brief_utc and verdict_utc:
                    crow = conn.execute(
                        """
                        SELECT COUNT(*) AS cnt,
                               COALESCE(SUM(input_tokens + output_tokens), 0) AS tot_tok,
                               COALESCE(SUM(cache_read_tokens), 0) AS cr_tok
                        FROM claude_responses
                        WHERE project_id = ? AND timestamp_utc >= ? AND timestamp_utc <= ?
                        """,
                        (pid, brief_utc, verdict_utc),
                    ).fetchone()
                    if crow and int(crow["cnt"]) > 0:
                        sup_resps = int(crow["cnt"])
                        sup_tokens = int(crow["tot_tok"])
                        sup_cache_read = int(crow["cr_tok"])
                        sup_q = "measured"

                # Classification (git commit range or evidence diff-stat or declared paths)
                commit_head = d["commit_head"]
                valid_head = is_valid_commit_sha(commit_head) if commit_head else False
                commit_range = None
                if prev_head and commit_head and valid_head and prev_head != commit_head:
                    commit_range = f"{prev_head}..{commit_head}"
                if valid_head:
                    prev_head = commit_head
                ev_info = ev_meta_map.get((pid, it_num)) or {}
                try:
                    decl_paths = json.loads(d["declared_paths_json"] or "[]")
                    if not isinstance(decl_paths, list):
                        decl_paths = []
                except ValueError:
                    decl_paths = []

                cls = classify_task(
                    repo_path=repo_path,
                    commit_range=commit_range,
                    head_commit=commit_head,
                    evidence_diff_stat=ev_info.get("diff_stat"),
                    declared_paths=decl_paths,
                    declared_risk=d["risk_class"] or (act_row["declared_risk"] if act_row else None),
                    declared_category=act_row["declared_category"] if act_row else None,
                    selection_reason=d["selection_reason"],
                    commits=ev_info.get("commits"),
                    registered_projects=reg_paths,
                )
                skip_err = cls.get("git_skip_error")
                if skip_err:
                    err_kind, err_reason = skip_err
                    if err_kind == "unsafe_git_config" and repo_path:
                        err_path = os.path.join(repo_path, ".git", "config")
                        err_meta = {
                            "path_hash": sha256_hex(f"unsafe_git_config:{path_key(repo_path)}"),
                            "redacted_path": redact_text(norm_path(err_path)),
                            "file_name": ".git/config",
                            "mtime_ns": 0,
                        }
                        _record_ingest_error(
                            conn, err_meta, "git_config", err_kind, err_reason, stats,
                            count_as_malformed_file=False,
                        )
                    else:
                        err_meta = {
                            "path_hash": sha256_hex(f"{err_kind}:{did}"),
                            "redacted_path": redact_text(norm_path(repo_path)) if repo_path else redact_text(f"dispatch:{did}"),
                            "file_name": f"dispatch:{did}",
                            "mtime_ns": 0,
                        }
                        _record_ingest_error(
                            conn, err_meta, "git_diff", err_kind, err_reason, stats,
                            count_as_malformed_file=False,
                        )
                else:
                    _clear_ingest_error(conn, sha256_hex(f"invalid_git_range:{did}"), "invalid_git_range")
                    if repo_path:
                        _clear_ingest_error(conn, sha256_hex(f"unsafe_git_config:{path_key(repo_path)}"), "unsafe_git_config")

                # Test runs, findings, interventions (exclude developer_reported from supervisor test counts)
                tr_row = None
                if iid:
                    tr_row = conn.execute(
                        "SELECT passed, failed, errors, duration_s, quality FROM test_runs "
                        "WHERE iteration_id = ? AND COALESCE(role, 'supervisor_intermediate') != 'developer_reported' "
                        "ORDER BY CASE WHEN role='final_verified' THEN 0 WHEN quality='measured' THEN 1 ELSE 2 END, test_run_id DESC LIMIT 1",
                        (iid,),
                    ).fetchone()
                t_pass = int(tr_row["passed"]) if tr_row is not None and tr_row["passed"] is not None else None
                t_fail = (
                    (int(tr_row["failed"] or 0) + int(tr_row["errors"] or 0))
                    if tr_row is not None and (tr_row["failed"] is not None or tr_row["errors"] is not None)
                    else None
                )
                t_dur = tr_row["duration_s"] if tr_row is not None else None
                t_q = tr_row["quality"] if tr_row is not None else "unavailable"

                if iid:
                    def_cnt = int(conn.execute("SELECT COUNT(*) FROM findings WHERE iteration_id = ?", (iid,)).fetchone()[0])
                    intv_cnt = int(conn.execute("SELECT COUNT(*) FROM interventions WHERE iteration_id = ?", (iid,)).fetchone()[0])
                else:
                    def_cnt = 0
                    intv_cnt = 0

                wall_s = _duration_seconds(brief_utc, verdict_utc) if (brief_utc and verdict_utc) else None
                if wall_s is None:
                    wall_s = d["guard_duration_s"] if d["guard_duration_s"] is not None else d["wrapper_duration_s"]

                # Verified status: never infer verified for imported records unless 'VERIFIED by Claude'
                ver_by_claude = 0
                ver_outcome = "unverified"
                if matched_verdict:
                    ver_outcome = matched_verdict["outcome"]
                    ver_by_claude = 1 if matched_verdict["verified_by_claude"] else 0
                elif d["authoritative_status"] == "exited" and d["guard_exit_code"] == 0 and t_fail == 0 and def_cnt == 0:
                    # Check if project tasks for this project were explicitly verified via agyctl verify
                    v_tasks = conn.execute(
                        "SELECT COUNT(*) FROM tasks WHERE project_id = ? AND status = 'VERIFIED' AND quality = 'declared'",
                        (pid,),
                    ).fetchone()[0]
                    if v_tasks > 0:
                        ver_outcome = "verified"
                        ver_by_claude = 1

                sel_low = (d["selection_reason"] or "").lower()
                escalated = 1 if ("escalat" in sel_low or "failures=2" in sel_low or "switched_pool" in sel_low) else 0
                esc_reason = d["selection_reason"] if escalated else None

                dev_tok = d["agy_comp_tok"]
                dev_q = "reported" if dev_tok is not None else "unavailable"
                g_dur = d["guard_duration_s"]
                g_dur_q = d["guard_ended_quality"] or ("measured" if g_dur is not None else "unavailable")

                q_attr = quota_attr_map.get(did)
                q_h5 = q_attr[0] if q_attr else None
                q_wk = q_attr[1] if q_attr else None
                q_stat = "attributable" if q_attr else "unattributable"
                q_qual = q_attr[2] if q_attr else "unavailable"

                p_ver = d["plugin_version"] or proj_plugin_ver.get(pid)
                dec_id = d["decision_id"] if ("decision_id" in d.keys() and d["decision_id"]) else (
                    act_row["decision_id"] if (act_row is not None and "decision_id" in act_row.keys()) else None
                )
                rec_utc = start_utc or (act_row["recorded_utc"] if act_row else None)
                overall_q = "measured" if (g_dur_q == "measured" or sup_q == "measured" or t_q == "measured") else (d["quality"] or "reported")

                if tracker is not None:
                    tracker.snapshot(conn, "activities", act_id)
                conn.execute(
                    """
                    INSERT INTO activities (
                        activity_id, project_id, iteration_id, phase, dispatch_id, decision_id,
                        requested_model, actual_model, selection_reason,
                        task_category, computed_category, declared_category,
                        computed_risk, declared_risk, risk_hints_json,
                        language, language_quality, size_band, files_changed, lines_changed,
                        classification_source, plugin_version,
                        dev_tokens, dev_tokens_quality,
                        supervision_tokens, supervision_tokens_quality, supervision_responses, supervision_cache_read_tokens,
                        guard_duration_s, guard_duration_quality,
                        quota_delta_5h, quota_delta_weekly, quota_attribution, quota_quality,
                        test_pass, test_fail, test_duration_s, test_quality,
                        defect_count, correction_iterations, intervention_count,
                        wall_clock_s, escalated, escalation_reason,
                        verified_outcome, verified_by_claude, brief_utc, verdict_utc,
                        recorded_utc, source_kind, quality
                    ) VALUES (
                        ?, ?, ?, 'dispatch', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reconciled', ?
                    )
                    ON CONFLICT(activity_id) DO UPDATE SET
                        project_id = COALESCE(excluded.project_id, activities.project_id),
                        iteration_id = COALESCE(excluded.iteration_id, activities.iteration_id),
                        dispatch_id = COALESCE(excluded.dispatch_id, activities.dispatch_id),
                        decision_id = COALESCE(excluded.decision_id, activities.decision_id),
                        requested_model = COALESCE(excluded.requested_model, activities.requested_model),
                        actual_model = COALESCE(excluded.actual_model, activities.actual_model),
                        selection_reason = COALESCE(excluded.selection_reason, activities.selection_reason),
                        task_category = COALESCE(excluded.task_category, activities.task_category),
                        computed_category = COALESCE(excluded.computed_category, activities.computed_category),
                        declared_category = COALESCE(excluded.declared_category, activities.declared_category),
                        computed_risk = COALESCE(excluded.computed_risk, activities.computed_risk),
                        declared_risk = COALESCE(excluded.declared_risk, activities.declared_risk),
                        risk_hints_json = COALESCE(excluded.risk_hints_json, activities.risk_hints_json),
                        language = COALESCE(excluded.language, activities.language),
                        language_quality = CASE WHEN excluded.language IS NOT NULL THEN excluded.language_quality ELSE activities.language_quality END,
                        size_band = COALESCE(excluded.size_band, activities.size_band),
                        files_changed = COALESCE(excluded.files_changed, activities.files_changed),
                        lines_changed = COALESCE(excluded.lines_changed, activities.lines_changed),
                        classification_source = CASE WHEN excluded.classification_source != 'unavailable' THEN excluded.classification_source ELSE activities.classification_source END,
                        plugin_version = COALESCE(excluded.plugin_version, activities.plugin_version),
                        dev_tokens = COALESCE(excluded.dev_tokens, activities.dev_tokens),
                        dev_tokens_quality = CASE WHEN excluded.dev_tokens IS NOT NULL THEN excluded.dev_tokens_quality ELSE activities.dev_tokens_quality END,
                        supervision_tokens = COALESCE(excluded.supervision_tokens, activities.supervision_tokens),
                        supervision_tokens_quality = CASE WHEN excluded.supervision_tokens IS NOT NULL THEN excluded.supervision_tokens_quality ELSE activities.supervision_tokens_quality END,
                        supervision_responses = COALESCE(excluded.supervision_responses, activities.supervision_responses),
                        supervision_cache_read_tokens = COALESCE(excluded.supervision_cache_read_tokens, activities.supervision_cache_read_tokens),
                        guard_duration_s = COALESCE(excluded.guard_duration_s, activities.guard_duration_s),
                        guard_duration_quality = CASE WHEN excluded.guard_duration_s IS NOT NULL THEN excluded.guard_duration_quality ELSE activities.guard_duration_quality END,
                        quota_delta_5h = COALESCE(excluded.quota_delta_5h, activities.quota_delta_5h),
                        quota_delta_weekly = COALESCE(excluded.quota_delta_weekly, activities.quota_delta_weekly),
                        quota_attribution = COALESCE(excluded.quota_attribution, activities.quota_attribution),
                        quota_quality = CASE WHEN excluded.quota_quality != 'unavailable' THEN excluded.quota_quality ELSE activities.quota_quality END,
                        test_pass = COALESCE(excluded.test_pass, activities.test_pass),
                        test_fail = COALESCE(excluded.test_fail, activities.test_fail),
                        test_duration_s = COALESCE(excluded.test_duration_s, activities.test_duration_s),
                        test_quality = CASE WHEN excluded.test_quality != 'unavailable' THEN excluded.test_quality ELSE activities.test_quality END,
                        defect_count = excluded.defect_count,
                        correction_iterations = excluded.correction_iterations,
                        intervention_count = excluded.intervention_count,
                        wall_clock_s = COALESCE(excluded.wall_clock_s, activities.wall_clock_s),
                        escalated = excluded.escalated,
                        escalation_reason = COALESCE(excluded.escalation_reason, activities.escalation_reason),
                        verified_outcome = excluded.verified_outcome,
                        verified_by_claude = excluded.verified_by_claude,
                        brief_utc = COALESCE(excluded.brief_utc, activities.brief_utc),
                        verdict_utc = COALESCE(excluded.verdict_utc, activities.verdict_utc),
                        recorded_utc = COALESCE(excluded.recorded_utc, activities.recorded_utc),
                        quality = excluded.quality
                    """,
                    (
                        act_id, pid, iid, did, dec_id,
                        d["requested_model"], d["actual_model"], d["selection_reason"],
                        cls["computed_category"], cls["computed_category"], cls["declared_category"],
                        cls["computed_risk"], cls["declared_risk"],
                        json.dumps(cls["risk_hints"]) if cls["risk_hints"] else d["risk_hints_json"],
                        cls["language"], cls["language_quality"], cls["size_band"],
                        cls["files_changed"], cls["lines_changed"],
                        cls["classification_source"], p_ver,
                        dev_tok, dev_q,
                        sup_tokens, sup_q, sup_resps, sup_cache_read,
                        g_dur, g_dur_q,
                        q_h5, q_wk, q_stat, q_qual,
                        t_pass, t_fail, t_dur, t_q,
                        def_cnt, iter_corr, intv_cnt,
                        wall_s, escalated, esc_reason,
                        ver_outcome, ver_by_claude, brief_utc, verdict_utc,
                        rec_utc, overall_q,
                    ),
                )


def _ingest_model_decisions_jsonl(conn, path, stats, tracker=None):
    meta = _file_meta(path)
    cur = _get_cursor(conn, meta["path_hash"])
    start_offset = 0
    malformed_total = 0

    if cur is not None:
        same_head = _head_prefix_matches(path, cur["head_sha256"], meta["file_size"])
        if same_head and meta["file_size"] >= cur["byte_offset"]:
            if (
                meta["file_size"] == cur["file_size"]
                and meta["mtime_ns"] == cur["mtime_ns"]
                and cur["byte_offset"] == meta["file_size"]
            ):
                stats["files_skipped_unchanged"] += 1
                return
            start_offset = int(cur["byte_offset"])
            malformed_total = int(cur["malformed_lines"])

    stats["files_scanned"] += 1
    offset = start_offset
    saw_malformed_new = 0
    records = []

    try:
        with open(path, "rb") as fh:
            fh.seek(start_offset)
            while True:
                raw_line = fh.readline()
                if not raw_line:
                    break
                if not raw_line.endswith(b"\n"):
                    break
                offset += len(raw_line)
                s = raw_line.decode("utf-8", errors="replace").strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    saw_malformed_new += 1
                    continue
                if not isinstance(obj, dict) or not isinstance(obj.get("decision_id"), str) or not obj["decision_id"].strip():
                    saw_malformed_new += 1
                    continue
                records.append(obj)
    except OSError as exc:
        _record_ingest_error(conn, meta, "model_decisions_jsonl", "io_error", str(exc), stats)
        return

    malformed_total += saw_malformed_new
    stats["malformed_lines"] += saw_malformed_new

    with conn:
        for obj in records:
            did = obj["decision_id"].strip()
            utc = _to_iso_utc(obj.get("utc")) or _utc_now_iso()
            policy_ver = str(obj.get("policy_version") or "ladder-v1:unknown")[:64]
            complexity = str(obj.get("complexity") or "")[:32] or None
            failures = _safe_int(obj.get("failures"), 0)
            category = str(obj.get("category") or "")[:64] or None
            learned_from = str(obj.get("learned_from") or "")[:128] or None
            start_index = _safe_int_opt(obj.get("start_index"))
            sel_model = str(obj.get("selected_model") or "")[:128] or None
            sel_pool = str(obj.get("selected_pool") or "")[:128] or None
            sel_reason = redact_text(str(obj.get("selection_reason") or "")) or None
            outcome = str(obj.get("outcome") or "")[:64] or None
            resume_utc = _to_iso_utc(obj.get("resume_after_utc"))
            cands_json = json.dumps(obj.get("candidates") if isinstance(obj.get("candidates"), list) else [], separators=(",", ":"))
            qsnap_json = json.dumps(obj.get("quota_snapshot") if isinstance(obj.get("quota_snapshot"), dict) else {}, separators=(",", ":"))
            if tracker is not None:
                tracker.snapshot(conn, "model_decisions", did)
            conn.execute(
                """
                INSERT INTO model_decisions (
                    decision_id, utc, policy_version, complexity, failures, category,
                    learned_from, start_index, selected_model, selected_pool, selection_reason,
                    outcome, resume_after_utc, candidates_json, quota_snapshot_json, quality
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured')
                ON CONFLICT(decision_id) DO UPDATE SET
                    utc = excluded.utc,
                    policy_version = excluded.policy_version,
                    complexity = excluded.complexity,
                    failures = excluded.failures,
                    category = excluded.category,
                    learned_from = excluded.learned_from,
                    start_index = excluded.start_index,
                    selected_model = excluded.selected_model,
                    selected_pool = excluded.selected_pool,
                    selection_reason = excluded.selection_reason,
                    outcome = excluded.outcome,
                    resume_after_utc = excluded.resume_after_utc,
                    candidates_json = excluded.candidates_json,
                    quota_snapshot_json = excluded.quota_snapshot_json
                """,
                (
                    did, utc, policy_ver, complexity, failures, category,
                    learned_from, start_index, sel_model, sel_pool, sel_reason,
                    outcome, resume_utc, cands_json, qsnap_json,
                ),
            )
        meta["head_sha256"] = _prefix_head_token(path, offset)
        _upsert_cursor(conn, meta, "model_decisions_jsonl", offset, malformed_lines=malformed_total)


def _discover_transcript_files(transcript_roots):
    files = []
    seen = set()
    for root in transcript_roots or ():
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in sorted(filenames):
                if fname.lower().endswith(".jsonl"):
                    full = os.path.abspath(os.path.join(dirpath, fname))
                    k = path_key(full)
                    if k not in seen:
                        seen.add(k)
                        files.append(full)
    return sorted(files)


def ingest_all(
    db_path,
    data_dir=None,
    transcript_roots=None,
    projects=None,
    runs_dir=None,
    guard_runs_dir=None,
):
    """Run incremental, resumable, idempotent ingestion across all telemetry sources."""
    conn = connect(db_path, auto_migrate=True)
    tracker = _RowTracker()
    stats = {
        "ok": True,
        "db_path": redact_text(os.path.abspath(db_path)),
        "files_scanned": 0,
        "files_skipped_unchanged": 0,
        "rows_inserted": {t: 0 for t in _TRACKED_TABLES},
        "rows_updated": {t: 0 for t in _TRACKED_TABLES},
        "rows_unchanged": {t: 0 for t in _TRACKED_TABLES},
        "totals": {"inserted": 0, "updated": 0, "unchanged": 0},
        "malformed_lines": 0,
        "malformed_files": 0,
        "malformed_file_details": [],
    }
    try:
        reg_projects = _load_registered_projects(data_dir, projects)
        allowed_keys = {path_key(item["path"]) for item in reg_projects}
        allowed_hashes = {project_hash(item["path"]) for item in reg_projects}

        with conn:
            for item in reg_projects:
                _ensure_project(
                    conn,
                    item["path"],
                    quality="declared",
                    last_used_utc=item.get("last_used_utc"),
                    tracker=tracker,
                )

        # (a) Claude transcripts
        for jpath in _discover_transcript_files(transcript_roots):
            _ingest_transcript_file(conn, jpath, allowed_keys, allowed_hashes, stats, tracker=tracker)

        # (b) Wrapper run records + (d) agy stdout JSON
        if runs_dir and os.path.isdir(runs_dir):
            for rpath in sorted(glob.glob(os.path.join(runs_dir, "*.json"))):
                _ingest_wrapper_record(conn, rpath, runs_dir, stats, tracker=tracker)

        # (c) Authoritative guard state files
        if guard_runs_dir and os.path.isdir(guard_runs_dir):
            for gpath in sorted(glob.glob(os.path.join(guard_runs_dir, "*.json"))):
                _ingest_guard_state(conn, gpath, stats, tracker=tracker)

        # (e) Quota snapshots (quota.json + usage-snapshots)
        if data_dir:
            qpath = os.path.join(data_dir, "quota.json")
            if os.path.isfile(qpath):
                _ingest_quota_file(conn, qpath, stats, tracker=tracker)
            upath = os.path.join(data_dir, "usage.json")
            if os.path.isfile(upath):
                _ingest_quota_file(conn, upath, stats, tracker=tracker)
            for snap_dir_name in ("usage-snapshots", "quota-snapshots"):
                sdir = os.path.join(data_dir, snap_dir_name)
                if os.path.isdir(sdir):
                    for sp in sorted(glob.glob(os.path.join(sdir, "*.json"))):
                        _ingest_quota_file(conn, sp, stats, tracker=tracker)

        # (f) model-stats.json, model-decisions.jsonl, and project state.json (usage_snapshots + O4 dispatches)
        if data_dir:
            mpath = os.path.join(data_dir, "model-stats.json")
            if os.path.isfile(mpath):
                _ingest_model_stats(conn, mpath, stats, tracker=tracker)
            mdpath = os.path.join(data_dir, "model-decisions.jsonl")
            if os.path.isfile(mdpath):
                _ingest_model_decisions_jsonl(conn, mdpath, stats, tracker=tracker)

        state_meta = {}
        for sp in _collect_state_files(data_dir, reg_projects):
            _ingest_project_state(conn, sp, stats, tracker=tracker, state_meta=state_meta)

        # (g) Structured audit-pack evidence & Markdown best-effort imports + incidents
        ev_meta_map = {}
        all_audit_verdicts = []
        for item in reg_projects:
            p_path = item["path"]
            pid = project_hash(p_path)
            em, av = _ingest_project_evidence_and_markdown(conn, p_path, pid, stats, tracker=tracker)
            ev_meta_map.update(em)
            all_audit_verdicts.extend(av)

        _ingest_incidents(conn, data_dir, stats, tracker=tracker)

        # (h) Reconcile test run roles (final_verified vs supervisor_intermediate vs developer_reported)
        _reconcile_test_run_roles(conn, state_meta, all_audit_verdicts)

        # (i) Reconcile activities with task classification, supervision attribution, tests, findings & full-cycle fields
        _reconcile_activities(conn, reg_projects, ev_meta_map, all_audit_verdicts, stats, tracker=tracker)

        tracker.finalize(conn, stats)
        return stats
    finally:
        conn.close()
