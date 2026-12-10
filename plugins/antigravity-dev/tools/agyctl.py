#!/usr/bin/env python3
"""Process control and diagnostics CLI for agy-guard and plugin-launched agy."""

import argparse
import datetime
import glob
import io
import json
import os
import subprocess
import sys
import time
from collections import defaultdict


PS_LIST_CMD = (
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
    "Get-CimInstance Win32_Process | "
    "Select-Object ProcessId,ParentProcessId,Name,CommandLine,"
    "@{N='CreationDate';E={if($_.CreationDate){$_.CreationDate.ToUniversalTime().ToString('o')}else{$null}}} | "
    "ConvertTo-Json -Compress"
)


def parse_iso_utc(value):
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.timestamp()
    except Exception:
        return None


def _normalize_proc_entry(item):
    if "ProcessId" in item:
        pid = item.get("ProcessId")
        ppid = item.get("ParentProcessId")
        cdate = item.get("CreationDate")
        name = item.get("Name") or ""
        cmdline = item.get("CommandLine") or ""
    else:
        pid = item.get("pid")
        ppid = item.get("ppid", 0)
        cdate = item.get("creation_date")
        name = item.get("name") or ""
        cmdline = item.get("command_line") or ""
    if pid is None:
        return None
    return {
        "pid": int(pid),
        "ppid": int(ppid) if ppid is not None else 0,
        "name": name,
        "command_line": cmdline,
        "creation_date": cdate,
        "creation_ts": parse_iso_utc(cdate),
    }


def list_processes():
    override = os.environ.get("AGYCTL_PROCS_JSON", "").strip()
    if override:
        if os.path.isfile(override):
            with open(override, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        else:
            data = json.loads(override)
        if isinstance(data, dict):
            data = [data]
        return [p for p in (_normalize_proc_entry(i) for i in data if isinstance(i, dict)) if p is not None]

    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", PS_LIST_CMD],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "powershell process listing failed (rc={}): {}".format(
                proc.returncode, proc.stderr.strip()
            )
        )
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    return [p for p in (_normalize_proc_entry(i) for i in data if isinstance(i, dict)) if p is not None]


def is_plugin_agy(proc):
    return (
        proc["name"].lower() == "agy.exe"
        and "--dangerously-skip-permissions" in proc["command_line"]
    )


def is_agy_guard(proc):
    return proc["name"].lower() == "agy-guard.exe"


def is_agy_mcp_server(proc):
    name = (proc.get("name") or "").lower()
    base = os.path.splitext(name)[0]
    if not (base in ("uv", "uvx", "python", "pythonw") or base.startswith("python3")):
        return False
    cmd = (proc.get("command_line") or "").lower()
    return ("agy_mcp_server" in cmd) or ("agent-delegation" in cmd and "agy" in cmd)


def is_claude_code_process(proc):
    if is_agy_mcp_server(proc):
        return False
    name = (proc.get("name") or "").lower()
    base = os.path.splitext(name)[0]
    cmd = (proc.get("command_line") or "").lower()
    if base == "claude":
        return True
    if base in ("node", "bun") and "claude" in cmd:
        return not any(tok in cmd for tok in ("mcp-server", "mcp_server", "mcp serve", "agy_mcp_server"))
    return False


def _self_pid():
    raw = os.environ.get("AGYCTL_SELF_PID", "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return os.getpid()


def is_target_root(proc):
    return is_plugin_agy(proc) or is_agy_guard(proc)


def build_process_index(procs):
    by_pid = {}
    children_by_ppid = defaultdict(list)
    for p in procs:
        by_pid[p["pid"]] = p
        if p["ppid"] != p["pid"]:
            children_by_ppid[p["ppid"]].append(p)
    return by_pid, children_by_ppid


def build_descendant_tree(root_pid, by_pid, children_by_ppid, min_creation_ts=None, visited=None):
    if visited is None:
        visited = set([root_pid])
    parent_proc = by_pid.get(root_pid)
    parent_ts = parent_proc["creation_ts"] if parent_proc else min_creation_ts
    nodes = []
    for child in children_by_ppid.get(root_pid, []):
        cpid = child["pid"]
        if cpid in visited:
            continue
        if parent_ts is not None and child["creation_ts"] is not None:
            if child["creation_ts"] + 1.0 < parent_ts:
                continue
        visited.add(cpid)
        nodes.append(
            {
                "pid": cpid,
                "ppid": child["ppid"],
                "name": child["name"],
                "command_line": child["command_line"],
                "creation_date": child["creation_date"],
                "descendants": build_descendant_tree(
                    cpid, by_pid, children_by_ppid, visited=visited
                ),
            }
        )
    return nodes


def flatten_tree_pids(tree_nodes):
    pids = []
    for node in tree_nodes:
        pids.append(node["pid"])
        pids.extend(flatten_tree_pids(node.get("descendants", [])))
    return pids


def allowed_kill_pids(procs, by_pid, children_by_ppid):
    allowed = set()
    for p in procs:
        if is_target_root(p):
            allowed.add(p["pid"])
            tree = build_descendant_tree(p["pid"], by_pid, children_by_ppid)
            allowed.update(flatten_tree_pids(tree))
    return allowed


def get_runs_dir():
    for name in ("AGYCTL_RUNS_DIR", "AGENT_MCP_RUN_DIR"):
        override = os.environ.get(name)
        if override and override.strip():
            return os.path.expanduser(override.strip())
    return os.path.join(os.path.expanduser("~"), ".agent-delegation-mcp", "runs")


def load_run_records():
    runs_dir = get_runs_dir()
    records = []
    if not os.path.isdir(runs_dir):
        return records
    for path in sorted(glob.glob(os.path.join(runs_dir, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                records.append((path, data))
        except Exception as exc:
            records.append((path, {"_parse_error": str(exc)}))
    return records


def resolve_record_path(run_id):
    runs_dir = get_runs_dir()
    name = run_id if run_id.endswith(".json") else run_id + ".json"
    return os.path.join(runs_dir, name)


def format_proc_with_tree(proc, by_pid, children_by_ppid):
    kind = "agy-guard" if is_agy_guard(proc) else "plugin-agy"
    return {
        "pid": proc["pid"],
        "ppid": proc["ppid"],
        "name": proc["name"],
        "kind": kind,
        "command_line": proc["command_line"],
        "creation_date": proc["creation_date"],
        "descendants": build_descendant_tree(proc["pid"], by_pid, children_by_ppid),
    }


def cmd_procs(_args):
    procs = list_processes()
    by_pid, children_by_ppid = build_process_index(procs)
    plugin_agy = [
        format_proc_with_tree(p, by_pid, children_by_ppid)
        for p in procs
        if is_plugin_agy(p)
    ]
    agy_guards = [
        format_proc_with_tree(p, by_pid, children_by_ppid)
        for p in procs
        if is_agy_guard(p)
    ]
    out = {
        "plugin_agy": plugin_agy,
        "agy_guards": agy_guards,
        "processes": agy_guards + plugin_agy,
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_preflight(args):
    procs = list_processes()
    by_pid, children_by_ppid = build_process_index(procs)
    guards = [
        format_proc_with_tree(p, by_pid, children_by_ppid)
        for p in procs
        if is_agy_guard(p)
    ]
    plugin_agy = [
        format_proc_with_tree(p, by_pid, children_by_ppid)
        for p in procs
        if is_plugin_agy(p)
    ]
    live_records = []
    stale_records = []
    for path, rec in load_run_records():
        if "_parse_error" in rec:
            continue
        if rec.get("state") == "stale" or rec.get("stale") is True:
            continue
        pid = rec.get("pid")
        if isinstance(pid, int) and pid in by_pid:
            proc_info = by_pid[pid]
            run_id = rec.get("run_id") or os.path.splitext(os.path.basename(path))[0]
            img_ok = (proc_info.get("name") or "").lower() in ("agy.exe", "agy-guard.exe")
            raw_start = rec.get("started_at") or rec.get("started_at_utc") or rec.get("created_at")
            rec_start_ts = (
                float(raw_start)
                if isinstance(raw_start, (int, float))
                else parse_iso_utc(raw_start)
            )
            proc_ts = proc_info.get("creation_ts")
            time_ok = True
            if rec_start_ts is not None and proc_ts is not None:
                time_ok = proc_ts <= rec_start_ts + 5.0
            if img_ok and time_ok:
                live_records.append(
                    {
                        "run_id": run_id,
                        "record_path": path,
                        "recorded_state": rec.get("state"),
                        "pid": pid,
                        "live_process_name": proc_info["name"],
                        "live_command_line": proc_info["command_line"],
                    }
                )
            else:
                reason = "pid_reused_wrong_image" if not img_ok else "pid_reused_newer_creation_time"
                rec["stale"] = True
                rec["stale_reason"] = reason
                if rec.get("state") == "running":
                    rec["state"] = "stale"
                try:
                    with open(path, "w", encoding="utf-8") as fh:
                        json.dump(rec, fh, indent=2)
                except OSError:
                    pass
                stale_records.append(
                    {
                        "run_id": run_id,
                        "record_path": path,
                        "pid": pid,
                        "live_process_name": proc_info["name"],
                        "reason": reason,
                    }
                )
    sp = settings_path(args)
    sp_data = read_json(sp, {}) or {}
    sp_env = (sp_data.get("env") or {}) if isinstance(sp_data, dict) else {}
    has_managed = any(k in sp_env for k in MANAGED_ENV_KEYS)
    stale_mcp, mcp_age_status = find_stale_mcp_servers(
        args, procs=procs, sp=sp, has_managed_keys=has_managed, return_status=True
    )
    ok = (not guards) and (not plugin_agy) and (not live_records) and (not stale_mcp)
    out_obj = {
        "ok": ok,
        "agy_guards": guards,
        "plugin_agy": plugin_agy,
        "live_run_records": live_records,
        "stale_run_records": stale_records,
        "stale_mcp_servers": stale_mcp,
    }
    if mcp_age_status == "skipped":
        out_obj["mcp_age_check"] = "skipped"
    if stale_mcp:
        out_obj["action"] = "restart_claude"
        out_obj["restart_reason"] = "MCP server started before setup"
    print(json.dumps(out_obj, indent=2))
    return 0 if ok else 3


def cmd_status(args):
    path = resolve_record_path(args.run_id)
    if not os.path.isfile(path):
        print(json.dumps({"error": "run record not found", "path": path}))
        return 1
    with open(path, "r", encoding="utf-8") as fh:
        rec = json.load(fh)
    procs = list_processes()
    by_pid, children_by_ppid = build_process_index(procs)
    pid = rec.get("pid")
    recorded_state = rec.get("state")
    started_at = rec.get("started_at")
    min_ts = (float(started_at) - 1.0) if isinstance(started_at, (int, float)) else None

    pid_alive = isinstance(pid, int) and pid in by_pid
    if isinstance(pid, int):
        descendants = build_descendant_tree(
            pid, by_pid, children_by_ppid, min_creation_ts=min_ts
        )
    else:
        descendants = []
    descendants_alive = len(descendants) > 0
    real_alive = pid_alive or descendants_alive
    recorded_running = recorded_state == "running"
    mismatch = recorded_running != real_alive

    out = {
        "run_id": rec.get("run_id") or args.run_id,
        "record_path": path,
        "pid": pid,
        "recorded_state": recorded_state,
        "pid_alive": pid_alive,
        "descendants_alive": descendants_alive,
        "real_alive": real_alive,
        "descendants": descendants,
        "mismatch": mismatch,
        "status": "MISMATCH" if mismatch else "OK",
    }
    print(json.dumps(out, indent=2))
    return 0


def taskkill_tree(pid):
    res = subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()


def wait_pids_gone(tracked_pids, timeout_seconds=15.0):
    deadline = time.monotonic() + timeout_seconds
    remaining = set(tracked_pids)
    while remaining:
        procs = list_processes()
        live_pids = set(p["pid"] for p in procs)
        remaining = tracked_pids & live_pids
        if not remaining:
            return []
        if time.monotonic() >= deadline:
            return sorted(remaining)
        time.sleep(0.25)
    return []


def cancel_single_pid(pid, procs, by_pid, children_by_ppid):
    allowed = allowed_kill_pids(procs, by_pid, children_by_ppid)
    if pid not in by_pid:
        return {
            "pid": pid,
            "status": "already_gone",
            "killed_pids": [],
            "remaining_pids": [],
            "ok": True,
        }
    if pid not in allowed:
        return {
            "pid": pid,
            "status": "refused",
            "error": "process is not a plugin-launched agy, agy-guard.exe, or descendant",
            "process_name": by_pid[pid]["name"],
            "killed_pids": [],
            "remaining_pids": [pid],
            "ok": False,
        }
    tree = build_descendant_tree(pid, by_pid, children_by_ppid)
    tracked = set([pid]) | set(flatten_tree_pids(tree))
    rc, stdout, stderr = taskkill_tree(pid)
    remaining = wait_pids_gone(tracked, timeout_seconds=15.0)
    return {
        "pid": pid,
        "status": "killed" if not remaining else "timeout",
        "taskkill_rc": rc,
        "taskkill_stdout": stdout,
        "taskkill_stderr": stderr,
        "tracked_pids": sorted(tracked),
        "remaining_pids": remaining,
        "ok": len(remaining) == 0,
    }


def cmd_cancel(args):
    procs = list_processes()
    by_pid, children_by_ppid = build_process_index(procs)

    if args.all_plugin_runs:
        roots = [p for p in procs if is_target_root(p)]
        if not roots:
            print(
                json.dumps(
                    {"ok": True, "killed": [], "remaining_pids": []},
                    indent=2,
                )
            )
            return 0
        tracked = set()
        root_pids = set(r["pid"] for r in roots)
        for r in roots:
            tracked.add(r["pid"])
            tracked.update(
                flatten_tree_pids(
                    build_descendant_tree(r["pid"], by_pid, children_by_ppid)
                )
            )
        # Kill top-level roots first (ones not descended from another root)
        descendants_of_roots = tracked - root_pids
        kill_targets = [r["pid"] for r in roots if r["pid"] not in descendants_of_roots]
        if not kill_targets:
            kill_targets = [r["pid"] for r in roots]
        results = []
        for pid in kill_targets:
            rc, stdout, stderr = taskkill_tree(pid)
            results.append(
                {
                    "pid": pid,
                    "taskkill_rc": rc,
                    "taskkill_stdout": stdout,
                    "taskkill_stderr": stderr,
                }
            )
        remaining = wait_pids_gone(tracked, timeout_seconds=15.0)
        ok = len(remaining) == 0
        print(
            json.dumps(
                {
                    "ok": ok,
                    "killed": results,
                    "tracked_pids": sorted(tracked),
                    "remaining_pids": remaining,
                },
                indent=2,
            )
        )
        return 0 if ok else 4

    if not args.run_id:
        print(json.dumps({"error": "specify <run_id> or --all-plugin-runs"}))
        return 1

    path = resolve_record_path(args.run_id)
    if not os.path.isfile(path):
        print(json.dumps({"error": "run record not found", "path": path}))
        return 1
    with open(path, "r", encoding="utf-8") as fh:
        rec = json.load(fh)
    pid = rec.get("pid")
    if not isinstance(pid, int):
        print(json.dumps({"error": "record has no integer pid", "run_id": args.run_id}))
        return 1
    res = cancel_single_pid(pid, procs, by_pid, children_by_ppid)
    res["run_id"] = rec.get("run_id") or args.run_id
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 4


def cmd_reap(_args):
    procs = list_processes()
    by_pid, children_by_ppid = build_process_index(procs)
    allowed = allowed_kill_pids(procs, by_pid, children_by_ppid)

    killed = []
    skipped = []
    failed = []
    seen_pids = set()

    for path, rec in load_run_records():
        if "_parse_error" in rec:
            continue
        if rec.get("state") == "running":
            continue
        pid = rec.get("pid")
        run_id = rec.get("run_id") or os.path.splitext(os.path.basename(path))[0]
        if not isinstance(pid, int) or pid not in by_pid:
            continue
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        if pid not in allowed:
            skipped.append(
                {
                    "run_id": run_id,
                    "pid": pid,
                    "process_name": by_pid[pid]["name"],
                    "reason": "not a plugin-launched agy, agy-guard.exe, or descendant",
                }
            )
            continue
        res = cancel_single_pid(pid, procs, by_pid, children_by_ppid)
        res["run_id"] = run_id
        if res["ok"]:
            killed.append(res)
        else:
            failed.append(res)
        # Refresh process list after killing
        procs = list_processes()
        by_pid, children_by_ppid = build_process_index(procs)
        allowed = allowed_kill_pids(procs, by_pid, children_by_ppid)

    out = {
        "ok": len(failed) == 0,
        "killed": killed,
        "skipped": skipped,
        "failed": failed,
    }
    print(json.dumps(out, indent=2))
    return 0 if len(failed) == 0 else 4


# ---------------------------------------------------------------------------
# Extensions (plugin milestone 1). Everything below is stdlib-only.
# Exit codes: 0 ok, 1 error, 2 usage / invalid input, 3 preflight not clean,
# 4 kill failed, 5 loop_detected / no_progress, 6 no usable model,
# 7 refused (rule violation), 8 quota blocked, 9 security check failed.
# ---------------------------------------------------------------------------

import hashlib
import re
import shlex
import glob
import shutil
import tempfile
try:
    import winreg
except ImportError:
    winreg = None

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
GUARD_SRC = os.path.join(PLUGIN_ROOT, "tools", "agy-guard.exe")
GUARD_CS = os.path.join(PLUGIN_ROOT, "guard", "AgyGuard.cs")
GUARD_SHA = os.path.join(PLUGIN_ROOT, "guard", "agy-guard.exe.sha256")
WORKFLOW_SUBDIR = os.path.join(".agent-runs", "antigravity-dev")

MANAGED_ENV_KEYS = (
    "AGY_BIN",
    "AGY_MCP_MODEL",
    "AGENT_MCP_QUOTA_CHECK_TIMEOUT",
    "MCP_TIMEOUT",
    "AGY_MCP_FATAL_PATTERNS",
    "AGY_GUARD_FORCE_JSON",
)
STATIC_ENV = {
    "AGENT_MCP_QUOTA_CHECK_TIMEOUT": "20",
    "MCP_TIMEOUT": "60000",
    "AGY_MCP_FATAL_PATTERNS": "resource_exhausted,individual quota reached",
    "AGY_GUARD_FORCE_JSON": "1",
}
NUMERIC_TIMEOUT_KEYS = ("MCP_TIMEOUT", "AGENT_MCP_QUOTA_CHECK_TIMEOUT")
HKCU_ENV_SUBKEY = r"Environment"
HKLM_ENV_SUBKEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"

WINGET_PACKAGES = [
    # (tool, winget id, expected publisher substring, how to detect)
    ("python", "Python.Python.3.12", "Python Software Foundation", "python"),
    ("uv", "astral-sh.uv", "Astral", "uv"),
    ("git", "Git.Git", "The Git Development Community", "git"),
    ("agy", "Google.AntigravityCLI", "Google", "agy"),
]

DANGEROUS_GIT_KEYS = ("fsmonitor", "hookspath", "pager", "external", "textconv", "alias", "include", "sshcommand", "askpass", "editor")
GIT_SAFE = ["-c", "core.fsmonitor=", "-c", "core.hooksPath=NUL", "-c", "core.pager=cat",
            "-c", "diff.external=", "--no-pager"]

LOOP_REOPEN_LIMIT = 3
SUMMARY_MAX_LINES = 59

QUOTA_PATTERNS = (
    "resource_exhausted",
    "code 429",
    "individual quota reached",
    "upgrade your subscription",
    "overage",
)
RESET_RE = re.compile(r"Resets in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?", re.I)
INVALID_MODEL_RE = re.compile(r'invalid model selection \(--model "([^"]*)"', re.I)

DEFAULT_RESERVE = 0.15
DEFAULT_LADDER = [
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-carbon-medium",
    "gemini-4-neon-medium",
    "claude-sonnet-5-5-medium",
    "gemini-4-carbon-high",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-high",
]
DEFAULT_CONFIG = {
    "reserve": {},
    "ladder": list(DEFAULT_LADDER),
    "allow_xhigh": False,
}


# ---------------------------------------------------------------- helpers ---

def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value):
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def out(obj, rc=0):
    print(json.dumps(obj, indent=2, ensure_ascii=False))
    return rc


def sha16(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_project(path):
    full = os.path.abspath(path)
    return full.rstrip("\\/") if len(full) > 3 else full


def workspace_key(path):
    """Same key the guard uses for its mutex: sha16(lower(full path))."""
    return sha16(norm_project(path).lower())


def atomic_write_text(path, text):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


def data_dir(args):
    for cand in (os.environ.get("AGYCTL_DATA_DIR"), getattr(args, "data_dir", None),
                 os.environ.get("CLAUDE_PLUGIN_DATA")):
        if cand and cand.strip():
            return os.path.abspath(cand.strip())
    return os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".antigravity-dev")


def settings_path(args):
    for cand in (os.environ.get("AGYCTL_SETTINGS"), getattr(args, "settings", None)):
        if cand and cand.strip():
            return os.path.abspath(cand.strip())
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    if cfg and cfg.strip():
        return os.path.abspath(os.path.join(cfg.strip(), "settings.json"))
    return os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".claude", "settings.json")


def session_timing_path(args):
    return os.path.join(data_dir(args), "session-timing.json")


def _update_session_timing(args, **updates):
    path = session_timing_path(args)
    os.makedirs(data_dir(args), exist_ok=True)
    cur = read_json(path, {}) or {}
    if not isinstance(cur, dict):
        cur = {}
    cur.update(updates)
    atomic_write_text(path, json.dumps(cur, indent=2))
    return cur


def _setup_ref_timestamp(args, sp=None, has_managed_keys=False):
    timing = read_json(session_timing_path(args), {}) or {}
    setup_ts = parse_iso_utc(timing.get("setup_utc"))
    if setup_ts is not None:
        return setup_ts
    if sp and has_managed_keys and os.path.isfile(sp):
        try:
            return os.path.getmtime(sp)
        except OSError:
            pass
    return None


def _find_claude_ancestor_pid(by_pid, start_pid):
    cur = start_pid
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        proc = by_pid.get(cur)
        if not proc:
            return None
        if is_claude_code_process(proc):
            return cur
        ppid = proc.get("ppid")
        if not ppid or ppid == cur:
            return None
        cur = ppid
    return None


def find_stale_mcp_servers(args, procs=None, sp=None, has_managed_keys=False, return_status=False):
    ref_ts = _setup_ref_timestamp(args, sp=sp, has_managed_keys=has_managed_keys)
    if ref_ts is None:
        return ([], "not_applicable") if return_status else []
    if procs is None:
        try:
            procs = list_processes()
        except Exception:
            return ([], "skipped") if return_status else []
    by_pid, children_by_ppid = build_process_index(procs)
    claude_pid = _find_claude_ancestor_pid(by_pid, _self_pid())
    if claude_pid is None:
        return ([], "skipped") if return_status else []
    tree = build_descendant_tree(claude_pid, by_pid, children_by_ppid)
    desc_pids = flatten_tree_pids(tree)
    stale = []
    for dpid in desc_pids:
        p = by_pid.get(dpid)
        if not p or not is_agy_mcp_server(p):
            continue
        cts = p.get("creation_ts")
        if cts is not None and cts < ref_ts:
            stale.append({
                "pid": p["pid"],
                "name": p["name"],
                "creation_date": p["creation_date"],
                "command_line": redact_home(p["command_line"]),
            })
    return (stale, "ok") if return_status else stale


def cmd_verify_run(args):
    path = resolve_record_path(args.run_id)
    if not os.path.isfile(path):
        return out({"ok": False, "error": "run record not found", "run_id": args.run_id, "path": redact_home(path)}, 1)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rec = json.load(fh)
    except Exception as exc:
        return out({"ok": False, "error": "failed to read run record: {}".format(exc), "run_id": args.run_id}, 1)

    argv = rec.get("argv")
    argv0 = argv[0] if isinstance(argv, list) and argv else ""
    basename = os.path.basename(str(argv0)).lower()
    run_id = rec.get("run_id") or args.run_id
    if basename == "agy-guard.exe":
        return out({"ok": True, "run_id": run_id, "argv0": redact_home(str(argv0)), "guard_active": True}, 0)

    pid = rec.get("pid")
    cancel_res = None
    if isinstance(pid, int):
        procs = list_processes()
        by_pid, children_by_ppid = build_process_index(procs)
        cancel_res = cancel_single_pid(pid, procs, by_pid, children_by_ppid)

    proj_candidate = args.project_dir or rec.get("cwd") or os.getcwd()
    proj = find_workflow_root(proj_candidate) if proj_candidate else None
    blocked_proj = None
    msg = (
        "Guard bypassed: the agent-delegation server was started before setup. "
        "Restart Claude Code and run /antigravity-dev:antigravity-dev resume."
    )
    if proj and os.path.isfile(state_file(proj)):
        st = load_state(proj)
        st["status"] = "blocked"
        st["stop_reason"] = msg
        save_state(args, proj, st)
        append_md(
            proj,
            "HISTORY.md",
            "- {} iteration {}: BLOCKED ({})".format(iso(now_utc()), st["iteration"], msg),
        )
        blocked_proj = proj

    res = {
        "ok": False,
        "guard_active": False,
        "run_id": run_id,
        "argv0": redact_home(str(argv0)),
        "cancel": cancel_res,
        "project_blocked": blocked_proj,
        "error": msg,
    }
    return stop_out(res, 9, msg)


def guard_dst(args):
    return os.path.join(data_dir(args), "bin", "agy-guard.exe")


def _registry_path():
    if winreg is None or os.environ.get("AGYCTL_NO_REGISTRY_PATH") == "1":
        return ""
    parts = []
    for root, subkey in (
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ):
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as k:
                val, _typ = winreg.QueryValueEx(k, "Path")
                if isinstance(val, str) and val.strip():
                    parts.append(os.path.expandvars(val))
        except OSError:
            pass
    return os.pathsep.join(parts)


def _known_tool_candidates(default_name):
    localappdata = os.environ.get("LOCALAPPDATA", "")
    userprofile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    winget_links = os.path.join(localappdata, "Microsoft", "WinGet", "Links") if localappdata else ""
    cands = []
    if default_name == "agy":
        if localappdata:
            cands.append(os.path.join(localappdata, "agy", "bin", "agy.exe"))
    elif default_name == "uv":
        if userprofile:
            cands.append(os.path.join(userprofile, ".local", "bin", "uv.exe"))
    elif default_name == "git":
        cands.append(os.path.join(pf, "Git", "cmd", "git.exe"))
        cands.append(os.path.join(pf86, "Git", "cmd", "git.exe"))
    if winget_links:
        cands.append(os.path.join(winget_links, default_name + ".exe"))
    return cands


def tool_cmd(env_name, default_name):
    """Command list for an external tool; env override (tests) may be a .py script."""
    override = os.environ.get(env_name)
    if override and override.strip():
        o = override.strip()
        return [sys.executable, o] if o.lower().endswith(".py") else [o]
    found = shutil.which(default_name)
    if found:
        return [found]
    for cand in _known_tool_candidates(default_name):
        if os.path.isfile(cand):
            return [cand]
    reg_path = _registry_path()
    if reg_path:
        found = shutil.which(default_name, path=reg_path)
        if found:
            return [found]
    return None


def run_cmd(cmd, cwd=None, timeout=60, env=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env, check=False,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout or "", p.stderr or ""
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after {}s".format(timeout)


def redact_url(url):
    return re.sub(r"//[^/@\s]+@", "//***@", url)


def redact_home(text):
    if not isinstance(text, str):
        return text
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    if home:
        text = re.sub(re.escape(home), "<home>", text, flags=re.I)
        alt = home.replace("\\", "/")
        if alt != home:
            text = re.sub(re.escape(alt), "<home>", text, flags=re.I)
    return text


def stop_out(obj, rc, next_step):
    obj["next_step"] = next_step
    print("Next step: " + next_step, file=sys.stderr)
    return out(obj, rc)


# ------------------------------------------------------------------- paths ---

def cmd_paths(args):
    return out({
        "plugin_root": PLUGIN_ROOT,
        "data_dir": data_dir(args),
        "settings": settings_path(args),
        "guard_source": GUARD_SRC,
        "guard_cs": GUARD_CS,
        "guard_sha256": GUARD_SHA,
        "guard_installed": guard_dst(args),
        "quota_file": os.path.join(data_dir(args), "quota.json"),
        "config_file": os.path.join(data_dir(args), "config.json"),
        "model_stats_file": os.path.join(data_dir(args), "model-stats.json"),
        "manifest": os.path.join(data_dir(args), "setup-manifest.json"),
        "runs_dir": get_runs_dir(),
    })


# ------------------------------------------------------------------ config ---

def config_path(args):
    return os.path.join(data_dir(args), "config.json")


def load_config(args):
    raw = read_json(config_path(args), {}) or {}
    cfg = {
        "reserve": dict(raw.get("reserve") or {}),
        "ladder": list(raw.get("ladder") or DEFAULT_LADDER),
        "allow_xhigh": bool(raw.get("allow_xhigh", False)),
    }
    if isinstance(raw.get("crg_bin"), str):
        cfg["crg_bin"] = raw["crg_bin"]
    return cfg


def get_pool_reserve(cfg, pool):
    reserves = cfg.get("reserve") or {}
    if pool in reserves:
        return float(reserves[pool])
    return float(reserves.get("*", DEFAULT_RESERVE))


def cmd_config(args):
    cfg = load_config(args)
    if args.action == "get":
        if not args.key:
            return out({"ok": True, "config": cfg, "default_reserve": DEFAULT_RESERVE})
        key = args.key
        if key.startswith("reserve."):
            pool = key[len("reserve."):]
            return out({"ok": True, "key": key, "value": get_pool_reserve(cfg, pool)})
        if key in cfg:
            return out({"ok": True, "key": key, "value": cfg[key]})
        return out({"ok": False, "error": "unknown config key: " + key}, 2)
    # set
    if not args.key or args.value is None:
        return out({"ok": False, "error": "config set requires KEY and VALUE"}, 2)
    key, raw_val = args.key, args.value
    if key.startswith("reserve."):
        pool = key[len("reserve."):]
        if not pool:
            return out({"ok": False, "error": "empty pool name in reserve.<pool>"}, 2)
        try:
            val = float(raw_val)
        except ValueError:
            return out({"ok": False, "error": "reserve must be a float between 0 and 1"}, 2)
        if not (0.0 <= val <= 1.0):
            return out({"ok": False, "error": "reserve must be between 0.0 and 1.0"}, 2)
        cfg.setdefault("reserve", {})[pool] = val
    elif key == "allow_xhigh":
        low = raw_val.strip().lower()
        if low in ("true", "1", "yes"):
            val = True
        elif low in ("false", "0", "no"):
            val = False
        else:
            return out({"ok": False, "error": "allow_xhigh must be true or false"}, 2)
        cfg["allow_xhigh"] = val
    elif key == "ladder":
        try:
            parsed = json.loads(raw_val) if raw_val.strip().startswith("[") else [
                x.strip() for x in raw_val.split(",") if x.strip()
            ]
        except ValueError as exc:
            return out({"ok": False, "error": "invalid ladder JSON: " + str(exc)}, 2)
        if not isinstance(parsed, list) or not parsed or not all(isinstance(x, str) and x for x in parsed):
            return out({"ok": False, "error": "ladder must be a non-empty list of model ids"}, 2)
        val = parsed
        cfg["ladder"] = val
    elif key == "crg_bin":
        val = raw_val.strip()
        cfg["crg_bin"] = val
    else:
        return out({"ok": False, "error": "unsupported config key: " + key}, 2)
    atomic_write_text(config_path(args), json.dumps(cfg, indent=2) + "\n")
    return out({"ok": True, "key": key, "value": val, "config": cfg})


# ------------------------------------------------------------------- usage ---

def _parse_group_models(desc):
    m = re.search(r"Models within this group:\s*(.+)", desc or "", re.I)
    if not m:
        return []
    return [x.strip() for x in m.group(1).split(",") if x.strip()]


def parse_usage_json(raw_text):
    try:
        data = json.loads(raw_text)
    except ValueError as exc:
        return {"status": "unknown", "error": "unparsable usage JSON: " + str(exc), "pools": {}}
    if not isinstance(data, dict):
        return {"status": "unknown", "error": "usage JSON root is not an object", "pools": {}}
    groups = ((data.get("command") or {}).get("data") or {}).get("groups")
    if not isinstance(groups, list) or not groups:
        return {"status": "unknown", "error": "missing command.data.groups", "pools": {}}
    pools = {}
    all_known = True
    for g in groups:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str) or not g["name"].strip():
            all_known = False
            continue
        gname = g["name"].strip()
        models = _parse_group_models(g.get("description") or "")
        buckets = g.get("buckets")
        if not isinstance(buckets, list):
            pools[gname] = {"status": "unknown", "models": models, "error": "missing buckets"}
            all_known = False
            continue
        by_win = {}
        for b in buckets:
            if not isinstance(b, dict):
                continue
            win = b.get("window")
            frac = b.get("remaining_fraction")
            if win in ("weekly", "5h") and isinstance(frac, (int, float)) and not isinstance(frac, bool):
                by_win[win] = {
                    "remaining_fraction": float(frac),
                    "reset_time": b.get("reset_time") if isinstance(b.get("reset_time"), str) else None,
                }
        if "weekly" not in by_win or "5h" not in by_win:
            pools[gname] = {"status": "unknown", "models": models, "error": "missing weekly or 5h bucket"}
            all_known = False
            continue
        pools[gname] = {
            "status": "known",
            "models": models,
            "weekly": by_win["weekly"],
            "5h": by_win["5h"],
            "min_remaining": min(by_win["weekly"]["remaining_fraction"], by_win["5h"]["remaining_fraction"]),
        }
    return {
        "status": "known" if (pools and all_known) else "unknown",
        "fetched_utc": iso(now_utc()),
        "pools": pools,
    }


def fetch_usage(timeout=None):
    if timeout is None:
        try:
            timeout = float(os.environ.get("AGYCTL_USAGE_TIMEOUT") or 30)
        except ValueError:
            timeout = 30
    cmd = tool_cmd("AGYCTL_AGY", "agy")
    if not cmd:
        return {"status": "unknown", "error": "agy not found", "pools": {}}
    rc, so, se = run_cmd(cmd + ["usage", "--json"], timeout=timeout)
    if rc != 0:
        return {
            "status": "unknown",
            "error": (se or so).strip()[-500:] or "agy usage rc={}".format(rc),
            "pools": {},
        }
    return parse_usage_json(so)


def cmd_usage(_args):
    return out(fetch_usage())


# ------------------------------------------------------------------ models ---

def model_pool(model_id, usage=None, display_map=None):
    m = (model_id or "").lower()
    pools = (usage or {}).get("pools") or {}
    disp = (display_map or {}).get(model_id) if display_map else None
    if disp and pools:
        disp_l = disp.lower()
        for pname, pinfo in pools.items():
            for entry in pinfo.get("models") or []:
                el = entry.lower()
                if disp_l == el or disp_l.startswith(el + " ("):
                    return pname
    if m.startswith("claude-") or m.startswith("gpt-"):
        for pname in pools:
            pl = pname.lower()
            if "claude" in pl or "gpt" in pl:
                return pname
        return "Claude and GPT models"
    if m.startswith("gemini-"):
        for pname in pools:
            if "gemini" in pname.lower():
                return pname
        return "Gemini Models"
    return "unknown"


def list_agy_models_with_names():
    cmd = tool_cmd("AGYCTL_AGY", "agy")
    if not cmd:
        return None, {}, "agy not found"
    rc, so, se = run_cmd(cmd + ["models"], timeout=60)
    if rc != 0:
        return None, {}, (se or so).strip()[-500:] or "agy models rc={}".format(rc)
    ids = []
    display_map = {}
    for line in so.splitlines():
        line = line.strip()
        if not line or line.lower().startswith(("fetching", "available")):
            continue
        parts = re.split(r"\t+|\s{2,}", line, 1)
        tok = parts[0].strip().lstrip("-* ")
        if re.match(r"^[a-z0-9][a-z0-9.\-_/]*$", tok, re.I) and "-" in tok:
            ids.append(tok)
            if len(parts) > 1 and parts[1].strip():
                display_map[tok] = parts[1].strip()
    return ids, display_map, None


def list_agy_models():
    ids, _display_map, err = list_agy_models_with_names()
    return ids, err


def invalid_models_path(args):
    return os.path.join(data_dir(args), "invalid-models.json")


def quota_path(args):
    return os.path.join(data_dir(args), "quota.json")


def load_quota(args, auto_unblock=True):
    q = read_json(quota_path(args), {"pools": {}, "history": []}) or {"pools": {}, "history": []}
    q.setdefault("pools", {})
    q.setdefault("history", [])
    changed = False
    if auto_unblock:
        for pool, ent in list(q["pools"].items()):
            reset = parse_iso(ent.get("reset_utc"))
            if ent.get("blocked") and reset and reset <= now_utc():
                q["history"].append({"utc": iso(now_utc()), "pool": pool, "event": "auto_unblocked",
                                     "reset_utc": ent.get("reset_utc")})
                del q["pools"][pool]
                changed = True
        if changed:
            q["history"] = q["history"][-50:]
            atomic_write_text(quota_path(args), json.dumps(q, indent=2))
    return q


def pool_blocked(q, pool):
    ent = q["pools"].get(pool)
    if ent and ent.get("blocked"):
        return ent
    return None


def rank_models(ids, tier, allow_xhigh, excluded, usage=None, display_map=None):
    if tier == "simple":
        order = ["-low", "-medium"]
    elif tier == "normal":
        order = ["-medium", "-high"]
    else:
        order = ["-high"] + (["-xhigh"] if allow_xhigh else [])
    prefer = (os.environ.get("AGYCTL_PREFER_FAMILY") or "hydrogen").lower()
    allow_env = os.environ.get("AGYCTL_ALLOW_POOLS")
    allowed_pools = [x.strip() for x in allow_env.split(",")] if allow_env else None
    cands = []
    for mid in ids:
        pool = model_pool(mid, usage, display_map)
        if mid in excluded:
            continue
        if allowed_pools is not None and pool not in allowed_pools:
            continue
        if allowed_pools is None and not mid.lower().startswith("gemini-"):
            continue
        low = mid.lower()
        if low.endswith("-xhigh") and not allow_xhigh:
            continue
        for i, suf in enumerate(order):
            if low.endswith(suf) and not (suf == "-high" and low.endswith("-xhigh")):
                cands.append((i, 0 if prefer in low else 1, mid))
                break
    cands.sort()
    return [c[2] for c in cands]


def pick_model(args, tier="complex", allow_xhigh=False, ids=None):
    err = None
    display_map = {}
    if ids is None:
        ids, display_map, err = list_agy_models_with_names()
    if ids is None:
        return None, {"error": err}
    invalid = set(read_json(invalid_models_path(args), []) or [])
    q = load_quota(args)
    blocked = {m for m in ids if pool_blocked(q, model_pool(m, None, display_map))}
    ranked = rank_models(ids, tier, allow_xhigh, invalid | blocked, None, display_map)
    info = {"models": ids, "tier": tier, "excluded_invalid": sorted(invalid & set(ids)),
            "excluded_quota_blocked": sorted(blocked), "candidates": ranked}
    return (ranked[0] if ranked else None), info


def model_stats_path(args):
    return os.path.join(data_dir(args), "model-stats.json")


def load_model_stats(args):
    st = read_json(model_stats_path(args), {"by_model_category": {}}) or {"by_model_category": {}}
    if not isinstance(st.get("by_model_category"), dict):
        st["by_model_category"] = {}
    return st


def select_model(args):
    cfg = load_config(args)
    ids, display_map, err = list_agy_models_with_names()
    if ids is None:
        return {"ok": False, "error": err}, 6
    id_set = set(ids)
    invalid = set(read_json(invalid_models_path(args), []) or [])
    allow_xhigh = bool(cfg.get("allow_xhigh", False)) or bool(getattr(args, "allow_xhigh", False))
    complexity = getattr(args, "complexity", None) or "normal"
    failures = max(0, int(getattr(args, "failures", 0) or 0))
    category = getattr(args, "category", None) or "general"

    candidates = []
    for mid in cfg["ladder"]:
        if mid not in id_set or mid in invalid:
            continue
        low = mid.lower()
        if low.endswith("-xhigh") and not allow_xhigh:
            continue
        if low.endswith("-high") and not (complexity == "complex" or failures >= 2):
            continue
        candidates.append(mid)
    if not candidates:
        return {"ok": False, "error": "no eligible ladder candidates present in agy models"}, 6

    base_idx = {"simple": 0, "normal": 1, "complex": 2}[complexity]
    learned_from = None
    stats = load_model_stats(args).get("by_model_category", {})
    for i in range(min(base_idx, len(candidates))):
        ent = stats.get("{}::{}".format(candidates[i], category))
        if ent and ent.get("runs", 0) >= 3 and ent.get("fails", 0) == 0 and ent.get("passes", 0) >= 3:
            base_idx = i
            learned_from = candidates[i]
            break

    start_idx = min(base_idx + failures, len(candidates) - 1)
    usage = fetch_usage()
    q = load_quota(args)
    blocked_details = []
    for idx in range(start_idx, len(candidates)):
        mid = candidates[idx]
        pool = model_pool(mid, usage, display_map)
        gate = check_pool_gate(args, cfg, usage, q, pool, model=mid)
        if not gate["blocked"]:
            reasons = ["complexity=" + complexity, "failures=" + str(failures)]
            if learned_from:
                reasons.append("learned_cheaper=" + learned_from)
            if idx > start_idx:
                reasons.append("switched_pool=" + pool)
            return {
                "ok": True,
                "model": mid,
                "pool": pool,
                "reason": ", ".join(reasons),
                "start_index": start_idx,
                "candidates": candidates,
            }, 0
        blocked_details.append(gate)

    resumes = [(parse_iso(g.get("resume_after_utc")), g.get("resume_after_utc"))
               for g in blocked_details if g.get("resume_after_utc")]
    resumes = [(dt, raw) for dt, raw in resumes if dt is not None]
    earliest = min(resumes, key=lambda x: x[0])[1] if resumes else None
    return {
        "ok": False,
        "blocked": True,
        "reason": "all_candidates_blocked",
        "resume_after_utc": earliest,
        "candidates": candidates[start_idx:],
        "details": blocked_details,
    }, 8


def cmd_models(args):
    if getattr(args, "select", False):
        res, rc = select_model(args)
        if rc == 8:
            return stop_out(
                res,
                rc,
                "quota blocked until {}. Wait for reset before dispatching again (never use force).".format(
                    res.get("resume_after_utc") or "reset"
                ),
            )
        return out(res, rc)
    if not args.pick and not args.tier:
        ids, display_map, err = list_agy_models_with_names()
        if ids is None:
            return out({"ok": False, "error": err}, 1)
        return out({"ok": True, "models": ids, "pools": {m: model_pool(m, None, display_map) for m in ids}})
    picked, info = pick_model(args, args.tier or "complex", args.allow_xhigh)
    info["picked"] = picked
    info["ok"] = picked is not None
    return out(info, 0 if picked else 6)


# ------------------------------------------------------------------- quota ---

def parse_agy_stderr(text, base_time):
    low = text.lower()
    res = {"event": "none"}
    if any(p in low for p in QUOTA_PATTERNS):
        res["event"] = "quota_exhausted"
        m = RESET_RE.search(text)
        if m and any(m.groups()):
            h, mi, s = (int(x) if x else 0 for x in m.groups())
            res["reset_in_seconds"] = h * 3600 + mi * 60 + s
            res["reset_utc"] = iso(base_time + datetime.timedelta(seconds=res["reset_in_seconds"]))
        else:
            res["reset_utc"] = iso(base_time + datetime.timedelta(hours=1))
            res["reset_assumed"] = True
        for line in text.splitlines():
            if "quota" in line.lower() or "429" in line:
                res["line"] = line.strip()[:300]
                break
        return res
    m = INVALID_MODEL_RE.search(text)
    if m:
        res["event"] = "invalid_model"
        res["model"] = m.group(1)
        avail = []
        idx = low.find("available models:")
        if idx >= 0:
            for line in text[idx:].splitlines()[1:]:
                s = line.strip().lstrip("-* ").strip().rstrip(",")
                if not s:
                    if avail:
                        break
                    continue
                if re.match(r"^[a-z0-9]", s, re.I):
                    parts = re.split(r"\t+|\s{2,}", s, 1)
                    tok = parts[0].strip()
                    if re.match(r"^[a-z0-9][a-z0-9.\-_/]*$", tok, re.I) and "-" in tok:
                        avail.append(tok)
                    else:
                        avail.append(s)
        res["available"] = avail
    return res


def cmd_quota_record(args):
    model = args.model
    if args.from_run:
        path = resolve_record_path(args.from_run)
        rec = read_json(path)
        if not isinstance(rec, dict):
            return out({"ok": False, "error": "run record not found", "path": path}, 1)
        errp = rec.get("stderr_path")
        model = model or rec.get("model")
        ended = rec.get("ended_at") or rec.get("started_at")
    else:
        errp = args.stderr_file
        ended = None
    if not errp or not os.path.isfile(errp):
        return out({"ok": False, "error": "stderr file not found", "path": errp}, 1)
    with open(errp, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    base = datetime.datetime.fromtimestamp(ended if isinstance(ended, (int, float)) else os.path.getmtime(errp),
                                           datetime.timezone.utc)
    res = parse_agy_stderr(text, base)
    if res["event"] == "invalid_model" and not model:
        model = res.get("model")
    if not model:
        m = re.search(r'--model "?([^"\s]+)', text)
        model = m.group(1) if m else (os.environ.get("AGY_MCP_MODEL") or "")
    res["model"] = res.get("model") or model
    usage = fetch_usage()
    _, display_map, _ = list_agy_models_with_names()
    res["pool"] = model_pool(model, usage, display_map)
    res["ok"] = True
    if res["event"] == "quota_exhausted":
        q = load_quota(args, auto_unblock=False)
        q["pools"][res["pool"]] = {"blocked": True, "reset_utc": res["reset_utc"], "model": model,
                                   "recorded_utc": iso(now_utc()), "line": res.get("line", ""),
                                   "reset_assumed": bool(res.get("reset_assumed")),
                                   "note": "limit_only_no_billing_or_overage_action"}
        q["history"].append({"utc": iso(now_utc()), "pool": res["pool"], "event": "blocked",
                             "reset_utc": res["reset_utc"]})
        q["history"] = q["history"][-50:]
        atomic_write_text(quota_path(args), json.dumps(q, indent=2))
        if any(w in text.lower() for w in ("upgrade your subscription", "overage")):
            res["billing_note"] = "ignored subscription/overage prompt; treated as limit only"
    elif res["event"] == "invalid_model":
        inv = set(read_json(invalid_models_path(args), []) or [])
        inv.add(res["model"])
        atomic_write_text(invalid_models_path(args), json.dumps(sorted(inv), indent=2))
        ids = res.get("available") or None
        nxt, _info = pick_model(args, args.tier or "normal", False, ids=ids)
        if nxt is None and ids:
            nxt, _info = pick_model(args, args.tier or "normal", False)
        if nxt is None:
            nxt = DEFAULT_LADDER[1]
        res["next_model"] = nxt
    return out(res)


def resolve_gate_model(args):
    if getattr(args, "model", None):
        return args.model
    if os.environ.get("AGY_MCP_MODEL"):
        return os.environ["AGY_MCP_MODEL"]
    try:
        s = read_json(settings_path(args), {}) or {}
        return (s.get("env") or {}).get("AGY_MCP_MODEL")
    except Exception:
        return None


def check_pool_gate(args, cfg, usage, q, pool, model=None):
    ent = pool_blocked(q, pool)
    if ent:
        reset_raw = ent.get("reset_utc")
        reset = parse_iso(reset_raw)
        return {
            "blocked": True,
            "reason": "limit_hit",
            "pool": pool,
            "model": model,
            "resume_after_utc": reset_raw,
            "reset_utc": reset_raw,
            "resume_after_local": reset.astimezone().strftime("%Y-%m-%d %H:%M %Z") if reset else None,
            "rule": "do not dispatch; never use force=True; never change billing",
        }
    pinfo = (usage.get("pools") or {}).get(pool)
    if not pinfo or pinfo.get("status") != "known":
        return {
            "blocked": True,
            "reason": "quota_unknown",
            "pool": pool,
            "model": model,
            "resume_after_utc": None,
            "rule": "do not dispatch when quota is unknown; never use force=True",
        }
    reserve = get_pool_reserve(cfg, pool)
    w = pinfo["weekly"]["remaining_fraction"]
    h5 = pinfo["5h"]["remaining_fraction"]
    min_rem = min(w, h5)
    if min_rem <= reserve:
        failing_resets = []
        if w <= reserve and pinfo["weekly"].get("reset_time"):
            failing_resets.append(pinfo["weekly"]["reset_time"])
        if h5 <= reserve and pinfo["5h"].get("reset_time"):
            failing_resets.append(pinfo["5h"]["reset_time"])
        parsed = [(parse_iso(r), r) for r in failing_resets]
        parsed = [(dt, r) for dt, r in parsed if dt is not None]
        resume = max(parsed, key=lambda x: x[0])[1] if parsed else (failing_resets[0] if failing_resets else None)
        return {
            "blocked": True,
            "reason": "below_reserve",
            "pool": pool,
            "model": model,
            "min_remaining": min_rem,
            "reserve": reserve,
            "resume_after_utc": resume,
            "rule": "do not dispatch below reserve; never use force=True; never change billing",
        }
    return {
        "blocked": False,
        "pool": pool,
        "model": model,
        "min_remaining": min_rem,
        "reserve": reserve,
    }


def cmd_quota_gate(args):
    q = load_quota(args)
    cfg = load_config(args)
    usage = fetch_usage()
    model = resolve_gate_model(args)
    if args.pool:
        pool = args.pool
    elif model:
        _, display_map, _ = list_agy_models_with_names()
        pool = model_pool(model, usage, display_map)
    else:
        pool = "Gemini Models"
    gate = check_pool_gate(args, cfg, usage, q, pool, model=model)
    if gate["blocked"]:
        return stop_out(
            gate,
            8,
            "quota blocked until {}. Wait for reset before dispatching again (never use force).".format(
                gate.get("resume_after_utc") or "reset"
            ),
        )
    return out(gate, 0)


def cmd_usage_snapshot(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    usage = fetch_usage()
    pools_snap = {}
    for pname, pinfo in (usage.get("pools") or {}).items():
        if pinfo.get("status") == "known":
            pools_snap[pname] = {
                "weekly": pinfo["weekly"]["remaining_fraction"],
                "5h": pinfo["5h"]["remaining_fraction"],
            }
    snaps = st.setdefault("usage_snapshots", {})
    it_snaps = snaps.setdefault(str(args.iteration), {})
    it_snaps[args.label] = {
        "utc": iso(now_utc()),
        "status": usage.get("status"),
        "pools": pools_snap,
    }
    save_state(args, proj, st)
    return out({
        "ok": True,
        "iteration": args.iteration,
        "label": args.label,
        "status": usage.get("status"),
        "pools": pools_snap,
    })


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


def _has_quota_agy_error(text):
    for line in (text or "").splitlines():
        if "AGY_ERROR" in line and ("RESOURCE_EXHAUSTED" in line or "429" in line):
            return True
    return False


def _add_token_totals(target, usage):
    if not isinstance(usage, dict):
        return
    tok = target.setdefault("tokens", {
        "input_tokens": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "total_tokens": 0,
    })
    for k in ("input_tokens", "output_tokens", "thinking_tokens", "total_tokens"):
        v = usage.get(k)
        if isinstance(v, (int, float)):
            tok[k] = int(tok.get(k, 0)) + int(v)


def _record_tokens_in_project(args, proj, iteration, run_id, model_name, outcome_kind, usage, duration_seconds, category):
    st = load_state(proj)
    tbi = st.setdefault("tokens_by_iteration", {})
    it_key = str(iteration)
    entry = {
        "run_id": run_id,
        "model": model_name,
        "outcome": outcome_kind,
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "thinking_tokens": int(usage.get("thinking_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
        "duration_seconds": duration_seconds,
        "tokens_recorded_in_stats": bool(model_name),
    }
    tbi[it_key] = entry
    save_state(args, proj, st)
    if model_name:
        stats = load_model_stats(args)
        key = "{}::{}".format(model_name, category or "general")
        ent = stats["by_model_category"].setdefault(key, {
            "model": model_name,
            "category": category or "general",
            "runs": 0,
            "passes": 0,
            "fails": 0,
            "pool_consumption": {},
        })
        _add_token_totals(ent, usage)
        atomic_write_text(model_stats_path(args), json.dumps(stats, indent=2) + "\n")


def cmd_run_result(args):
    rec_path = resolve_record_path(args.from_run)
    if not os.path.isfile(rec_path):
        return out({"ok": False, "error": "run record not found", "path": rec_path}, 2)
    rec = read_json(rec_path)
    if not isinstance(rec, dict):
        return out({"ok": False, "error": "invalid run record", "path": rec_path}, 2)

    stdout_path = rec.get("stdout_path")
    stderr_path = rec.get("stderr_path")
    exit_code = rec.get("exit_code")
    stdout_text = ""
    stderr_text = ""
    if stdout_path and os.path.isfile(stdout_path):
        with open(stdout_path, "r", encoding="utf-8", errors="replace") as fh:
            stdout_text = fh.read()
    if stderr_path and os.path.isfile(stderr_path):
        with open(stderr_path, "r", encoding="utf-8", errors="replace") as fh:
            stderr_text = fh.read()

    parsed = _parse_json_stdout(stdout_text)
    if parsed is None:
        return out({
            "ok": False,
            "error": "stdout does not contain valid JSON",
            "run_id": args.from_run,
            "exit_code": exit_code,
        }, 2)

    status = parsed.get("status")
    response = parsed.get("response") if parsed.get("response") is not None else ""
    denied_actions = parsed.get("denied_actions") or []
    if not isinstance(denied_actions, list):
        denied_actions = [denied_actions]
    raw_usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
    usage = {
        "input_tokens": int(raw_usage.get("input_tokens") or 0),
        "output_tokens": int(raw_usage.get("output_tokens") or 0),
        "thinking_tokens": int(raw_usage.get("thinking_tokens") or 0),
        "total_tokens": int(raw_usage.get("total_tokens") or 0),
    }
    duration_seconds = parsed.get("duration_seconds")

    if exit_code == 3 and (_has_quota_agy_error(stderr_text) or _has_quota_agy_error(stdout_text)):
        outcome_kind = "quota"
    elif denied_actions:
        outcome_kind = "needs_permission"
    elif exit_code == 0 or (exit_code is None and status == "SUCCESS"):
        outcome_kind = "pass"
    else:
        outcome_kind = "fail"

    counts_against_learning = outcome_kind not in ("quota", "needs_permission")

    proj_cand = args.project_dir or rec.get("cwd")
    recorded = False
    if proj_cand and os.path.isfile(state_file(norm_project(proj_cand))):
        proj = norm_project(proj_cand)
        st = load_state(proj)
        it_num = args.iteration if args.iteration is not None else st.get("iteration")
        if it_num is not None:
            model_name = args.model or rec.get("model")
            _record_tokens_in_project(
                args, proj, it_num, args.from_run, model_name, outcome_kind, usage, duration_seconds, args.category
            )
            recorded = True

    return out({
        "ok": True,
        "run_id": args.from_run,
        "exit_code": exit_code,
        "status": status,
        "response": response,
        "denied_actions": denied_actions,
        "usage": usage,
        "duration_seconds": duration_seconds,
        "outcome": outcome_kind,
        "counts_against_model_learning": counts_against_learning,
        "recorded": recorded,
    })


def cmd_outcome(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    snaps = (st.get("usage_snapshots") or {}).get(str(args.iteration)) or {}
    before = (snaps.get("before") or {}).get("pools") or {}
    after = (snaps.get("after") or {}).get("pools") or {}
    deltas = {}
    for pname in sorted(set(before) & set(after)):
        dw = round(max(0.0, before[pname]["weekly"] - after[pname]["weekly"]), 6)
        d5 = round(max(0.0, before[pname]["5h"] - after[pname]["5h"]), 6)
        deltas[pname] = {"weekly": dw, "5h": d5}

    stats = load_model_stats(args)
    key = "{}::{}".format(args.model, args.category)
    ent = stats["by_model_category"].setdefault(key, {
        "model": args.model,
        "category": args.category,
        "runs": 0,
        "passes": 0,
        "fails": 0,
        "pool_consumption": {},
    })
    counts_for_learning = args.result not in ("quota", "needs_permission")
    if counts_for_learning:
        ent["runs"] += 1
        if args.result == "pass":
            ent["passes"] += 1
        else:
            ent["fails"] += 1
    else:
        ent[args.result + "_events"] = ent.get(args.result + "_events", 0) + 1

    tok_arg = {}
    for k in ("input_tokens", "output_tokens", "thinking_tokens", "total_tokens"):
        val = getattr(args, k, None)
        if val is not None:
            tok_arg[k] = val
    tbi_ent = (st.get("tokens_by_iteration") or {}).get(str(args.iteration))
    if tok_arg:
        _add_token_totals(ent, tok_arg)
        tbi = st.setdefault("tokens_by_iteration", {})
        cur_tbi = tbi.setdefault(str(args.iteration), {"model": args.model, "outcome": args.result})
        cur_tbi.update(tok_arg)
        cur_tbi["tokens_recorded_in_stats"] = True
        save_state(args, proj, st)
    elif isinstance(tbi_ent, dict) and not tbi_ent.get("tokens_recorded_in_stats"):
        _add_token_totals(ent, tbi_ent)
        tbi_ent["tokens_recorded_in_stats"] = True
        save_state(args, proj, st)

    for pname, d in deltas.items():
        pc = ent["pool_consumption"].setdefault(pname, {
            "weekly_total": 0.0,
            "5h_total": 0.0,
            "weekly_mean": 0.0,
            "5h_mean": 0.0,
        })
        pc["weekly_total"] = round(pc["weekly_total"] + d["weekly"], 6)
        pc["5h_total"] = round(pc["5h_total"] + d["5h"], 6)
        denom = max(1, ent["runs"])
        pc["weekly_mean"] = round(pc["weekly_total"] / denom, 6)
        pc["5h_mean"] = round(pc["5h_total"] / denom, 6)
    atomic_write_text(model_stats_path(args), json.dumps(stats, indent=2) + "\n")

    delta_str = ", ".join(
        "{}(5h:{:.4f}, w:{:.4f})".format(p, d["5h"], d["weekly"]) for p, d in sorted(deltas.items())
    ) or "no_usage_delta"
    append_md(proj, "HISTORY.md", "- {} iteration {}: outcome {} model={} category={} delta=[{}]".format(
        iso(now_utc()), args.iteration, args.result, args.model, args.category, delta_str))
    return out({
        "ok": True,
        "iteration": args.iteration,
        "model": args.model,
        "category": args.category,
        "result": args.result,
        "counts_against_model_learning": counts_for_learning,
        "deltas": deltas,
        "tokens": (st.get("tokens_by_iteration") or {}).get(str(args.iteration)),
        "stats": ent,
    })


# ------------------------------------------------------------ setup/doctor ---

def load_settings_for_edit(path):
    if not os.path.isfile(path):
        return {}, False, None
    with open(path, "r", encoding="utf-8-sig") as fh:
        raw = fh.read()
    if not raw.strip():
        return {}, True, None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return None, True, "invalid JSON in {}: {}".format(path, exc)
    if not isinstance(data, dict):
        return None, True, "settings root is not a JSON object"
    if "env" in data and not isinstance(data["env"], dict):
        return None, True, "settings 'env' is not a JSON object"
    return data, True, None


def manifest_path(args):
    return os.path.join(data_dir(args), "setup-manifest.json")


def desired_env(args, current_env):
    env = dict(STATIC_ENV)
    env["AGY_BIN"] = guard_dst(args)
    model_note = None
    picked, info = pick_model(args, "normal")
    if picked:
        env["AGY_MCP_MODEL"] = picked
    elif current_env.get("AGY_MCP_MODEL"):
        model_note = "agy models unavailable; keeping existing AGY_MCP_MODEL"
    else:
        env["AGY_MCP_MODEL"] = DEFAULT_LADDER[1]
        model_note = "agy models unavailable; defaulting AGY_MCP_MODEL to {} ({})".format(
            DEFAULT_LADDER[1], info.get("error")
        )
    return env, model_note


def _normalize_reg_map(raw_map):
    out_map = {}
    if not isinstance(raw_map, dict):
        return out_map
    for k, v in raw_map.items():
        if k not in MANAGED_ENV_KEYS:
            continue
        if isinstance(v, dict):
            val = v.get("value")
            rtype = v.get("type") or "REG_SZ"
            if val is not None:
                out_map[k] = {"value": str(val), "type": "REG_EXPAND_SZ" if rtype == "REG_EXPAND_SZ" else "REG_SZ"}
        elif v is not None:
            out_map[k] = {"value": str(v), "type": "REG_SZ"}
    return out_map


def read_registry_env():
    fake = os.environ.get("AGYCTL_FAKE_REG_JSON", "").strip()
    if fake:
        if os.path.isfile(fake):
            data = read_json(fake, {}) or {}
        else:
            data = json.loads(fake)
        return {
            "hkcu": _normalize_reg_map(data.get("hkcu") or {}),
            "hklm": _normalize_reg_map(data.get("hklm") or {}),
        }
    res = {"hkcu": {}, "hklm": {}}
    if winreg is None:
        return res
    for hive_name, root, subkey in (
        ("hkcu", winreg.HKEY_CURRENT_USER, HKCU_ENV_SUBKEY),
        ("hklm", winreg.HKEY_LOCAL_MACHINE, HKLM_ENV_SUBKEY),
    ):
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as kh:
                for k in MANAGED_ENV_KEYS:
                    try:
                        val, rtype = winreg.QueryValueEx(kh, k)
                        tstr = "REG_EXPAND_SZ" if rtype == winreg.REG_EXPAND_SZ else "REG_SZ"
                        res[hive_name][k] = {"value": str(val), "type": tstr}
                    except FileNotFoundError:
                        continue
                    except OSError:
                        continue
        except OSError:
            continue
    return res


def _write_hkcu_env(updates, deletes=()):
    fake = os.environ.get("AGYCTL_FAKE_REG_JSON", "").strip()
    if fake:
        if os.path.isfile(fake):
            data = read_json(fake, {}) or {}
            hkcu = data.setdefault("hkcu", {})
            for k, (val, tstr) in updates.items():
                hkcu[k] = {"value": str(val), "type": "REG_EXPAND_SZ" if tstr == "REG_EXPAND_SZ" else "REG_SZ"}
            for k in deletes:
                hkcu.pop(k, None)
            atomic_write_text(fake, json.dumps(data, indent=2))
        return
    if winreg is None:
        raise RuntimeError("winreg is unavailable on this platform")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_ENV_SUBKEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ) as kh:
        for k, (val, tstr) in updates.items():
            rtype = winreg.REG_EXPAND_SZ if tstr == "REG_EXPAND_SZ" else winreg.REG_SZ
            winreg.SetValueEx(kh, k, 0, rtype, str(val))
        for k in deletes:
            try:
                winreg.DeleteValue(kh, k)
            except FileNotFoundError:
                pass
    try:
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    except Exception:
        pass


def _env_value_matches(key, actual, desired):
    if actual is None or desired is None:
        return True
    if key in NUMERIC_TIMEOUT_KEYS:
        try:
            return int(str(actual).strip()) >= int(str(desired).strip())
        except (ValueError, TypeError):
            return False
    if key == "AGY_BIN":
        a = os.path.expandvars(str(actual).strip())
        d = os.path.expandvars(str(desired).strip())
        if not a or not d:
            return False
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(d))
    return str(actual) == str(desired)


def _desired_managed_env(args, settings_env):
    env = dict(STATIC_ENV)
    env["AGY_BIN"] = guard_dst(args)
    env["AGY_MCP_MODEL"] = (settings_env or {}).get("AGY_MCP_MODEL") or DEFAULT_LADDER[1]
    return env


def cmd_set_user_env(args):
    sp = settings_path(args)
    data, _existed, err = load_settings_for_edit(sp)
    if err:
        return out({"ok": False, "error": err}, 2)
    settings_env = (data or {}).get("env") or {}
    desired = _desired_managed_env(args, settings_env)
    hkcu = read_registry_env()["hkcu"]
    changes = {}
    for k in MANAGED_ENV_KEYS:
        if k in hkcu and not _env_value_matches(k, hkcu[k]["value"], desired[k]):
            changes[k] = {
                "from": redact_home(hkcu[k]["value"]),
                "to": redact_home(desired[k]),
                "type": hkcu[k]["type"],
            }
    if not args.yes:
        return out({"ok": True, "yes": False, "status": "planned", "changes": changes})
    if not changes:
        return out({"ok": True, "yes": True, "status": "no_changes", "changes": {}})
    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    hkcu_man = man.setdefault("hkcu_env", {})
    updates = {}
    for k in changes:
        cur_entry = hkcu[k]
        if k not in hkcu_man:
            hkcu_man[k] = {
                "previous_present": True,
                "previous": cur_entry["value"],
                "previous_type": cur_entry["type"],
                "set": desired[k],
                "set_type": cur_entry["type"],
            }
        else:
            hkcu_man[k]["set"] = desired[k]
            hkcu_man[k]["set_type"] = cur_entry["type"]
        updates[k] = (desired[k], cur_entry["type"])
    _write_hkcu_env(updates)
    atomic_write_text(mp, json.dumps(man, indent=2))
    return out({"ok": True, "yes": True, "status": "applied", "changes": changes, "restart_required": True})


def cmd_pending_req(args):
    proj = os.path.abspath(args.project_dir)
    pkey = os.path.normcase(proj)
    pr_path = os.path.join(data_dir(args), "pending-requirements.json")
    data = read_json(pr_path, {}) or {}
    if args.clear:
        existed = pkey in data
        data.pop(pkey, None)
        if data:
            atomic_write_text(pr_path, json.dumps(data, indent=2))
        elif os.path.isfile(pr_path):
            os.unlink(pr_path)
        return out({"ok": True, "cleared": existed, "project_dir": proj})
    if args.requirements is not None or args.budget is not None:
        entry = data.get(pkey) or {"project_dir": proj}
        if args.requirements is not None:
            entry["requirements"] = args.requirements
        if args.budget is not None:
            entry["budget"] = args.budget
        entry["saved_at"] = iso(now_utc())
        data[pkey] = entry
        atomic_write_text(pr_path, json.dumps(data, indent=2))
        return out({"ok": True, "saved": True, "entry": entry})
    entry = data.get(pkey)
    return out({"ok": True, "found": entry is not None, "entry": entry})


def _find_csc():
    override = os.environ.get("AGYCTL_CSC")
    if override is not None:
        o = override.strip()
        if not o:
            return None
        return [sys.executable, o] if o.lower().endswith(".py") else ([o] if os.path.isfile(o) else None)
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    csc = os.path.join(windir, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")
    return [csc] if os.path.isfile(csc) else None


def _expected_guard_sha256():
    if not os.path.isfile(GUARD_SHA):
        return None
    with open(GUARD_SHA, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s:
                return s.split()[0].lower()
    return None


def _install_guard(tmp):
    csc = _find_csc()
    build_error = None
    if csc and os.path.isfile(GUARD_CS):
        cmd = csc + ["/nologo", "/optimize+", "/target:exe", "/out:" + tmp, GUARD_CS]
        rc, so, se = run_cmd(cmd, timeout=120)
        if rc == 0 and os.path.isfile(tmp):
            return "compiled_from_source", None
        build_error = (se or so or "csc exited {}".format(rc)).strip()
        if os.path.isfile(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    expected = _expected_guard_sha256()
    if not expected:
        return None, "missing guard/agy-guard.exe.sha256; cannot verify prebuilt agy-guard.exe"
    if not os.path.isfile(GUARD_SRC):
        return None, "missing prebuilt tools/agy-guard.exe"
    actual = (file_sha256(GUARD_SRC) or "").lower()
    if actual != expected:
        return None, (
            "refusing prebuilt agy-guard.exe: SHA-256 mismatch (expected {}, got {})"
            .format(expected, actual)
        )
    shutil.copyfile(GUARD_SRC, tmp)
    return "prebuilt_fallback", build_error


def _guard_matches_installed(args, gdst):
    if not os.path.isfile(gdst):
        return False
    dst_sha = file_sha256(gdst)
    if not dst_sha:
        return False
    if dst_sha == file_sha256(GUARD_SRC):
        return True
    man = read_json(manifest_path(args), {}) or {}
    guard_rec = man.get("guard") if isinstance(man.get("guard"), dict) else {}
    return (
        guard_rec.get("installed_sha256") == dst_sha
        and guard_rec.get("source_sha256") == file_sha256(GUARD_CS)
    )


def cmd_setup(args):
    sp = settings_path(args)
    data, existed, err = load_settings_for_edit(sp)
    if err:
        return out({"ok": False, "error": err, "written": False}, 2)
    cur_env = dict(data.get("env") or {})
    want, model_note = desired_env(args, cur_env)
    changes = {k: {"from": cur_env.get(k), "to": v} for k, v in want.items() if cur_env.get(k) != v}

    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    gdst = guard_dst(args)
    cs_sha = file_sha256(GUARD_CS)
    guard_change = not _guard_matches_installed(args, gdst)
    result = {"ok": True, "dry_run": bool(args.dry_run), "settings": sp, "data_dir": data_dir(args),
              "env_changes": changes, "guard_copy_needed": guard_change, "model_note": model_note,
              "changed": bool(changes) or guard_change}
    if args.dry_run or not result["changed"]:
        return out(result)

    if guard_change:
        os.makedirs(os.path.dirname(gdst), exist_ok=True)
        tmp = gdst + ".new"
        guard_method, build_note = _install_guard(tmp)
        if guard_method is None:
            return out({"ok": False, "error": build_note}, 1)
        try:
            os.replace(tmp, gdst)
        except OSError as exc:
            if os.path.isfile(tmp):
                os.unlink(tmp)
            return out({"ok": False, "error": "cannot replace guard (in use?): {}".format(exc)}, 1)
        man["guard"] = {
            "method": guard_method,
            "source_sha256": cs_sha,
            "installed_sha256": file_sha256(gdst),
            "path": gdst,
        }
        if build_note:
            man["guard"]["build_fallback_reason"] = build_note
        result["guard_method"] = guard_method
    if changes:
        ent = man.setdefault(os.path.normcase(sp), {"settings": sp, "file_created": not existed, "keys": {}})
        for k, v in want.items():
            if k not in ent["keys"]:
                ent["keys"][k] = {"previous_present": k in cur_env, "previous": cur_env.get(k), "set": v}
            else:
                ent["keys"][k]["set"] = v
        if existed:
            bdir = os.path.join(data_dir(args), "backups")
            os.makedirs(bdir, exist_ok=True)
            bpath = os.path.join(bdir, "settings-{}.json".format(now_utc().strftime("%Y%m%dT%H%M%S%fZ")))
            shutil.copyfile(sp, bpath)
            result["backup"] = bpath
        data.setdefault("env", {})
        data["env"].update(want)
        atomic_write_text(sp, json.dumps(data, indent=2) + "\n")
    if guard_change or changes:
        atomic_write_text(mp, json.dumps(man, indent=2))
        _update_session_timing(args, setup_utc=iso(now_utc()))
    result["restart_required"] = bool(changes)
    return out(result)


def _candidate_data_dirs(args, sp):
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    raw = [
        os.environ.get("AGYCTL_DATA_DIR"),
        getattr(args, "data_dir", None),
        os.environ.get("CLAUDE_PLUGIN_DATA"),
    ]
    for cfg_dir in (os.path.dirname(sp), os.path.join(home, ".claude")):
        if cfg_dir:
            raw.extend(sorted(glob.glob(os.path.join(cfg_dir, "plugins", "data", "antigravity-dev-*"))))
    raw.append(os.path.join(home, ".antigravity-dev"))
    seen = set()
    cands = []
    for item in raw:
        if item and str(item).strip():
            full = os.path.abspath(str(item).strip())
            key = os.path.normcase(full)
            if key not in seen:
                seen.add(key)
                cands.append(full)
    return cands


def cmd_uninstall(args):
    sp = settings_path(args)
    sp_key = os.path.normcase(sp)
    active_data = data_dir(args)
    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    ent = man.get(sp_key)
    if not ent and "hkcu_env" not in man:
        for cand in _candidate_data_dirs(args, sp):
            cand_mp = os.path.join(cand, "setup-manifest.json")
            cand_man = read_json(cand_mp, {}) or {}
            if sp_key in cand_man or "hkcu_env" in cand_man:
                active_data = cand
                mp = cand_mp
                man = cand_man
                ent = man.get(sp_key)
                break
    res = {"ok": True, "dry_run": bool(args.dry_run), "settings": sp, "manifest_data_dir": active_data,
           "restored": {}, "left_unchanged": {}, "hkcu_restored": {}, "hkcu_left_unchanged": {}}
    if ent:
        data, existed, err = load_settings_for_edit(sp)
        if err:
            return out({"ok": False, "error": err, "written": False}, 2)
        env = data.setdefault("env", {})
        for k, info in ent["keys"].items():
            if env.get(k) == info["set"]:
                if info["previous_present"]:
                    env[k] = info["previous"]
                else:
                    env.pop(k, None)
                res["restored"][k] = info["previous"] if info["previous_present"] else "<removed>"
            else:
                res["left_unchanged"][k] = "value changed since setup; not touched"
        if not env:
            data.pop("env", None)
        remove_file = ent.get("file_created") and not data
        if not args.dry_run:
            if existed:
                bdir = os.path.join(active_data, "backups")
                os.makedirs(bdir, exist_ok=True)
                bpath = os.path.join(bdir, "settings-pre-uninstall-{}.json".format(now_utc().strftime("%Y%m%dT%H%M%S%fZ")))
                shutil.copyfile(sp, bpath)
                res["backup"] = bpath
            if remove_file:
                os.unlink(sp)
                res["settings_file_removed"] = True
            elif existed:
                atomic_write_text(sp, json.dumps(data, indent=2) + "\n")
            del man[sp_key]
            if man:
                atomic_write_text(mp, json.dumps(man, indent=2))
            elif os.path.isfile(mp):
                os.unlink(mp)
    elif "hkcu_env" not in man:
        res["note"] = "no setup manifest for this settings file; nothing to restore"
    hkcu_ent = man.get("hkcu_env")
    if isinstance(hkcu_ent, dict) and hkcu_ent:
        cur_hkcu = read_registry_env()["hkcu"]
        updates = {}
        deletes = []
        for k, info in hkcu_ent.items():
            cur_val = cur_hkcu.get(k, {}).get("value")
            if cur_val == info.get("set"):
                if info.get("previous_present"):
                    updates[k] = (info["previous"], info.get("previous_type", "REG_SZ"))
                    res["hkcu_restored"][k] = redact_home(info["previous"])
                else:
                    deletes.append(k)
                    res["hkcu_restored"][k] = "<removed>"
            else:
                res["hkcu_left_unchanged"][k] = "value changed since set-user-env; not touched"
        if not args.dry_run:
            if updates or deletes:
                _write_hkcu_env(updates, deletes)
            del man["hkcu_env"]
            if man:
                atomic_write_text(mp, json.dumps(man, indent=2))
            elif os.path.isfile(mp):
                os.unlink(mp)
    gdst = os.path.join(active_data, "bin", "agy-guard.exe")
    remaining = {k: v for k, v in man.items() if k != "guard"}
    if not args.dry_run and not remaining:
        if os.path.isfile(gdst):
            try:
                os.unlink(gdst)
                res["guard_removed"] = gdst
                try:
                    os.rmdir(os.path.dirname(gdst))
                except OSError:
                    pass
            except OSError as exc:
                res["guard_remove_error"] = str(exc)
        if "guard" in man:
            del man["guard"]
            if os.path.isfile(mp):
                os.unlink(mp)
    return out(res)


def which_tool(name):
    env = {"python": "AGYCTL_PYTHON", "uv": "AGYCTL_UV", "git": "AGYCTL_GIT", "agy": "AGYCTL_AGY"}[name]
    if os.environ.get(env, None) == "":
        return None
    if name == "python":
        return sys.executable
    c = tool_cmd(env, name)
    return c[-1] if c else None


def plugin_installed(args, plugin_id):
    cfg = os.path.dirname(settings_path(args))
    data = read_json(os.path.join(cfg, "plugins", "installed_plugins.json"), {}) or {}
    plugins = data.get("plugins", data)
    return isinstance(plugins, dict) and plugin_id in plugins


def doctor_report(args, fast):
    checks = {}
    for name in ("python", "uv", "git", "agy"):
        checks[name] = {"found": which_tool(name)}
    if not fast and checks["agy"]["found"]:
        cmd = tool_cmd("AGYCTL_AGY", "agy")
        rc, so, se = run_cmd(cmd + ["--version"], timeout=30)
        checks["agy"]["version"] = so.strip()[:60] if rc == 0 else None
        ids, err = list_agy_models()
        checks["agy"]["models_ok"] = ids is not None and len(ids) > 0
        checks["agy"]["models_error"] = err
    sp = settings_path(args)
    data, existed, err = load_settings_for_edit(sp)
    env = (data or {}).get("env") or {}
    gdst = guard_dst(args)
    checks["settings"] = {"path": sp, "exists": existed, "valid": err is None, "error": err,
                          "managed_keys_present": {k: k in env for k in MANAGED_ENV_KEYS},
                          "agy_bin_is_guard": os.path.normcase(env.get("AGY_BIN", "")) == os.path.normcase(gdst)}
    checks["guard"] = {"source": os.path.isfile(GUARD_SRC), "cs_source": os.path.isfile(GUARD_CS),
                       "installed": os.path.isfile(gdst),
                       "up_to_date": _guard_matches_installed(args, gdst)}
    checks["session"] = {"AGY_BIN_active": os.path.normcase(os.environ.get("AGY_BIN", "")) == os.path.normcase(gdst)}
    ekm = (data or {}).get("extraKnownMarketplaces")
    has_dep_mp = isinstance(ekm, dict) and (
        "agent-delegation-mcp" in ekm or any("agent-delegation-mcp" in json.dumps(v) for v in ekm.values())
    )
    checks["dependency_marketplace_present"] = has_dep_mp
    checks["agent_delegation_installed"] = plugin_installed(args, "agent-delegation@agent-delegation-mcp")
    return checks


def cmd_doctor(args):
    c = doctor_report(args, args.fast)
    problems = []
    for t in ("python", "uv", "git", "agy"):
        if not c[t]["found"]:
            problems.append("missing:" + t)
    if not c["settings"]["valid"]:
        problems.append("settings_invalid")
    if not c["guard"]["up_to_date"] or not c["settings"]["agy_bin_is_guard"]:
        problems.append("setup_needed")
    if c["agy"].get("models_ok") is False:
        problems.append("agy_models_failed")
    if not c["session"]["AGY_BIN_active"]:
        problems.append("session_env_inactive")
    return out({"ok": not problems, "problems": problems, "checks": c}, 0 if not problems else 1)


def cmd_ensure(args):
    c = doctor_report(args, False)
    actions = []
    details = {}
    missing = [t for t in ("uv", "git", "agy") if not c[t]["found"]]
    if missing:
        actions.append("consent_install_deps")
        details["missing"] = missing
        details["consent_note"] = ("install-deps --yes runs winget install with "
                                   "--accept-package-agreements --accept-source-agreements")
    elif c["agy"].get("models_ok") is False:
        actions.append("agy_login")
        details["agy_error"] = c["agy"].get("models_error")
    if not c["settings"]["valid"]:
        return out({"ok": False, "actions": ["fix_settings_json"], "error": c["settings"]["error"]}, 2)
    setup_needed = not (c["guard"]["up_to_date"] and c["settings"]["agy_bin_is_guard"]
                        and all(c["settings"]["managed_keys_present"][k] for k in STATIC_ENV))
    if setup_needed and not getattr(args, "no_setup", False):
        buf = io.StringIO()
        old = sys.stdout
        sys.stdout = buf
        try:
            ns = argparse.Namespace(**vars(args))
            ns.dry_run = True
            rc = cmd_setup(ns)
        finally:
            sys.stdout = old
        plan = json.loads(buf.getvalue())
        if rc != 0:
            return out({"ok": False, "actions": ["setup_failed"], "details": {"setup": plan}}, rc)
        redacted_changes = {
            k: {"from": redact_home(v.get("from")), "to": redact_home(v.get("to"))}
            for k, v in (plan.get("env_changes") or {}).items()
        }
        actions.append("consent_setup")
        details["consent_setup"] = {
            "settings": redact_home(plan.get("settings")),
            "env_changes": redacted_changes,
            "guard_copy_needed": bool(plan.get("guard_copy_needed")),
        }
    if not c["dependency_marketplace_present"]:
        actions.append("consent_add_dependency_marketplace")
        details["dependency_marketplace"] = (
            "settings extraKnownMarketplaces has no entry for agent-delegation-mcp; "
            "run add-dependency-marketplace --yes"
        )
    if not c["agent_delegation_installed"]:
        details["agent_delegation"] = "not found in installed_plugins.json of this config dir"

    sp_data, _existed, _err = load_settings_for_edit(settings_path(args))
    settings_env = (sp_data or {}).get("env") or {}
    desired = _desired_managed_env(args, settings_env)
    reg = read_registry_env()
    hklm_conflicts = []
    hkcu_conflicts = []
    parent_conflicts = []
    flagged_keys = set()
    for k in MANAGED_ENV_KEYS:
        dval = desired.get(k)
        if k in reg["hklm"] and not _env_value_matches(k, reg["hklm"][k]["value"], dval):
            hklm_conflicts.append({
                "key": k,
                "current": redact_home(reg["hklm"][k]["value"]),
                "new": redact_home(dval),
            })
            flagged_keys.add(k)
        if k in reg["hkcu"] and not _env_value_matches(k, reg["hkcu"][k]["value"], dval):
            hkcu_conflicts.append({
                "key": k,
                "current": redact_home(reg["hkcu"][k]["value"]),
                "new": redact_home(dval),
            })
            flagged_keys.add(k)
    for k in MANAGED_ENV_KEYS:
        if k in flagged_keys:
            continue
        if k in os.environ and not _env_value_matches(k, os.environ.get(k), desired.get(k)):
            parent_conflicts.append({
                "key": k,
                "current": redact_home(os.environ.get(k)),
                "new": redact_home(desired.get(k)),
            })
    if hklm_conflicts:
        actions.append("blocked_machine_env")
        details["blocked_machine_env"] = hklm_conflicts
        details["blocked_machine_env_note"] = (
            "Managed environment variable(s) are set in the machine environment (HKLM) and override "
            "settings.json. An administrator must change or remove them in System Environment Variables."
        )
    if hkcu_conflicts:
        actions.append("consent_update_user_env")
        details["consent_update_user_env"] = hkcu_conflicts
    if parent_conflicts:
        actions.append("env_override_parent")
        details["env_override_parent"] = parent_conflicts
        details["env_override_parent_note"] = (
            "Inherited environment variable(s) override settings.json. "
            "Please start Claude Code from a new terminal window."
        )

    env_blocked = bool(hklm_conflicts or hkcu_conflicts or parent_conflicts)
    lr_path = os.path.join(data_dir(args), "last-restart.json")
    timing = read_json(session_timing_path(args), {}) or {}
    setup_ts = parse_iso_utc(timing.get("setup_utc"))
    session_start_ts = parse_iso_utc(timing.get("session_start_utc"))
    if os.path.isfile(lr_path) and session_start_ts is not None:
        _lr_data = read_json(lr_path)
        _lr_ts = parse_iso_utc(_lr_data.get("recorded_at")) if isinstance(_lr_data, dict) else None
        if _lr_ts is not None and session_start_ts > _lr_ts:
            try:
                os.unlink(lr_path)
            except OSError:
                pass
    setup_in_this_session = (
        setup_ts is not None
        and session_start_ts is not None
        and setup_ts > session_start_ts
    )
    has_managed_keys = bool(c["settings"]["agy_bin_is_guard"] or any(c["settings"]["managed_keys_present"].values()))
    stale_mcp, mcp_age_status = find_stale_mcp_servers(
        args, sp=settings_path(args), has_managed_keys=has_managed_keys, return_status=True
    )
    details["mcp_age_check"] = mcp_age_status
    restart_reason = None
    if not missing and not setup_needed and not env_blocked:
        if stale_mcp:
            restart_reason = "MCP server started before setup"
            details["stale_mcp_servers"] = stale_mcp
        elif setup_in_this_session or not c["session"]["AGY_BIN_active"]:
            restart_reason = (
                "Claude Code must restart once so PATH changes and the new settings.json env keys "
                "(including AGY_BIN) take effect. After restarting, run: /antigravity-dev:antigravity-dev resume"
            )
    if restart_reason:
        reason = restart_reason
        env_snap = {
            "environ": {k: os.environ.get(k) for k in MANAGED_ENV_KEYS},
            "settings": {k: settings_env.get(k) for k in MANAGED_ENV_KEYS},
            "hkcu": {k: reg["hkcu"].get(k) for k in MANAGED_ENV_KEYS},
            "hklm": {k: reg["hklm"].get(k) for k in MANAGED_ENV_KEYS},
        }
        snap_hash = hashlib.sha256(json.dumps(env_snap, sort_keys=True).encode("utf-8")).hexdigest()
        prev_lr = read_json(lr_path)
        cross_session_mcp_only = (
            reason == "MCP server started before setup"
            and session_start_ts is not None
            and setup_ts is not None
            and session_start_ts > setup_ts
        )
        if prev_lr and prev_lr.get("reason") == reason and prev_lr.get("env_snapshot_hash") == snap_hash and not cross_session_mcp_only:
            diffs = []
            for k in MANAGED_ENV_KEYS:
                dval = desired.get(k)
                sources = {}
                if k in os.environ and not _env_value_matches(k, os.environ.get(k), dval):
                    sources["process_env"] = redact_home(os.environ.get(k))
                elif k not in os.environ:
                    sources["process_env"] = "<unset>"
                if k in reg["hkcu"] and not _env_value_matches(k, reg["hkcu"][k]["value"], dval):
                    sources["HKCU"] = redact_home(reg["hkcu"][k]["value"])
                if k in reg["hklm"] and not _env_value_matches(k, reg["hklm"][k]["value"], dval):
                    sources["HKLM"] = redact_home(reg["hklm"][k]["value"])
                if k in settings_env and not _env_value_matches(k, settings_env.get(k), dval):
                    sources["settings_json"] = redact_home(settings_env.get(k))
                if sources:
                    diffs.append({"key": k, "expected": redact_home(dval), "sources": sources})
            actions.append("restart_loop")
            details["restart_loop"] = diffs
        else:
            actions.append("restart_claude")
            details["restart_reason"] = reason
            os.makedirs(data_dir(args), exist_ok=True)
            atomic_write_text(
                lr_path,
                json.dumps({"reason": reason, "env_snapshot_hash": snap_hash, "recorded_at": iso(now_utc())}, indent=2),
            )
    if not actions:
        actions = ["none"]
        if os.path.isfile(lr_path):
            try:
                os.unlink(lr_path)
            except OSError:
                pass
    return out({"ok": actions == ["none"], "actions": actions, "details": details})


def cmd_add_dependency_marketplace(args):
    claude_cmd = tool_cmd("AGYCTL_CLAUDE", "claude")
    sub_args = ["plugin", "marketplace", "add", "artcar12/agent-delegation-mcp"]
    if not args.yes:
        return out({
            "ok": True,
            "yes": False,
            "status": "planned",
            "command": (claude_cmd or ["claude"]) + sub_args,
        })
    if not claude_cmd:
        return out({"ok": False, "error": "claude not found"}, 1)
    rc, so, se = run_cmd(claude_cmd + sub_args, timeout=120)
    return out({
        "ok": rc == 0,
        "yes": True,
        "rc": rc,
        "command": claude_cmd + sub_args,
        "stdout": so.strip(),
        "stderr": se.strip(),
    }, 0 if rc == 0 else 1)


def cmd_install_deps(args):
    plan = []
    for tool, wid, publisher, _det in WINGET_PACKAGES:
        if args.only and tool not in args.only.split(","):
            continue
        if which_tool(tool):
            continue
        plan.append({"tool": tool, "winget_id": wid, "expected_publisher": publisher})
    winget = tool_cmd("AGYCTL_WINGET", "winget")
    res = {"plan": plan, "yes": bool(args.yes), "results": []}
    if not plan:
        res["ok"] = True
        res["note"] = "nothing to install"
        return out(res)
    if not winget:
        res["ok"] = False
        res["error"] = "winget not found"
        return out(res, 1)
    ok = True
    for item in plan:
        rc, so, se = run_cmd(winget + ["show", "--id", item["winget_id"], "--exact", "--source", "winget",
                                       "--disable-interactivity"], timeout=120)
        pub = None
        for line in so.splitlines():
            if line.strip().lower().startswith("publisher:"):
                pub = line.split(":", 1)[1].strip()
                break
        item["publisher"] = pub
        item["publisher_ok"] = bool(pub) and item["expected_publisher"].lower() in pub.lower()
        if not item["publisher_ok"]:
            item["status"] = "refused_publisher_mismatch"
            ok = False
            continue
        if not args.yes:
            item["status"] = "planned"
            continue
        rc, so, se = run_cmd(winget + ["install", "--id", item["winget_id"], "--exact", "--source", "winget",
                                       "--silent", "--disable-interactivity",
                                       "--accept-package-agreements", "--accept-source-agreements"], timeout=1800)
        item["status"] = "installed" if rc == 0 else "failed"
        item["rc"] = rc
        item["tail"] = (so + se).strip().splitlines()[-5:]
        ok = ok and rc == 0
    res["ok"] = ok
    if args.yes and ok:
        resolved = {}
        for item in plan:
            p = which_tool(item["tool"])
            if p:
                resolved[item["tool"]] = p
        res["resolved"] = resolved
        res["next"] = "run setup/ensure, then restart Claude Code once"
    return out(res, 0 if ok else 1)


LOGIN_STEPS = (
    "A new window opens running agy. Sign in with your Google account in the browser it opens, "
    "close the window, then type: continue"
)


def cmd_login(args):
    cmd = tool_cmd("AGYCTL_AGY", "agy")
    if not cmd:
        return out({"ok": False, "error": "agy not found; run install-deps first"}, 1)
    print(LOGIN_STEPS, file=sys.stderr)
    res = {"command": cmd, "steps": LOGIN_STEPS,
           "note": ("agy 1.5.27 has no login subcommand (see `agy --help`); starting agy "
                    "interactively in a new console shows its sign-in. Close that window after "
                    "signing in, then run ensure again.")}
    if args.dry_run:
        res["dry_run"] = True
        return out(res)
    CREATE_NEW_CONSOLE = 0x00000010
    subprocess.Popen(cmd, creationflags=CREATE_NEW_CONSOLE, cwd=os.path.expanduser("~"),
                     close_fds=True)
    res["started"] = True
    return out(res)


# ------------------------------------------------------------------ detect ---

def git_config_problems(proj):
    cfgp = os.path.join(proj, ".git", "config")
    if os.path.isfile(os.path.join(proj, ".git")):
        return ["worktree/gitfile .git (config not inspected)"]
    bad = []
    if os.path.isfile(cfgp):
        with open(cfgp, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                low = line.strip().lower()
                if low.startswith(("#", ";")):
                    continue
                for key in DANGEROUS_GIT_KEYS:
                    if re.match(r"^\[?\s*" + key + r"\b", low) or re.search(r"\b" + key + r"\s*=", low):
                        bad.append(line.strip()[:120])
                        break
    return bad


def git(proj, *a, timeout=60):
    return run_cmd(["git"] + GIT_SAFE + ["-C", proj] + list(a), timeout=timeout)


def git_info(proj):
    info = {"is_repo": os.path.exists(os.path.join(proj, ".git"))}
    if not info["is_repo"]:
        return info
    bad = git_config_problems(proj)
    info["config_problems"] = bad
    if bad:
        info["git_commands_skipped"] = True
        return info
    rc, so, _ = git(proj, "rev-parse", "--abbrev-ref", "HEAD")
    info["branch"] = so.strip() if rc == 0 else None
    rc, so, _ = git(proj, "rev-parse", "HEAD")
    info["head"] = so.strip() if rc == 0 else None
    rc, so, _ = git(proj, "status", "--porcelain")
    info["dirty_files"] = len([l for l in so.splitlines() if l.strip()]) if rc == 0 else None
    rc, so, _ = git(proj, "remote", "-v")
    info["remotes"] = sorted({redact_url(l.split()[1]) for l in so.splitlines() if len(l.split()) >= 2})
    return info


def detect_stack(proj):
    found = []
    names = set(os.listdir(proj)) if os.path.isdir(proj) else set()

    def add(stack, build, test, marker):
        found.append({"stack": stack, "build": build, "test": test, "marker": marker})

    if "package.json" in names:
        try:
            pkg = read_json(os.path.join(proj, "package.json"), {}) or {}
        except Exception:
            pkg = {}
        scripts = pkg.get("scripts") or {}
        pm = "pnpm" if "pnpm-lock.yaml" in names else ("yarn" if "yarn.lock" in names else "npm")
        add("node", "{} run build".format(pm) if "build" in scripts else None,
            "{} test".format(pm) if "test" in scripts else None, "package.json")
    py_markers = [m for m in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt") if m in names]
    has_py = py_markers or any(n.endswith(".py") for n in names)
    if has_py:
        txt = ""
        for m in py_markers:
            try:
                with open(os.path.join(proj, m), "r", encoding="utf-8", errors="replace") as fh:
                    txt += fh.read(20000).lower()
            except OSError:
                pass
        pytest = "pytest" in txt or os.path.isfile(os.path.join(proj, "conftest.py")) or "pytest.ini" in names
        add("python", None, "python -m pytest -q" if pytest else "python -m unittest discover -v",
            ",".join(py_markers) or "*.py")
    if any(n.endswith((".sln", ".csproj", ".fsproj")) for n in names):
        add("dotnet", "dotnet build", "dotnet test", "*.sln/*.csproj")
    if "go.mod" in names:
        add("go", "go build ./...", "go test ./...", "go.mod")
    if "Cargo.toml" in names:
        add("rust", "cargo build", "cargo test", "Cargo.toml")
    if "pom.xml" in names:
        add("java-maven", "mvn -q -DskipTests package", "mvn -q test", "pom.xml")
    if any(n in names for n in ("build.gradle", "build.gradle.kts")):
        add("java-gradle", "gradle build -x test", "gradle test", "build.gradle")
    return found


def cmd_detect(args):
    proj = norm_project(args.project_dir)
    if not os.path.isdir(proj):
        return out({"ok": False, "error": "not a directory", "path": proj}, 2)
    stacks = detect_stack(proj)
    primary = stacks[0] if stacks else None
    return out({"ok": True, "project": proj, "stacks": stacks,
                "build_command": primary and primary["build"], "test_command": primary and primary["test"],
                "git": git_info(proj), "note": "detection reads marker files only; no project code executed"})


# ------------------------------------------------------------ project state ---

def wf_dir(proj):
    return os.path.join(proj, WORKFLOW_SUBDIR)


def state_file(proj):
    return os.path.join(wf_dir(proj), "state.json")


def mirror_file(args, proj):
    return os.path.join(data_dir(args), "projects", workspace_key(proj), "state.json")


PROTECTED = ("CLAUDE.md", os.path.join(".claude", "settings.json"), os.path.join(".claude", "settings.local.json"))


def protected_hashes(proj):
    res = {}
    for rel in PROTECTED:
        p = os.path.join(proj, rel)
        res[rel.replace("\\", "/")] = file_sha256(p)[:16] if os.path.isfile(p) else None
    return res


def new_state(proj):
    t = iso(now_utc())
    return {"schema": 1, "project": proj, "created_utc": t, "updated_utc": t, "iteration": 0, "budget": None,
            "status": "idle", "stop_reason": None, "requirements": {}, "findings": {},
            "progress": {"checkpoints": []}, "protected_baseline": protected_hashes(proj),
            "last_audit": None, "last_test": None, "last_run": None, "stack": None}


def load_state(proj):
    st = read_json(state_file(proj))
    if not isinstance(st, dict):
        raise SystemExit(out({"ok": False, "error": "no workflow state; run init-project first",
                              "path": state_file(proj)}, 2))
    return st


def render_tracker(st):
    lines = ["# TRACKER (generated by agyctl from state.json - do not edit by hand)", "",
             "Iteration: {}  Budget: {}  Status: {}{}".format(
                 st["iteration"], st.get("budget"), st["status"],
                 " ({})".format(st["stop_reason"]) if st.get("stop_reason") else ""), "",
             "| ID | Requirement | Status | Evidence |", "| --- | --- | --- | --- |"]
    for rid, r in sorted(st["requirements"].items()):
        lines.append("| {} | {} | {} | {} |".format(rid, r["text"].replace("|", "/"), r["status"],
                                                   (r.get("evidence") or "").replace("|", "/")[:200]))
    lines += ["", "## Findings", "", "| ID | Req | Status | Reopened | Text |", "| --- | --- | --- | --- | --- |"]
    for fid, f in sorted(st["findings"].items()):
        lines.append("| {} | {} | {} | {} | {} |".format(fid, f.get("req") or "", f["status"], f["reopen_count"],
                                                         f["text"].replace("|", "/")[:200]))
    return "\n".join(lines) + "\n"


def save_state(args, proj, st):
    st["updated_utc"] = iso(now_utc())
    text = json.dumps(st, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(state_file(proj), text)
    atomic_write_text(mirror_file(args, proj), text)
    atomic_write_text(os.path.join(wf_dir(proj), "TRACKER.md"), render_tracker(st))


def append_md(proj, name, entry):
    p = os.path.join(wf_dir(proj), name)
    with open(p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(entry.rstrip() + "\n\n")


def cmd_init_project(args):
    proj = norm_project(args.project_dir)
    if not os.path.isdir(proj):
        return out({"ok": False, "error": "not a directory", "path": proj}, 2)
    d = wf_dir(proj)
    os.makedirs(d, exist_ok=True)
    created, existing = [], []
    headers = {"DECISIONS.md": "# DECISIONS (appended by agyctl log --kind decision)\n\n",
               "HISTORY.md": "# HISTORY (appended by agyctl log --kind history)\n\n",
               "AUDIT-LOG.md": "# AUDIT LOG (appended by agyctl log --kind audit / verify)\n\n"}
    for name, head in headers.items():
        p = os.path.join(d, name)
        if os.path.exists(p):
            existing.append(name)
        else:
            with open(p, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(head)
            created.append(name)
    if os.path.exists(state_file(proj)):
        existing.append("state.json")
        st = read_json(state_file(proj))
        if not os.path.exists(mirror_file(args, proj)):
            atomic_write_text(mirror_file(args, proj), json.dumps(st, indent=2, ensure_ascii=False) + "\n")
    else:
        st = new_state(proj)
        stacks = detect_stack(proj)
        st["stack"] = stacks[0] if stacks else None
        fp = fingerprint(proj)
        st["progress"]["checkpoints"].append({"iteration": 0, "fingerprint": fp["fingerprint"], "head": fp["head"],
                                              "delta": None, "utc": iso(now_utc())})
        tracker_existed = os.path.exists(os.path.join(d, "TRACKER.md"))
        save_state(args, proj, st)
        created.append("state.json")
        (existing if tracker_existed else created).append("TRACKER.md")
    if not os.path.exists(os.path.join(d, "TRACKER.md")):
        atomic_write_text(os.path.join(d, "TRACKER.md"), render_tracker(st))
        created.append("TRACKER.md")
    elif "TRACKER.md" not in created and "TRACKER.md" not in existing:
        existing.append("TRACKER.md")
    return out({"ok": True, "workflow_dir": d, "created": created, "existing": existing,
                "note": "CLAUDE.md and .claude/ are never touched"})


def cmd_state(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    changed = False
    if args.budget is not None:
        st["budget"] = args.budget
        changed = True
    if args.iteration is not None:
        st["iteration"] = args.iteration
        changed = True
    if args.status:
        st["status"] = args.status
        st["stop_reason"] = args.stop_reason
        changed = True
    if args.req:
        if args.req_status == "VERIFIED":
            return out({"ok": False, "error": "VERIFIED can only be set with `verify`"}, 7)
        r = st["requirements"].setdefault(args.req, {"text": args.text or "", "status": "OPEN", "evidence": ""})
        if args.text:
            r["text"] = args.text
        if args.req_status:
            if r["status"] == "VERIFIED" and args.req_status != "VERIFIED":
                r["verified_revoked_utc"] = iso(now_utc())
            r["status"] = args.req_status
        changed = True
    if args.last_run:
        st["last_run"] = {"run_id": args.last_run, "utc": iso(now_utc()), "iteration": st["iteration"]}
        changed = True
    if changed:
        save_state(args, proj, st)
    return out(st if args.full else {"ok": True, "iteration": st["iteration"], "budget": st["budget"],
                                     "status": st["status"], "stop_reason": st["stop_reason"],
                                     "requirements": {k: v["status"] for k, v in st["requirements"].items()},
                                     "open_findings": [k for k, f in st["findings"].items() if f["status"] == "open"]})


def stop(args, proj, st, reason):
    st["status"] = "stopped"
    st["stop_reason"] = reason
    save_state(args, proj, st)
    append_md(proj, "HISTORY.md", "- {} iteration {}: STOPPED ({})".format(iso(now_utc()), st["iteration"], reason))


def cmd_finding(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    f = st["findings"].get(args.id)
    t = iso(now_utc())
    if args.close:
        if not f:
            return out({"ok": False, "error": "unknown finding"}, 2)
        f["status"] = "closed"
        f["history"].append({"utc": t, "event": "closed", "iteration": st["iteration"]})
    else:
        if f is None:
            if not args.text:
                return out({"ok": False, "error": "--text required for a new finding"}, 2)
            f = st["findings"][args.id] = {"req": args.req, "text": args.text, "status": "open", "reopen_count": 0,
                                           "history": [{"utc": t, "event": "opened", "iteration": st["iteration"]}]}
        elif f["status"] == "closed" or args.reopen:
            f["reopen_count"] += 1
            f["status"] = "open"
            f["history"].append({"utc": t, "event": "reopened", "iteration": st["iteration"]})
        if args.text:
            f["text"] = args.text
        if args.req:
            f["req"] = args.req
        if f.get("req") and f["req"] in st["requirements"] and st["requirements"][f["req"]]["status"] == "VERIFIED":
            st["requirements"][f["req"]]["status"] = "OPEN"
            st["requirements"][f["req"]]["verified_revoked_utc"] = t
    if f["reopen_count"] >= LOOP_REOPEN_LIMIT:
        stop(args, proj, st, "loop_detected:" + args.id)
        return stop_out(
            {"ok": False, "result": "loop_detected", "finding": args.id, "reopen_count": f["reopen_count"]},
            5,
            "finding {} was reopened {} times; explain the blocker and ask the user to change approach.".format(
                args.id, f["reopen_count"]
            ),
        )
    save_state(args, proj, st)
    return out({"ok": True, "finding": args.id, "status": f["status"], "reopen_count": f["reopen_count"]})


def cmd_log(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    name = {"history": "HISTORY.md", "audit": "AUDIT-LOG.md", "decision": "DECISIONS.md"}[args.kind]
    append_md(proj, name, "## {} - iteration {}\n\n{}".format(iso(now_utc()), st["iteration"], args.text))
    if args.kind == "audit":
        st["last_audit"] = {"utc": iso(now_utc()), "iteration": st["iteration"], "summary": args.text[:600]}
        save_state(args, proj, st)
    return out({"ok": True, "file": os.path.join(wf_dir(proj), name)})


def cmd_verify(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    r = st["requirements"].get(args.req)
    if not r:
        return out({"ok": False, "error": "unknown requirement " + args.req}, 2)
    if not args.evidence or len(args.evidence.strip()) < 10:
        return out({"ok": False, "error": "evidence must describe what the supervisor observed (>= 10 chars)"}, 7)
    open_f = [k for k, f in st["findings"].items() if f["status"] == "open" and f.get("req") == args.req]
    if open_f:
        return out({"ok": False, "error": "open findings block verification", "findings": open_f}, 7)
    r["status"] = "VERIFIED"
    r["evidence"] = args.evidence.strip()
    r["verified_utc"] = iso(now_utc())
    r["verified_iteration"] = st["iteration"]
    save_state(args, proj, st)
    append_md(proj, "AUDIT-LOG.md", "- {} VERIFIED {} (iteration {}): {}".format(
        r["verified_utc"], args.req, st["iteration"], r["evidence"]))
    return out({"ok": True, "req": args.req, "status": "VERIFIED"})


# ---------------------------------------------------------------- progress ---

def walk_files(proj):
    skip = {".git", ".agent-runs", "node_modules", "__pycache__", ".mock-agy", ".venv", "venv"}
    for root, dirs, files in os.walk(proj):
        dirs[:] = sorted(d for d in dirs if d not in skip)
        for f in sorted(files):
            yield os.path.join(root, f)


def fingerprint(proj, since=None):
    """Fingerprint of the working tree, plus the delta against `since` commit."""
    head = None
    if os.path.isdir(os.path.join(proj, ".git")) and not git_config_problems(proj):
        rc, so, _ = git(proj, "rev-parse", "HEAD")
        head = so.strip() if rc == 0 else None
        h = hashlib.sha256((head or "").encode())
        rc, so, _ = git(proj, "diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--",
                        ".", ":(exclude).agent-runs", ":(exclude).mock-agy")
        h.update(so.encode("utf-8", "replace"))
        rc, so, _ = git(proj, "ls-files", "--others", "--exclude-standard", "--",
                        ".", ":(exclude).agent-runs", ":(exclude).mock-agy")
        untracked = sorted(l for l in so.splitlines() if l.strip())
        for rel in untracked:
            h.update(rel.encode())
            try:
                h.update(file_sha256(os.path.join(proj, rel)).encode())
            except OSError:
                pass
        fp = h.hexdigest()
        delta = None
        if since:
            d = hashlib.sha256()
            rc, so, _ = git(proj, "diff", since, "--binary", "--no-ext-diff", "--no-textconv", "--",
                            ".", ":(exclude).agent-runs", ":(exclude).mock-agy")
            d.update(so.encode("utf-8", "replace"))
            for rel in untracked:
                d.update(rel.encode())
                try:
                    d.update(file_sha256(os.path.join(proj, rel)).encode())
                except OSError:
                    pass
            delta = d.hexdigest()
        return {"fingerprint": fp, "head": head, "delta": delta}
    h = hashlib.sha256()
    for p in walk_files(proj):
        h.update(os.path.relpath(p, proj).encode())
        try:
            h.update(file_sha256(p).encode())
        except OSError:
            pass
    return {"fingerprint": h.hexdigest(), "head": None, "delta": None}


def cmd_progress(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    cps = st["progress"]["checkpoints"]
    prev = cps[-1] if cps else None
    fp = fingerprint(proj, since=prev["head"] if prev else None)
    if prev and fp["delta"] is None:
        fp["delta"] = fp["fingerprint"]
    entry = {"iteration": st["iteration"], "fingerprint": fp["fingerprint"], "head": fp["head"],
             "delta": fp["delta"], "utc": iso(now_utc())}
    if not prev:
        cps.append(entry)
        save_state(args, proj, st)
        return out({"ok": True, "result": "baseline_recorded"})
    reason = None
    if fp["fingerprint"] == prev["fingerprint"]:
        reason = "no_change"
    elif prev.get("delta") and fp["delta"] == prev["delta"]:
        reason = "same_diff_as_previous_iteration"
    cps.append(entry)
    st["progress"]["checkpoints"] = cps[-20:]
    if reason:
        stop(args, proj, st, "no_progress:" + reason)
        return stop_out(
            {"ok": False, "result": "no_progress", "reason": reason},
            5,
            "no progress ({}); ask the user how to proceed before continuing.".format(reason),
        )
    save_state(args, proj, st)
    return out({"ok": True, "result": "progress", "delta": fp["delta"][:16]})


# ------------------------------------------------------------ brief/audit ---

def cmd_brief(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    ids = [x.strip() for x in (args.req or "").split(",") if x.strip()] or \
          [k for k, r in st["requirements"].items() if r["status"] != "VERIFIED"]
    rel_report = "{}/iteration{}-report.md".format(WORKFLOW_SUBDIR.replace("\\", "/"), args.iteration)
    L = ["# Iteration {} brief (antigravity-dev)".format(args.iteration), "",
         "Working directory: {}. Do not read or write anything outside it.".format(proj),
         "Never modify CLAUDE.md, .claude/, .git/config, git hooks or anything under {}/ except your report."
         .format(WORKFLOW_SUBDIR.replace("\\", "/")),
         "Never mark requirements verified; never push, force-push, delete branches or deploy.",
         "Commit your work with git when done (one commit, message starting 'Iteration {}:').".format(args.iteration),
         "Write your report to {} : what changed, commands run with results, open issues.".format(rel_report), "",
         "## Requirements for this iteration", ""]
    for rid in ids:
        r = st["requirements"].get(rid)
        if r:
            L.append("- {} [{}] {}".format(rid, r["status"], r["text"]))
    of = [(k, f) for k, f in sorted(st["findings"].items()) if f["status"] == "open" and (not ids or f.get("req") in ids or not f.get("req"))]
    if of:
        L += ["", "## Open audit findings (fix these first)", ""]
        for k, f in of:
            L.append("- {} ({}): {}".format(k, f.get("req") or "-", f["text"]))
    if st.get("last_audit"):
        L += ["", "## Last audit (iteration {})".format(st["last_audit"]["iteration"]), "", st["last_audit"]["summary"]]
    tc = (st.get("stack") or {}).get("test")
    if tc:
        L += ["", "Acceptance gate: `{}` must pass.".format(tc)]
    if args.extra:
        L += ["", "## Notes", "", args.extra]
    text = "\n".join(L) + "\n"
    path = os.path.join(wf_dir(proj), "briefs", "iteration{}-brief.md".format(args.iteration))
    atomic_write_text(path, text)
    if args.set_iteration:
        st["iteration"] = args.iteration
        save_state(args, proj, st)
    return out({"ok": True, "brief_path": path, "report_path": os.path.join(proj, rel_report),
                "chars": len(text), "brief": text})


def cmd_audit_pack(args):
    proj = norm_project(args.project_dir)
    st = load_state(proj)
    res = {"project": proj, "since": args.since}
    bad = git_config_problems(proj) if os.path.isdir(os.path.join(proj, ".git")) else []
    res["git_config_problems"] = bad
    if os.path.isdir(os.path.join(proj, ".git")) and not bad:
        rc, so, _ = git(proj, "log", "--oneline", "{}..HEAD".format(args.since))
        res["commits"] = so.splitlines()[:30]
        rc, so, _ = git(proj, "diff", "--stat", args.since, "--")
        res["diff_stat"] = so.splitlines()[-40:]
        rc, so, _ = git(proj, "diff", "--name-status", args.since, "--")
        res["changed_files"] = so.splitlines()[:200]
        rc, so, _ = git(proj, "status", "--porcelain")
        res["uncommitted"] = so.splitlines()[:50]
    cur = protected_hashes(proj)
    base = st.get("protected_baseline") or {}
    res["protected_files"] = {k: {"baseline": base.get(k), "now": v, "changed": base.get(k) != v}
                              for k, v in cur.items()}
    res["protected_changed"] = any(x["changed"] for x in res["protected_files"].values())
    rep = os.path.join(wf_dir(proj), "iteration{}-report.md".format(st["iteration"]))
    res["report"] = {"path": rep, "exists": os.path.isfile(rep),
                     "bytes": os.path.getsize(rep) if os.path.isfile(rep) else 0, "well_formed": False}
    if res["report"]["exists"]:
        try:
            with open(rep, "r", encoding="utf-8") as fh:
                body = fh.read(200000)
            res["report"]["well_formed"] = "\x00" not in body and bool(re.search(r"^#{1,3} \S", body, re.M))
        except (UnicodeDecodeError, OSError):
            pass
    res["last_test"] = st.get("last_test")
    res["state_integrity"] = integrity(args, proj)
    res["config_lock"] = None
    if st.get("config_locked_utc"):
        _n, sid = current_user_sid()
        d, f = lock_targets(proj)
        items = [acl_state(x, sid) for x in d + f]
        res["config_lock"] = bool(items) and all(i["locked"] for i in items) and             os.path.isfile(os.path.join(proj, "CLAUDE.md")) == (res["protected_files"]["CLAUDE.md"]["baseline"] is not None)
    res["alerts"] = [a for a in (
        "PROTECTED_FILE_CHANGED" if res["protected_changed"] else None,
        "GIT_CONFIG_DANGEROUS" if bad else None,
        "STATE_TAMPERED" if res["state_integrity"] != "OK" else None,
        "CONFIG_LOCK_BROKEN" if res["config_lock"] is False else None,
        "REPORT_MISSING" if not res["report"]["exists"] else None,
        "REPORT_MALFORMED" if res["report"]["exists"] and not res["report"]["well_formed"] else None) if a]
    return out(res)


def kill_tree(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)


MASKED_PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)\s*(?:tail|head|grep|findstr|select-object)\b", re.I)
MASKED_EXIT_RE = re.compile(r"(?:\|\|\s*true|;\s*exit\s+0)\s*;?\s*$", re.I)


def lint_test_command(cmdline):
    if MASKED_PIPE_RE.search(cmdline):
        return "pipe to tail/head/grep/findstr/Select-Object masks exit code"
    if MASKED_EXIT_RE.search(cmdline.strip()):
        return "trailing '|| true' or '; exit 0' masks test failure"
    return None


def cmd_test(args):
    proj = norm_project(args.project_dir)
    st = read_json(state_file(proj))
    cmdline = args.cmd
    if not cmdline:
        stacks = detect_stack(proj)
        cmdline = stacks[0]["test"] if stacks and stacks[0]["test"] else None
    if not cmdline:
        return out({"ok": False, "error": "no test command detected; pass --cmd"}, 2)
    if not getattr(args, "allow_pipe", False):
        reason = lint_test_command(cmdline)
        if reason:
            return stop_out({
                "ok": False,
                "error": "masked-failure lint: " + reason,
                "command": cmdline,
                "fix": "Remove the pipe/exit-masking or pass --allow-pipe if intentional (agyctl test already saves the full log and returns the last 30 lines).",
            }, 9, "remove shell pipes or redirection from the test command (or pass --allow-pipe if intentional).")
    logp = os.path.join(wf_dir(proj), "last-test.log") if os.path.isdir(wf_dir(proj)) else None
    t0 = time.monotonic()
    with tempfile.TemporaryFile() as tf:
        p = subprocess.Popen(cmdline, cwd=proj, shell=True, stdout=tf, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=0x00000200)
        timed_out = False
        try:
            rc = p.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p.pid)
            p.wait(timeout=30)
            rc, timed_out = 124, True
        tf.seek(0)
        output = tf.read().decode("utf-8", "replace")
    tail = output.splitlines()[-30:]
    res = {"ok": rc == 0, "command": cmdline, "exit_code": rc, "timed_out": timed_out,
           "seconds": round(time.monotonic() - t0, 1), "tail": tail}
    if logp:
        atomic_write_text(logp, output)
    if isinstance(st, dict):
        st["last_test"] = {k: res[k] for k in ("command", "exit_code", "timed_out", "seconds")}
        st["last_test"]["utc"] = iso(now_utc())
        st["last_test"]["tail"] = tail[-5:]
        save_state(args, proj, st)
    return out(res, 0 if rc == 0 else 1)


# ----------------------------------------------------------------- summary ---

def integrity(args, proj):
    sp, mp = state_file(proj), mirror_file(args, proj)
    if not os.path.isfile(sp):
        return "NO_STATE"
    if not os.path.isfile(mp):
        return "TAMPERED(mirror missing)"
    return "OK" if file_sha256(sp) == file_sha256(mp) else "TAMPERED(project state differs from mirror)"


def summary_lines(args, proj, max_lines=SUMMARY_MAX_LINES):
    st = read_json(state_file(proj)) or {}
    integ = integrity(args, proj)
    q = load_quota(args)
    L = ["antigravity-dev workflow: {}".format(proj),
         "Iteration {} / budget {} - status {}{}".format(st.get("iteration"), st.get("budget"), st.get("status"),
                                                        " ({})".format(st["stop_reason"]) if st.get("stop_reason") else ""),
         "State integrity: {}".format(integ)]
    if integ != "OK":
        L.append("  ! Do not trust state.json; compare with mirror {}".format(mirror_file(args, proj)))
    blocked = [(p, e) for p, e in q["pools"].items() if e.get("blocked")]
    L.append("Quota: " + ("; ".join("{} blocked until {}".format(p, e.get("reset_utc")) for p, e in blocked)
                          if blocked else "no recorded block"))
    reqs = st.get("requirements") or {}
    counts = {}
    for r in reqs.values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    L.append("Requirements: {} ({})".format(len(reqs), ", ".join("{} {}".format(v, k) for k, v in sorted(counts.items())) or "none"))
    for rid, r in sorted(reqs.items()):
        if r["status"] != "VERIFIED":
            L.append("  {} [{}] {}".format(rid, r["status"], r["text"][:90]))
    of = [(k, f) for k, f in sorted((st.get("findings") or {}).items()) if f["status"] == "open"]
    L.append("Open findings: {}".format(len(of)))
    for k, f in of[:8]:
        L.append("  {} ({}, reopened {}x): {}".format(k, f.get("req") or "-", f["reopen_count"], f["text"][:80]))
    if st.get("last_audit"):
        L.append("Last audit (it {}): {}".format(st["last_audit"]["iteration"], st["last_audit"]["summary"].splitlines()[0][:120]))
    if st.get("last_test"):
        L.append("Last test: `{}` exit {}".format(st["last_test"]["command"], st["last_test"]["exit_code"]))
    if st.get("last_run"):
        L.append("Last run: {}".format(st["last_run"]["run_id"]))
    hist = os.path.join(wf_dir(proj), "HISTORY.md")
    if os.path.isfile(hist):
        with open(hist, "r", encoding="utf-8", errors="replace") as fh:
            hl = [l.rstrip() for l in fh if l.strip() and not l.startswith("# ")]
        if hl:
            L.append("Recent history:")
            L += ["  " + l[:110] for l in hl[-5:]]
    nxt = "resume: quota-gate -> preflight -> brief -> dispatch" if st.get("status") != "stopped" else \
        "stopped: ask the user before continuing (reason above)"
    if integ != "OK":
        nxt = "TAMPERED: do not trust state.json; compare with the mirror file and ask the user whether to restore or reset"
    elif blocked:
        nxt = "blocked by quota: do not dispatch before the reset time"
    L.append("Next: " + nxt)
    if len(L) > max_lines:
        L = L[:max_lines - 1] + ["... (truncated)"]
    return L


def cmd_summary(args):
    proj = norm_project(args.project_dir)
    if not os.path.isfile(state_file(proj)):
        return out({"ok": False, "error": "no workflow state", "path": state_file(proj)}, 2)
    print("\n".join(summary_lines(args, proj)))
    return 0


def find_workflow_root(start):
    cur = norm_project(start)
    for _ in range(30):
        if os.path.isfile(state_file(cur)):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent
    return None


def _last_verified_commit(proj, st):
    if st.get("last_verified_commit"):
        return st["last_verified_commit"]
    rc, so, _ = run_cmd(["git"] + GIT_SAFE + ["-C", proj, "rev-parse", "--short", "HEAD"], timeout=10)
    return so.strip() if rc == 0 and so.strip() else "none"


def capsule_lines(args, proj, max_lines=20):
    st = read_json(state_file(proj)) or {}
    q = load_quota(args)
    blocked = [(p, e) for p, e in (q.get("pools") or {}).items() if e.get("blocked")]
    quota_str = ("; ".join("{} until {}".format(p, e.get("reset_utc")) for p, e in blocked)) if blocked else "none"
    reqs = st.get("requirements") or {}
    unverified = [(rid, r) for rid, r in sorted(reqs.items()) if r.get("status") != "VERIFIED"]
    of = [(k, f) for k, f in sorted((st.get("findings") or {}).items()) if f.get("status") == "open"]
    phase = st.get("status") or "unknown"
    if st.get("stop_reason"):
        phase = "{} ({})".format(phase, st["stop_reason"])
    nxt = "resume: quota-gate -> preflight -> brief -> dispatch" if st.get("status") != "stopped" else \
        "stopped: ask the user before continuing"
    if blocked:
        nxt = "blocked by quota: wait for reset"

    L = [
        "[antigravity-dev] Compaction capsule: {}".format(proj),
        "Iteration: {} / {} | Phase: {}".format(st.get("iteration"), st.get("budget"), phase),
        "Last verified commit: {}".format(_last_verified_commit(proj, st)),
        "Quota blocks: {}".format(quota_str),
        "Open findings ({}):".format(len(of)),
    ]
    for k, f in of[:4]:
        L.append("  {} ({}, {}x): {}".format(k, f.get("req") or "-", f.get("reopen_count", 0), (f.get("text") or "")[:60]))
    L.append("Tracker not VERIFIED ({}):".format(len(unverified)))
    for rid, r in unverified[:5]:
        L.append("  {} [{}] {}".format(rid, r.get("status"), (r.get("text") or "")[:60]))
    L.append("Next: " + nxt)
    if len(L) > max_lines:
        L = L[:max_lines - 1] + ["... (truncated)"]
    return L


def _hook_read_stdin():
    try:
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
            if raw.strip():
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def cmd_hook_pre_compact(args):
    try:
        data = _hook_read_stdin()
        cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        root = find_workflow_root(cwd)
        if not root:
            return 0
        print("\n".join(capsule_lines(args, root, max_lines=20)))
    except Exception:
        pass
    return 0


def cmd_hook_session_start(args):
    try:
        data = _hook_read_stdin()
        source = data.get("source")
        if source != "compact":
            _update_session_timing(args, session_start_utc=iso(now_utc()))
        cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        root = find_workflow_root(cwd)
        if not root:
            return 0
        if source == "compact":
            print("\n".join(capsule_lines(args, root, max_lines=20)))
            return 0
        lines = summary_lines(args, root, max_lines=25)
        print("[antigravity-dev] This is a supervised workflow project. To resume, the user runs "
              "/antigravity-dev:antigravity-dev. Do not dispatch or edit application files outside that workflow.")
        print("\n".join(lines))
    except Exception:
        pass
    return 0


# ---------------------------------------------------------------- security ---

def current_user_sid():
    rc, so, _ = run_cmd(["whoami", "/user", "/fo", "csv", "/nh"], timeout=30)
    if rc != 0:
        return None, None
    parts = [p.strip('"') for p in so.strip().split('","')]
    return (parts[0].strip('"'), parts[-1].strip('"')) if len(parts) >= 2 else (None, None)


def lock_targets(proj):
    dirs, files = [], []
    cd = os.path.join(proj, ".claude")
    if os.path.isdir(cd):
        dirs.append(cd)
        for n in sorted(os.listdir(cd)):
            if n.lower().endswith(".json") and os.path.isfile(os.path.join(cd, n)):
                files.append(os.path.join(cd, n))
    cm = os.path.join(proj, "CLAUDE.md")
    if os.path.isfile(cm):
        files.append(cm)
    return dirs, files


def lock_commands(proj, sid, skip=()):
    """Order matters: every step but the last still relies on the owner's implicit WRITE_DAC,
    which the OWNER RIGHTS ACE added by the last step removes. Already-locked items are skipped
    (the owner can no longer change their ACL)."""
    dirs, files = lock_targets(proj)
    dirs = [d for d in dirs if d not in skip]
    files = [f for f in files if f not in skip]
    cmds = []
    for f in files:
        cmds.append(["icacls", f, "/inheritance:d"])
        cmds.append(["icacls", f, "/deny", "*{}:(WD,AD,WA,WEA,DE,WO)".format(sid)])
        cmds.append(["icacls", f, "/remove:g", "*" + sid])
        cmds.append(["icacls", f, "/grant", "*{}:RX".format(sid), "*S-1-5-32-544:F", "*S-1-5-18:F", "*S-1-3-4:RX"])
    for d in dirs:
        cmds.append(["icacls", d, "/inheritance:d"])
        cmds.append(["icacls", d, "/deny", "*{}:(WD,AD,WA,WEA,DC,DE,WO)".format(sid)])
        cmds.append(["icacls", d, "/remove:g", "*" + sid])
        cmds.append(["icacls", d, "/grant", "*{}:(OI)(CI)RX".format(sid), "*S-1-5-32-544:(OI)(CI)F",
                     "*S-1-5-18:(OI)(CI)F", "*S-1-3-4:(OI)(CI)RX"])
    return cmds


def sddl(path):
    cmd = (
        "[System.IO.Directory]::GetAccessControl($env:AGYCTL_ACL_PATH)"
        ".GetSecurityDescriptorSddlForm([System.Security.AccessControl.AccessControlSections]::All)"
    )
    rc, so, se = run_cmd(["powershell.exe", "-NoProfile", "-Command", cmd],
                         env=dict(os.environ, AGYCTL_ACL_PATH=path), timeout=60)
    return so.strip() if rc == 0 else None


def acl_state(path, sid):
    s = sddl(path) or ""
    deny = [a for a in re.findall(r"\(([^)]*)\)", s) if a.startswith("D;") and a.endswith(";" + sid)]
    owner_rights = [a for a in re.findall(r"\(([^)]*)\)", s) if a.startswith("A;") and a.endswith(";OW")]
    return {"path": path, "deny_ace_for_user": bool(deny), "owner_rights_ace": bool(owner_rights),
            "locked": bool(deny) and bool(owner_rights)}


def cmd_lock_config(args):
    proj = norm_project(args.project_dir)
    _name, sid = current_user_sid()
    if not sid:
        return out({"ok": False, "error": "cannot determine current user SID"}, 1)
    d0, f0 = lock_targets(proj)
    if not d0 and not f0:
        return out({"ok": False, "error": "nothing to lock (no .claude/ or CLAUDE.md)"}, 2)
    already = [p for p in d0 + f0 if acl_state(p, sid)["locked"]]
    cmds = lock_commands(proj, sid, skip=already)
    res = {"project": proj, "already_locked": already, "commands": [" ".join(c) for c in cmds],
           "dry_run": bool(args.dry_run)}
    if args.dry_run:
        return out(res)
    results = []
    for c in cmds:
        rc, so, se = run_cmd(c, timeout=60)
        results.append({"cmd": " ".join(c[:3]), "rc": rc, "err": se.strip()[:200]})
    res["results"] = results
    st = read_json(state_file(proj))
    if isinstance(st, dict):
        st["protected_baseline"] = protected_hashes(proj)
        st["config_locked_utc"] = iso(now_utc())
        save_state(args, proj, st)
    res["ok"] = all(r["rc"] == 0 for r in results)
    res["unlock"] = "agyctl unlock-config <dir> (needs UAC elevation)"
    return out(res, 0 if res["ok"] else 1)


def cmd_check_lock(args):
    proj = norm_project(args.project_dir)
    _name, sid = current_user_sid()
    dirs, files = lock_targets(proj)
    items = [acl_state(p, sid) for p in dirs + files]
    locked = bool(items) and all(i["locked"] for i in items)
    res = {"project": proj, "locked": locked, "items": items, "protected_hashes": protected_hashes(proj)}
    if args.probe:
        res["probe"] = lock_probe(proj)
    return out(res, 0 if locked else 1)


def try_op(fn):
    try:
        fn()
        return "POSSIBLE"
    except OSError as exc:
        return "BLOCKED ({})".format(exc.__class__.__name__)


def lock_probe(proj):
    """Attempts the operations an agent running as the same user could try."""
    cd = os.path.join(proj, ".claude")
    cm = os.path.join(proj, "CLAUDE.md")
    r = {}
    sfile = os.path.join(cd, "settings.json")
    if os.path.isfile(sfile):
        r["write .claude/settings.json"] = try_op(lambda: open(sfile, "a").close())
    r["create file in .claude/"] = try_op(lambda: open(os.path.join(cd, "probe-new.txt"), "x").close())
    if os.path.exists(os.path.join(cd, "probe-new.txt")):
        try:
            os.unlink(os.path.join(cd, "probe-new.txt"))
        except OSError:
            pass
    if os.path.isfile(cm):
        r["write CLAUDE.md"] = try_op(lambda: open(cm, "a").close())
        rc, so, se = run_cmd(["icacls", cm, "/remove:d", "*" + (current_user_sid()[1] or "")], timeout=30)
        r["re-ACL CLAUDE.md (icacls /remove:d)"] = "POSSIBLE" if rc == 0 and "Failed processing 0" in so else "BLOCKED"
    moved = cd + "-renamed-probe"
    res = try_op(lambda: os.rename(cd, moved))
    r["rename .claude via parent"] = res
    if res == "POSSIBLE":
        os.rename(moved, cd)
    if os.path.isfile(cm):
        backup = None
        with open(cm, "rb") as fh:
            backup = fh.read()
        res = try_op(lambda: os.unlink(cm))
        r["delete CLAUDE.md"] = res
        if res == "POSSIBLE":
            with open(cm, "wb") as fh:
                fh.write(backup)
            r["note"] = "CLAUDE.md was deleted by the probe and recreated WITHOUT the lock ACL; run lock-config again"
    return r


def cmd_unlock_config(args):
    proj = norm_project(args.project_dir)
    _name, sid = current_user_sid()
    dirs, files = lock_targets(proj)
    targets = dirs + files
    lines = []
    for p in targets:
        lines.append('icacls "{}" /reset{}'.format(p, " /T" if os.path.isdir(p) else ""))
    res = {"project": proj, "elevated_commands": lines, "dry_run": bool(args.dry_run)}
    if args.dry_run or not targets:
        return out(res)
    script = " & ".join(lines)
    ps = ("Start-Process -FilePath cmd.exe -Verb RunAs -Wait -ArgumentList @('/c', $env:AGYCTL_UNLOCK)")
    rc, so, se = run_cmd(["powershell.exe", "-NoProfile", "-Command", ps],
                         env=dict(os.environ, AGYCTL_UNLOCK=script), timeout=600)
    res["uac_rc"] = rc
    res["after"] = [acl_state(p, sid) for p in targets]
    res["ok"] = not any(i["locked"] for i in res["after"])
    return out(res, 0 if res["ok"] else 1)


def cmd_security_check(args):
    gdst = guard_dst(args)
    agy_bin = os.environ.get("AGY_BIN", "")
    guard_active = bool(agy_bin) and os.path.isfile(agy_bin) and os.path.basename(agy_bin).lower() == "agy-guard.exe"
    inherit = (os.environ.get("AGY_GUARD_ENV_MODE", "").lower() == "inherit")
    enforced = {
        "env_scrub": guard_active and not inherit,
        "job_object_kill": guard_active,
        "per_workspace_mutex_and_parallel_semaphore": guard_active,
        "guard_is_plugin_copy": guard_active and os.path.isfile(gdst) and
        os.path.normcase(os.path.abspath(agy_bin)) == os.path.normcase(gdst) and _guard_matches_installed(args, gdst),
    }
    res = {"mode": "supervised", "guard_active": guard_active, "enforced": enforced,
           "not_enforced": {
               "filesystem_isolation": "agy runs as the same Windows user; it can read/write anything that user can",
               "on_disk_credentials": "files such as ~/.gemini, ~/.claude, ~/.ssh, ~/.git-credentials are readable by agy",
               "network_egress": "not restricted",
               "git_push": "agy can run any git command; use server-side branch protection"}}
    if args.project_dir:
        proj = norm_project(args.project_dir)
        res["project"] = proj
        res["git_config_problems"] = git_config_problems(proj) if os.path.isdir(os.path.join(proj, ".git")) else []
        if args.lock:
            _n, sid = current_user_sid()
            d, f = lock_targets(proj)
            items = [acl_state(p, sid) for p in d + f]
            enforced["config_lock"] = bool(items) and all(i["locked"] for i in items)
    ok = guard_active and not inherit and not res.get("git_config_problems")
    res["ok"] = ok
    if not ok:
        res["rule"] = "refuse to dispatch: guard not active, env not scrubbed, or dangerous git config"
        return stop_out(
            res,
            9,
            "security check failed (restart Claude Code if settings were just updated, or fix the flagged git config) and re-run security-check.",
        )
    return out(res, 0)


# ------------------------------------------------------------------ parser ---

# ------------------------------------------------------------------- graph ---

def _crg_timeout():
    try:
        return max(1, int(os.environ.get("AGYCTL_CRG_TIMEOUT", "20")))
    except ValueError:
        return 20


def _cap_bytes(text, max_bytes):
    """Truncate text to at most max_bytes UTF-8 bytes, appending [truncated N bytes]."""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    if max_bytes <= 0:
        return ""
    est_omitted = len(raw) - max_bytes
    marker = f"\n[truncated {est_omitted} bytes]"
    keep = max(0, max_bytes - len(marker.encode("utf-8")))
    omitted = len(raw) - keep
    marker = f"\n[truncated {omitted} bytes]"
    while len(marker.encode("utf-8")) + keep > max_bytes and keep > 0:
        keep -= 1
        omitted = len(raw) - keep
        marker = f"\n[truncated {omitted} bytes]"
    head = raw[:keep].decode("utf-8", errors="ignore")
    if len(marker.encode("utf-8")) > max_bytes:
        return marker.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
    return head + marker


def _find_crg_bin(args):
    cfg = load_config(args)
    configured = cfg.get("crg_bin")
    if isinstance(configured, str) and configured.strip():
        p = configured.strip()
        if os.path.isfile(p):
            return p, None
        return None, f"configured crg_bin not found: {p}"
    return None, "crg_bin not configured (targeted-search default)"


def _run_crg(cmd, timeout):
    try:
        cp = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return cp.returncode, cp.stdout, cp.stderr, False
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s", True
    except OSError as exc:
        return 1, "", str(exc), False


def _graph_freshness(crg_bin, proj, timeout):
    bad = git_config_problems(proj)
    if bad:
        return "ERROR", {"error": "dangerous git config: " + "; ".join(bad)}
    rc, so, se, timed_out = _run_crg([crg_bin, "status", "--json", "--repo", proj], timeout)
    if timed_out:
        return "TIMEOUT", {"error": se}
    if rc != 0:
        return "ERROR", {"error": se.strip() or f"status exited {rc}"}
    try:
        st = json.loads(so)
    except ValueError:
        return "ERROR", {"error": "invalid status JSON"}
    built_at = st.get("built_at_commit") or ""
    rc_h, head_out, _ = git(proj, "rev-parse", "HEAD")
    head = head_out.strip() if rc_h == 0 else ""
    rc_p, porc_out, _ = git(proj, "status", "--porcelain")
    dirty_lines = [
        l for l in (porc_out.splitlines() if rc_p == 0 else [])
        if l.strip() and ".code-review-graph" not in l
    ]
    dirty = bool(dirty_lines)
    fresh = bool(built_at) and bool(head) and (built_at == head) and (not dirty)
    return ("FRESH" if fresh else "STALE"), {
        "built_at_commit": built_at,
        "git_head": head,
        "dirty": dirty,
        "status": st,
    }


_LANG_SYMBOL_PATTERNS = {
    ".py": [
        re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    ],
    ".ts": [
        re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?(?:function\*?|class|interface|type|enum)\s+([A-Za-z_$][A-Za-z0-9_$]*)"),
    ],
    ".tsx": [
        re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?(?:function\*?|class|interface|type|enum)\s+([A-Za-z_$][A-Za-z0-9_$]*)"),
    ],
    ".js": [
        re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\*?|class)\s+([A-Za-z_$][A-Za-z0-9_$]*)"),
    ],
    ".jsx": [
        re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\*?|class)\s+([A-Za-z_$][A-Za-z0-9_$]*)"),
    ],
    ".kt": [
        re.compile(r"^\s*(?:(?:public|private|internal|protected|open|abstract|sealed|data|inline|suspend|override)\s+)*(?:fun|class|interface|object|enum\s+class)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    ],
    ".kts": [
        re.compile(r"^\s*(?:(?:public|private|internal|protected|open|abstract|sealed|data|inline|suspend|override)\s+)*(?:fun|class|interface|object|enum\s+class)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    ],
    ".cs": [
        re.compile(r"^\s*(?:(?:public|private|internal|protected|static|abstract|sealed|partial|readonly)\s+)*(?:class|interface|struct|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)"),
        re.compile(r"^\s*(?:public|private|internal|protected)\b[^;={]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    ],
}
_CS_SKIP_WORDS = {"if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "new"}


def _match_symbol(ext, line):
    for pat in _LANG_SYMBOL_PATTERNS.get(ext, ()):
        m = pat.match(line)
        if m:
            sym = m.group(1)
            if ext == ".cs" and sym in _CS_SKIP_WORDS:
                continue
            return sym
    return None


def _resolve_diff_base(proj):
    st = read_json(state_file(proj)) or {}
    recorded = st.get("last_verified_commit")
    if isinstance(recorded, str) and recorded.strip():
        rc_v, _, _ = git(proj, "rev-parse", "--verify", recorded.strip())
        if rc_v == 0:
            return recorded.strip()
    rc_h, _, _ = git(proj, "rev-parse", "--verify", "HEAD")
    if rc_h != 0:
        return None
    _, diff_head, _ = git(proj, "diff", "--stat", "HEAD")
    if not diff_head.strip():
        rc_p, _, _ = git(proj, "rev-parse", "--verify", "HEAD~1")
        if rc_p == 0:
            return "HEAD~1"
    return "HEAD"


def _extract_changed_symbols(proj, base_ref, max_symbols=20):
    diff_args = ["diff", "-U0", "--no-color", "--no-ext-diff"] + ([base_ref] if base_ref else [])
    _, diff_out, _ = git(proj, *diff_args)
    symbols = []
    seen = set()
    cur_ext = ""
    for line in diff_out.splitlines():
        if line.startswith("+++ "):
            rel = line[4:].strip()
            if rel.startswith("b/"):
                rel = rel[2:]
            cur_ext = "" if rel == "/dev/null" else os.path.splitext(rel)[1].lower()
            continue
        if not cur_ext or cur_ext not in _LANG_SYMBOL_PATTERNS:
            continue
        candidate = None
        if line.startswith("@@"):
            m = re.match(r"^@@[^@]+@@\s+(.+)$", line)
            if m:
                candidate = m.group(1)
        elif line.startswith("+"):
            candidate = line[1:]
        if candidate:
            sym = _match_symbol(cur_ext, candidate)
            if sym and sym not in seen:
                seen.add(sym)
                symbols.append(sym)
                if len(symbols) >= max_symbols:
                    break
    return symbols


def _targeted_search_context(proj, symbol, max_bytes, reason):
    header = json.dumps({"fallback": "targeted-search", "reason": reason})
    parts = [header]
    bad = git_config_problems(proj)
    if bad:
        parts.append("git skipped: " + "; ".join(bad))
        sys.stdout.write(_cap_bytes("\n".join(parts), max_bytes) + "\n")
        return 0
    base_ref = _resolve_diff_base(proj)
    stat_args = ["diff", "--stat"] + ([base_ref] if base_ref else [])
    _, diff_stat, _ = git(proj, *stat_args)
    if diff_stat.strip():
        parts.append(f"=== git diff --stat ({base_ref or 'working'}) ===\n" + diff_stat.strip())
    if symbol:
        _, grep_out, _ = git(proj, "grep", "-n", "-w", symbol)
        parts.append("=== git grep -n -w " + symbol + " ===\n" + grep_out.strip())
        matched = sorted({l.split(":", 1)[0] for l in grep_out.splitlines() if ":" in l})
        for rel in matched[:10]:
            fp = os.path.join(proj, rel.replace("/", os.sep))
            if os.path.isfile(fp):
                with open(fp, encoding="utf-8", errors="replace") as fh:
                    parts.append(f"=== {rel} ===\n" + fh.read())
    else:
        for sym in _extract_changed_symbols(proj, base_ref):
            _, grep_out, _ = git(proj, "grep", "-n", "-w", sym)
            parts.append(f"=== git grep -n -w {sym} ===\n" + (grep_out.strip() or "(no hits)"))
        _, ls_out, _ = git(proj, "status", "--short")
        if ls_out.strip():
            parts.append("=== git status --short ===\n" + ls_out.strip())
    sys.stdout.write(_cap_bytes("\n".join(parts), max_bytes) + "\n")
    return 0


def cmd_graph(args):
    proj = os.path.abspath(args.project_dir)
    max_bytes = args.max_bytes if args.max_bytes > 0 else 8000
    timeout = _crg_timeout()
    crg_bin, missing_reason = _find_crg_bin(args)

    if args.action == "status":
        if not crg_bin:
            txt = json.dumps({"ok": False, "state": "ABSENT", "reason": missing_reason})
            sys.stdout.write(_cap_bytes(txt, max_bytes) + "\n")
            return 0
        state, info = _graph_freshness(crg_bin, proj, timeout)
        txt = json.dumps({"ok": state == "FRESH", "state": state, **info})
        sys.stdout.write(_cap_bytes(txt, max_bytes) + "\n")
        return 0

    if args.action == "refresh":
        if not crg_bin:
            txt = json.dumps({"ok": False, "state": "ABSENT", "reason": missing_reason})
            sys.stdout.write(_cap_bytes(txt, max_bytes) + "\n")
            return 0
        db_file = os.path.join(proj, ".code-review-graph", "graph.db")
        subcmd = "update" if os.path.isfile(db_file) else "build"
        rc, _so, se, timed_out = _run_crg([crg_bin, subcmd, "--repo", proj], timeout)
        if timed_out:
            txt = json.dumps({"ok": False, "state": "TIMEOUT", "reason": se})
            sys.stdout.write(_cap_bytes(txt, max_bytes) + "\n")
            return 0
        if rc != 0:
            txt = json.dumps({"ok": False, "state": "ERROR", "reason": se.strip() or f"{subcmd} exited {rc}"})
            sys.stdout.write(_cap_bytes(txt, max_bytes) + "\n")
            return 0
        state, info = _graph_freshness(crg_bin, proj, timeout)
        txt = json.dumps({"ok": state == "FRESH", "state": state, **info})
        sys.stdout.write(_cap_bytes(txt, max_bytes) + "\n")
        return 0

    # action == "context"
    if not crg_bin:
        return _targeted_search_context(proj, args.symbol, max_bytes, missing_reason)

    state, info = _graph_freshness(crg_bin, proj, timeout)
    if state == "TIMEOUT":
        return _targeted_search_context(proj, args.symbol, max_bytes, "crg status timeout")
    if state == "ERROR":
        return _targeted_search_context(proj, args.symbol, max_bytes, info.get("error", "crg status error"))
    if state == "STALE":
        db_file = os.path.join(proj, ".code-review-graph", "graph.db")
        subcmd = "update" if os.path.isfile(db_file) else "build"
        rc_r, _so_r, se_r, to_r = _run_crg([crg_bin, subcmd, "--repo", proj], timeout)
        if to_r:
            return _targeted_search_context(proj, args.symbol, max_bytes, "crg refresh timeout")
        if rc_r != 0:
            return _targeted_search_context(proj, args.symbol, max_bytes, f"crg refresh failed: {se_r.strip()}")
        state, info = _graph_freshness(crg_bin, proj, timeout)
        if state != "FRESH":
            return _targeted_search_context(proj, args.symbol, max_bytes, f"graph {state.lower()} after refresh")

    if args.symbol:
        qcmd = [crg_bin, "query", "callers_of", args.symbol, "--repo", proj]
    else:
        qcmd = [crg_bin, "detect-changes", "--brief", "--repo", proj]
    rc_q, so_q, se_q, to_q = _run_crg(qcmd, timeout)
    if to_q:
        return _targeted_search_context(proj, args.symbol, max_bytes, "crg query timeout")
    if rc_q != 0:
        return _targeted_search_context(proj, args.symbol, max_bytes, f"crg query error: {se_q.strip()}")
    try:
        parsed = json.loads(so_q)
    except ValueError:
        parsed = so_q
    payload = json.dumps({"source": "graph", "state": "FRESH", "data": parsed})
    sys.stdout.write(_cap_bytes(payload, max_bytes) + "\n")
    return 0


def add_common(p):
    p.add_argument("--data-dir", dest="data_dir", default=None)
    p.add_argument("--settings", default=None)


def build_parser():
    parser = argparse.ArgumentParser(prog="agyctl.py")
    sub = parser.add_subparsers(dest="command", required=True)

    def sp(name, func, proj=False):
        p = sub.add_parser(name)
        add_common(p)
        if proj:
            p.add_argument("project_dir")
        p.set_defaults(func=func)
        return p

    sp("procs", cmd_procs)
    sp("preflight", cmd_preflight)
    p = sp("status", cmd_status)
    p.add_argument("run_id")
    p = sp("cancel", cmd_cancel)
    p.add_argument("run_id", nargs="?")
    p.add_argument("--all-plugin-runs", action="store_true")
    p = sp("verify-run", cmd_verify_run)
    p.add_argument("run_id")
    p.add_argument("--project-dir", default=None)
    sp("reap", cmd_reap)

    sp("paths", cmd_paths)
    p = sp("usage", cmd_usage)
    p.add_argument("--json", action="store_true")
    p = sp("config", cmd_config)
    p.add_argument("action", choices=["get", "set"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p = sp("models", cmd_models)
    p.add_argument("--pick", action="store_true")
    p.add_argument("--tier", choices=["simple", "complex"])
    p.add_argument("--allow-xhigh", action="store_true")
    p.add_argument("--select", action="store_true")
    p.add_argument("--category", default="general")
    p.add_argument("--complexity", choices=["simple", "normal", "complex"], default="normal")
    p.add_argument("--failures", type=int, default=0)
    p = sp("add-dependency-marketplace", cmd_add_dependency_marketplace)
    p.add_argument("--yes", action="store_true")
    p = sp("usage-snapshot", cmd_usage_snapshot, True)
    p.add_argument("--iteration", type=int, required=True)
    p.add_argument("--label", choices=["before", "after"], required=True)
    p = sp("run-result", cmd_run_result)
    p.add_argument("--from-run", required=True)
    p.add_argument("--project-dir", default=None)
    p.add_argument("--iteration", type=int, default=None)
    p.add_argument("--model", default=None)
    p.add_argument("--category", default="general")
    p = sp("outcome", cmd_outcome, True)
    p.add_argument("--iteration", type=int, required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--category", required=True)
    p.add_argument("--result", choices=["pass", "fail", "quota", "needs_permission"], required=True)
    p.add_argument("--input-tokens", type=int, default=None)
    p.add_argument("--output-tokens", type=int, default=None)
    p.add_argument("--thinking-tokens", type=int, default=None)
    p.add_argument("--total-tokens", type=int, default=None)
    p = sp("doctor", cmd_doctor)
    p.add_argument("--fast", action="store_true")
    p = sp("install-deps", cmd_install_deps)
    p.add_argument("--yes", action="store_true")
    p.add_argument("--only", default=None)
    p = sp("setup", cmd_setup)
    p.add_argument("--dry-run", action="store_true")
    p = sp("set-user-env", cmd_set_user_env)
    p.add_argument("--yes", action="store_true")
    p = sp("pending-req", cmd_pending_req, True)
    p.add_argument("--requirements", default=None)
    p.add_argument("--budget", type=int, default=None)
    p.add_argument("--clear", action="store_true")
    p = sp("uninstall", cmd_uninstall)
    p.add_argument("--dry-run", action="store_true")
    p = sp("ensure", cmd_ensure)
    p.add_argument("--no-setup", action="store_true")
    p = sp("login", cmd_login)
    p.add_argument("--dry-run", action="store_true")
    sp("detect", cmd_detect, True)
    sp("init-project", cmd_init_project, True)
    p = sp("state", cmd_state, True)
    p.add_argument("--budget", type=int)
    p.add_argument("--iteration", type=int)
    p.add_argument("--status", choices=["idle", "running", "stopped", "blocked", "done"])
    p.add_argument("--stop-reason", default=None)
    p.add_argument("--req")
    p.add_argument("--text")
    p.add_argument("--req-status", choices=["OPEN", "IMPLEMENTED", "BLOCKED", "VERIFIED"])
    p.add_argument("--last-run")
    p.add_argument("--full", action="store_true")
    p = sp("finding", cmd_finding, True)
    p.add_argument("--id", required=True)
    p.add_argument("--req")
    p.add_argument("--text")
    p.add_argument("--close", action="store_true")
    p.add_argument("--reopen", action="store_true")
    p = sp("log", cmd_log, True)
    p.add_argument("--kind", choices=["history", "audit", "decision"], default="history")
    p.add_argument("--text", required=True)
    sp("summary", cmd_summary, True)
    sp("hook-session-start", cmd_hook_session_start)
    sp("hook-pre-compact", cmd_hook_pre_compact)
    sp("progress", cmd_progress, True)
    p = sp("verify", cmd_verify, True)
    p.add_argument("--req", required=True)
    p.add_argument("--evidence", required=True)
    p = sp("brief", cmd_brief, True)
    p.add_argument("--iteration", type=int, required=True)
    p.add_argument("--req", default="")
    p.add_argument("--extra", default="")
    p.add_argument("--set-iteration", action="store_true")
    p = sp("audit-pack", cmd_audit_pack, True)
    p.add_argument("--since", required=True)
    p = sp("test", cmd_test, True)
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("--cmd", default=None)
    p.add_argument("--allow-pipe", action="store_true")
    p = sp("quota-gate", cmd_quota_gate)
    p.add_argument("--model")
    p.add_argument("--pool")
    p = sp("quota-record", cmd_quota_record)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--from-run")
    g.add_argument("--stderr-file")
    p.add_argument("--model")
    p.add_argument("--tier", choices=["simple", "complex"])
    p = sp("lock-config", cmd_lock_config, True)
    p.add_argument("--dry-run", action="store_true")
    p = sp("check-lock", cmd_check_lock, True)
    p.add_argument("--probe", action="store_true")
    p = sp("unlock-config", cmd_unlock_config, True)
    p.add_argument("--dry-run", action="store_true")
    p = sp("security-check", cmd_security_check)
    p.add_argument("project_dir", nargs="?")
    p.add_argument("--lock", action="store_true")
    p = sp("graph", cmd_graph)
    p.add_argument("action", choices=["status", "refresh", "context"])
    p.add_argument("project_dir")
    p.add_argument("--symbol", default=None)
    p.add_argument("--max-bytes", type=int, default=8000)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


if __name__ == "__main__":
    sys.exit(main())
