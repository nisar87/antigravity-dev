#!/usr/bin/env python3
"""Process control and diagnostics CLI for agy-guard and plugin-launched agy."""

import sys
sys.dont_write_bytecode = True

import argparse
import ctypes
import datetime
import getpass
import glob
import importlib
import io
import json
import math
import os
import pathlib
import subprocess
import time
from collections import defaultdict


PS_LIST_CMD = (
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
    "Get-CimInstance Win32_Process | "
    "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,"
    "@{N='CreationDate';E={if($_.CreationDate){$_.CreationDate.ToUniversalTime().ToString('o')}else{$null}}} | "
    "ConvertTo-Json -Compress"
)


def _is_test_mode():
    return os.environ.get("AGYCTL_TEST") == "1"


def _is_windows():
    if _is_test_mode():
        fake_plat = os.environ.get("AGYCTL_FAKE_PLATFORM", "").strip().lower()
        if fake_plat:
            return fake_plat in ("win32", "windows", "nt")
    return sys.platform == "win32"


def is_elevated_admin():
    """Return True if the current process has elevated administrator privileges on Windows."""
    if _is_test_mode():
        override = os.environ.get("AGYCTL_TEST_ELEVATED", "").strip()
        if override in ("0", "1"):
            return override == "1"
    if not _is_windows():
        return False
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        a32 = ctypes.windll.advapi32
        s32 = ctypes.windll.shell32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        a32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        a32.OpenProcessToken.restype = wintypes.BOOL
        a32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ]
        a32.GetTokenInformation.restype = wintypes.BOOL
        is_admin = bool(s32.IsUserAnAdmin())
        h_tok = wintypes.HANDLE()
        elevated = False
        if a32.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(h_tok)):
            try:
                elev = wintypes.DWORD(0)
                ret_len = wintypes.DWORD(0)
                if a32.GetTokenInformation(h_tok, 20, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)):
                    elevated = bool(elev.value)
            finally:
                k32.CloseHandle(h_tok)
        return elevated or is_admin
    except Exception:
        return False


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
        exepath = item.get("ExecutablePath") or ""
    else:
        pid = item.get("pid")
        ppid = item.get("ppid", 0)
        cdate = item.get("creation_date") or item.get("created_utc")
        name = item.get("name") or ""
        cmdline = item.get("command_line") or item.get("cmdline") or ""
        exepath = item.get("executable_path") or item.get("path") or ""
    if pid is None:
        return None
    return {
        "pid": int(pid),
        "ppid": int(ppid) if ppid is not None else 0,
        "name": name,
        "command_line": cmdline,
        "executable_path": exepath,
        "creation_date": cdate,
        "creation_ts": parse_iso_utc(cdate),
    }


def list_processes(timeout=None):
    override = os.environ.get("AGYCTL_PROCS_JSON", "").strip() if _is_test_mode() else ""
    if override:
        if os.path.isfile(override):
            with open(override, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        else:
            data = json.loads(override)
        if isinstance(data, dict):
            data = [data]
        return [p for p in (_normalize_proc_entry(i) for i in data if isinstance(i, dict)) if p is not None]

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", PS_LIST_CMD],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("powershell process listing timed out after {}s".format(timeout))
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
    raw = os.environ.get("AGYCTL_SELF_PID", "").strip() if _is_test_mode() else ""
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
    names = ("AGYCTL_RUNS_DIR", "AGENT_MCP_RUN_DIR") if _is_test_mode() else ("AGENT_MCP_RUN_DIR",)
    for name in names:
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


def _collect_live_run_state(args, proj_cand, procs, by_pid, children_by_ppid):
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
    proj_norm = os.path.normcase(os.path.abspath(proj_cand or os.getcwd()))
    running_guard_states = []
    for gpath, gst in load_guard_state_files():
        if gst.get("state") != "running":
            continue
        gcwd = gst.get("cwd")
        if gcwd and os.path.normcase(os.path.abspath(gcwd)) != proj_norm:
            continue
        gpid = gst.get("guard_pid")
        gstart = parse_iso_utc(gst.get("started_utc"))
        if isinstance(gpid, int) and _is_guard_proc_alive(gpid, gstart, by_pid):
            running_guard_states.append({
                "guard_pid": gpid,
                "state_file": redact_home(gpath),
                "started_utc": gst.get("started_utc"),
                "cwd": redact_home(gcwd or ""),
            })
    return {
        "guards": guards,
        "plugin_agy": plugin_agy,
        "live_records": live_records,
        "stale_records": stale_records,
        "running_guard_states": running_guard_states,
        "stale_mcp": stale_mcp,
        "mcp_age_status": mcp_age_status,
    }


def cmd_preflight(args):
    procs = list_processes()
    by_pid, children_by_ppid = build_process_index(procs)
    proj_arg = getattr(args, "project_dir", None)
    lock_proj = None
    if proj_arg:
        lock_proj = norm_project(proj_arg)
    else:
        cwd_wf = find_workflow_root(os.getcwd())
        if cwd_wf and os.path.isfile(supervisor_lock_path(cwd_wf)):
            lock_proj = cwd_wf
    if lock_proj:
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, lock_proj, procs=procs)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": lock_proj}, rc_lock, err_lock)
    state = _collect_live_run_state(args, getattr(args, "project_dir", None) or os.getcwd(), procs, by_pid, children_by_ppid)
    guards = state["guards"]
    plugin_agy = state["plugin_agy"]
    live_records = state["live_records"]
    stale_records = state["stale_records"]
    running_guard_states = state["running_guard_states"]
    stale_mcp = state["stale_mcp"]
    mcp_age_status = state["mcp_age_status"]
    ok = (not guards) and (not plugin_agy) and (not live_records) and (not stale_mcp) and (not running_guard_states)
    out_obj = {
        "ok": ok,
        "agy_guards": guards,
        "plugin_agy": plugin_agy,
        "live_run_records": live_records,
        "stale_run_records": stale_records,
        "running_guard_states": running_guard_states,
        "stale_mcp_servers": stale_mcp,
    }
    if mcp_age_status == "skipped":
        out_obj["mcp_age_check"] = "skipped"
    if stale_mcp:
        out_obj["action"] = "restart_claude"
        out_obj["restart_reason"] = "MCP server started before setup"
    print(json.dumps(out_obj, indent=2))
    return 0 if ok else 3


def _format_preflight_all_summary(res):
    git_obj = res.get("git") or {}
    head_short = (git_obj.get("head") or "-")[:12]
    dirty = git_obj.get("dirty")
    git_str = "not_a_repo" if not git_obj.get("is_repo") else (
        "DANGEROUS: " + "; ".join(git_obj.get("config_problems") or [])
        if git_obj.get("config_problems")
        else f"HEAD {head_short} ({'clean' if dirty == 0 else f'{dirty} dirty'})"
    )
    prot = res.get("protected_files") or {}
    prot_str = " ".join(f"{k}={v or 'none'}" for k, v in sorted(prot.items())) or "none"
    if res.get("protected_changed"):
        prot_str += " [CHANGED]"
    live = res.get("live_runs") or {}
    live_str = (
        f"guards={live.get('guards', 0)} agy={live.get('plugin_agy', 0)} "
        f"foreign={live.get('foreign_agy', 0)} runs={live.get('live_records', 0)} "
        f"guard_states={live.get('running_guard_states', 0)} stale_mcp={live.get('stale_mcp', 0)}"
    )
    genv = res.get("guard_env") or {}
    genv_str = "valid" if genv.get("ok") else str(genv.get("code") or genv.get("reason") or "invalid")
    qgate = res.get("quota_gate") or {}
    if not qgate:
        q_str = "not_checked"
    elif qgate.get("blocked"):
        q_str = f"blocked ({qgate.get('reason')}; reset={qgate.get('resume_after_utc') or 'unknown'})"
    else:
        q_str = f"ok (pool={qgate.get('pool')}, min={qgate.get('min_remaining')}, reserve={qgate.get('reserve')})"
    lock_obj = res.get("supervisor_lock") or {}
    lock_str = "ok" if lock_obj.get("ok") else str(lock_obj.get("error") or "blocked")
    status_line = "preflight-all: OK" if res.get("ok") else f"preflight-all: BLOCKED - {res.get('reason')}"
    lines = [
        status_line,
        f"project: {redact_home(res.get('project') or '')}",
        f"model: {res.get('model') or '-'}",
        f"lock: {lock_str}",
        f"git: {git_str}",
        f"protected: {prot_str}",
        f"live: {live_str}",
        f"guard_env: {genv_str}",
        f"quota: {q_str}",
    ]
    return lines[:15]


def _preflight_all_return(res, rc, reason=None):
    if reason:
        res["ok"] = False
        res["reason"] = reason
        res["next_step"] = reason
    summary_lines = _format_preflight_all_summary(res)
    res["summary"] = "\n".join(summary_lines)
    print(json.dumps(res, separators=(",", ":"), ensure_ascii=False))
    print(res["summary"], file=sys.stderr)
    return rc


def cmd_preflight_all(args):
    proj = norm_project(args.project_dir)
    model = str(args.model or "").strip()
    res = {
        "ok": False,
        "project": proj,
        "model": model,
        "reason": None,
        "supervisor_lock": {"ok": False},
        "git": {"is_repo": os.path.exists(os.path.join(proj, ".git")), "config_problems": []},
        "protected_files": {},
        "protected_changed": False,
        "live_runs": {},
        "guard_env": {"ok": False},
        "quota_gate": {},
    }
    if not os.path.isdir(proj):
        return _preflight_all_return(res, 2, f"project directory does not exist: {redact_home(proj)}")
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        return _preflight_all_return(res, 9, dd_err)

    try:
        procs = list_processes()
    except Exception as exc:
        return _preflight_all_return(res, 9, f"could not inspect running processes: {exc}")
    by_pid, children_by_ppid = build_process_index(procs)

    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj, procs=procs)
    res["supervisor_lock"] = {"ok": bool(ok_lock), "error": err_lock}
    if not ok_lock:
        return _preflight_all_return(res, rc_lock, err_lock)

    is_repo = res["git"]["is_repo"]
    bad_git = git_config_problems(proj) if is_repo else []
    res["git"]["config_problems"] = bad_git
    if bad_git:
        return _preflight_all_return(res, 9, "dangerous git config: " + "; ".join(bad_git))

    if is_repo:
        rc_h, so_h, _ = git(proj, "rev-parse", "HEAD")
        rc_s, so_s, _ = git(proj, "status", "--porcelain")
        status_lines = [l for l in so_s.splitlines() if l.strip()] if rc_s == 0 else []
        res["git"]["head"] = so_h.strip() if rc_h == 0 else None
        res["git"]["dirty"] = len(status_lines)
        res["git"]["status"] = status_lines[:20]

    prot = protected_hashes(proj)
    res["protected_files"] = prot
    st = read_json(state_file(proj))
    if isinstance(st, dict) and isinstance(st.get("protected_baseline"), dict):
        base = st["protected_baseline"]
        changed_prot = [k for k, v in prot.items() if base.get(k) != v]
        res["protected_changed"] = bool(changed_prot)
        if changed_prot:
            return _preflight_all_return(
                res, 9, "protected file changed since baseline: " + ", ".join(changed_prot)
            )

    live_state = _collect_live_run_state(args, proj, procs, by_pid, children_by_ppid)
    foreign_agy = find_foreign_unguarded_agy(procs, by_pid)
    res["live_runs"] = {
        "guards": len(live_state["guards"]),
        "plugin_agy": len(live_state["plugin_agy"]),
        "foreign_agy": len(foreign_agy),
        "live_records": len(live_state["live_records"]),
        "running_guard_states": len(live_state["running_guard_states"]),
        "stale_mcp": len(live_state["stale_mcp"]),
    }
    if (
        live_state["guards"]
        or live_state["plugin_agy"]
        or live_state["live_records"]
        or live_state["running_guard_states"]
    ):
        return _preflight_all_return(
            res,
            3,
            "live agy/agy-guard process or active run detected; wait for completion or reap before dispatching.",
        )

    fail = _evaluate_pre_dispatch_platform_and_incidents(args)
    if fail is not None:
        res["guard_env"] = {"ok": False, "code": fail[1], "reason": fail[0]}
        return _preflight_all_return(res, 9 if fail[1] != "non_windows" else 2, fail[0])

    fail = _evaluate_pre_dispatch_env_and_model(args, model)
    if fail is not None:
        res["guard_env"] = {"ok": False, "code": fail[1], "reason": fail[0]}
        rc_fail = 6 if fail[1] in ("missing_model", "disallowed_model", "invalid_model") else 9
        return _preflight_all_return(res, rc_fail, fail[0])

    fail = _evaluate_pre_dispatch_procs(args, procs, by_pid, children_by_ppid)
    if fail is not None:
        res["guard_env"] = {"ok": False, "code": fail[1], "reason": fail[0]}
        return _preflight_all_return(res, 9, fail[0])

    if live_state["stale_mcp"]:
        msg = "MCP server started before setup/repair; restart Claude Desktop / Claude Code before dispatching."
        res["guard_env"] = {"ok": False, "code": "stale_mcp_server", "reason": msg}
        return _preflight_all_return(res, 9, msg)

    res["guard_env"] = {"ok": True, "code": "ok"}

    qres, qfail = _evaluate_pre_dispatch_quota(args, model, short_hook_usage=False)
    if qfail is not None:
        res["quota_gate"] = qfail[2] if isinstance(qfail[2], dict) else {"blocked": True, "reason": qfail[1]}
        return _preflight_all_return(res, 8, qfail[0])

    res["quota_gate"] = qres["gate"]
    res["ok"] = True
    return _preflight_all_return(res, 0)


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
import uuid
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


def iso_us(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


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


PLUGIN_DATA_DIR_ERROR = "plugin data folder not found; run repair"


class PluginDataDirError(RuntimeError):
    """Raised when running from a plugin cache whose data dir cannot be resolved."""


def _script_path():
    return os.path.abspath(__file__)


def _parse_plugin_cache_location(script_path=None):
    """Inspect script_path for Claude plugin cache layout:
    <cfg>/plugins/cache/<marketplace>/antigravity-dev/<version>/tools/agyctl.py
    """
    sp = os.path.abspath(script_path or _script_path())
    parts = pathlib.PurePath(sp).parts
    parts_lower = [p.lower() for p in parts]
    matches = [
        i for i in range(len(parts_lower) - 1)
        if parts_lower[i] == "plugins" and parts_lower[i + 1] == "cache"
    ]
    if not matches:
        return {"is_plugin_cache": False}
    idx = matches[-1]
    tail = parts[idx + 2:]
    tail_lower = parts_lower[idx + 2:]
    if (
        len(tail) != 5
        or not tail[0].strip()
        or tail_lower[1] != "antigravity-dev"
        or not tail[2].strip()
        or tail_lower[3] != "tools"
        or idx < 1
    ):
        return {"is_plugin_cache": True, "ambiguous": True}
    cfg_dir = os.path.join(*parts[:idx])
    plugin_root = os.path.join(*parts[:idx + 5])
    return {
        "is_plugin_cache": True,
        "ambiguous": False,
        "cfg_dir": os.path.abspath(cfg_dir),
        "marketplace": tail[0],
        "plugin_name": tail[1],
        "version": tail[2],
        "plugin_root": os.path.abspath(plugin_root),
    }


def _installed_plugins_confirms_plugin(cfg_dir, plugin_name, marketplace, plugin_root):
    ip_path = os.path.join(cfg_dir, "plugins", "installed_plugins.json")
    data = read_json(ip_path, None)
    if not isinstance(data, dict):
        return False
    plugins_map = data.get("plugins", data)
    if not isinstance(plugins_map, dict):
        return False
    plugin_id = f"{plugin_name}@{marketplace}"
    entries = plugins_map.get(plugin_id)
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list) or not entries:
        return False
    norm_root = os.path.normcase(os.path.abspath(plugin_root))
    saw_install_path = False
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        ip = (ent.get("installPath") or "").strip()
        if ip:
            saw_install_path = True
            if os.path.normcase(os.path.abspath(ip)) == norm_root:
                return True
    return not saw_install_path


def resolve_data_dir_info(args=None, script_path=None):
    """Resolve data dir and provenance in strict precedence order."""
    for src_name, cand in (
        ("AGYCTL_DATA_DIR", os.environ.get("AGYCTL_DATA_DIR")),
        ("--data-dir", getattr(args, "data_dir", None)),
        ("CLAUDE_PLUGIN_DATA", os.environ.get("CLAUDE_PLUGIN_DATA")),
    ):
        if cand and str(cand).strip():
            resolved = os.path.abspath(str(cand).strip())
            return {
                "path": resolved,
                "source": src_name,
                "is_plugin_cache": False,
                "exists": os.path.isdir(resolved),
                "confirmed": True,
                "ambiguous": False,
                "error": None,
            }

    cache_info = _parse_plugin_cache_location(script_path=script_path)
    if not cache_info.get("is_plugin_cache"):
        home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        standalone = os.path.abspath(os.path.join(home, ".antigravity-dev"))
        return {
            "path": standalone,
            "source": "standalone",
            "is_plugin_cache": False,
            "exists": os.path.isdir(standalone),
            "confirmed": True,
            "ambiguous": False,
            "error": None,
        }

    if cache_info.get("ambiguous"):
        return {
            "path": None,
            "source": "plugin_cache_ambiguous",
            "is_plugin_cache": True,
            "exists": False,
            "confirmed": False,
            "ambiguous": True,
            "error": PLUGIN_DATA_DIR_ERROR,
        }

    marketplace = cache_info["marketplace"]
    plugin_name = cache_info["plugin_name"]
    plugin_root = cache_info["plugin_root"]
    folder_name = f"{plugin_name}-{marketplace}"
    cfg_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    cfg_dir = os.path.abspath(cfg_env) if cfg_env else cache_info["cfg_dir"]
    derived = os.path.abspath(os.path.join(cfg_dir, "plugins", "data", folder_name))
    exists = os.path.isdir(derived)
    listed = _installed_plugins_confirms_plugin(cfg_dir, plugin_name, marketplace, plugin_root)
    confirmed = exists or listed
    err = PLUGIN_DATA_DIR_ERROR if (not confirmed or not exists) else None
    return {
        "path": derived if confirmed else None,
        "candidate_path": derived,
        "source": "plugin_cache",
        "is_plugin_cache": True,
        "exists": exists,
        "listed_in_installed_plugins": listed,
        "confirmed": confirmed,
        "ambiguous": False,
        "error": err,
    }


def _check_plugin_data_dir_ready(args):
    """Return None if data_dir is ready for guard checks, else a plain error string."""
    info = resolve_data_dir_info(args)
    if info["is_plugin_cache"] and (info["ambiguous"] or not info["confirmed"] or not info["exists"]):
        return info.get("error") or PLUGIN_DATA_DIR_ERROR
    return None


def data_dir(args=None):
    info = resolve_data_dir_info(args)
    if info["is_plugin_cache"] and (info["ambiguous"] or not info["confirmed"] or not info["path"]):
        raise PluginDataDirError(info.get("error") or PLUGIN_DATA_DIR_ERROR)
    return info["path"]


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


SAFE_SESSION_ENV_KEYS = (
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_SESSION_ID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_TASK_ID",
)
SENSITIVE_ENV_FRAGMENTS = (
    "TOKEN", "KEY", "SECRET", "AUTH", "PASSWORD", "PASS", "COOKIE", "CREDENTIAL", "OAUTH", "BEARER",
)


def projects_registry_path(args):
    return os.path.join(data_dir(args), "projects.json")


class _MutexGuard:
    """Cross-process mutex on Windows (CreateMutexW) with exclusive-file fallback."""

    def __init__(self, key_path, prefix="AgyDevSupLock-", timeout=10.0):
        self.key_path = os.path.abspath(key_path)
        self.prefix = prefix
        self.timeout = timeout
        self._handle = None
        self._fallback_path = None

    def __enter__(self):
        if os.name == "nt":
            try:
                k32 = ctypes.windll.kernel32
                ns = (os.environ.get("AGY_GUARD_LOCK_NAMESPACE") or "").strip()
                ns_part = (ns + "-") if ns else ""
                mname = "Local\\{}{}{}".format(ns_part, self.prefix, workspace_key(self.key_path))
                h = k32.CreateMutexW(None, False, mname)
                if h:
                    rc = k32.WaitForSingleObject(h, int(max(1.0, self.timeout) * 1000))
                    if rc in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
                        self._handle = h
                        return self
                    k32.CloseHandle(h)
            except Exception:
                pass
        # Fallback exclusive create lock file
        base = os.path.dirname(self.key_path) if os.path.isfile(self.key_path) else self.key_path
        if not os.path.isdir(base):
            os.makedirs(base, exist_ok=True)
        fpath = os.path.join(base, ".{}-{}.claiming".format(self.prefix.lower(), workspace_key(self.key_path)))
        deadline = time.monotonic() + max(1.0, self.timeout)
        while True:
            try:
                fd = os.open(fpath, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("ascii"))
                finally:
                    os.close(fd)
                self._fallback_path = fpath
                return self
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("timed out waiting for lock mutex: {}".format(fpath))
                time.sleep(0.01)

    def __exit__(self, _exc_type, _exc_val, _exc_tb):
        if self._handle is not None:
            try:
                k32 = ctypes.windll.kernel32
                k32.ReleaseMutex(self._handle)
                k32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
        if self._fallback_path:
            try:
                os.unlink(self._fallback_path)
            except OSError:
                pass
            self._fallback_path = None


def load_projects_registry(args):
    p = projects_registry_path(args)
    data = read_json(p, {}) or {}
    if not isinstance(data, dict):
        return {"schema": 1, "projects": []}
    raw = data.get("projects")
    out_list = []
    seen = set()
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            np = norm_project(item["path"])
            key = os.path.normcase(np)
            if key in seen:
                continue
            seen.add(key)
            out_list.append({"path": np, "last_used_utc": item.get("last_used_utc")})
    return {"schema": 1, "projects": out_list}


def register_project(args, proj):
    proj = norm_project(proj)
    reg_path = projects_registry_path(args)
    os.makedirs(os.path.dirname(reg_path), exist_ok=True)
    with _MutexGuard(reg_path, prefix="AgyDevProjReg-"):
        reg = load_projects_registry(args)
        key = os.path.normcase(proj)
        now_s = iso(now_utc())
        updated = False
        for item in reg["projects"]:
            if os.path.normcase(item["path"]) == key:
                item["path"] = proj
                item["last_used_utc"] = now_s
                updated = True
                break
        if not updated:
            reg["projects"].append({"path": proj, "last_used_utc": now_s})
        atomic_write_text(reg_path, json.dumps(reg, indent=2, ensure_ascii=False) + "\n")


def known_project_paths(args):
    seen = set()
    paths = []
    for item in load_projects_registry(args).get("projects") or []:
        p = norm_project(item["path"])
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            paths.append(p)
    proj_mirror_root = os.path.join(data_dir(args), "projects")
    if os.path.isdir(proj_mirror_root):
        for sp in sorted(glob.glob(os.path.join(proj_mirror_root, "*", "state.json"))):
            st = read_json(sp, {}) or {}
            p = st.get("project") if isinstance(st, dict) else None
            if isinstance(p, str) and p.strip():
                np = norm_project(p)
                k = os.path.normcase(np)
                if k not in seen:
                    seen.add(k)
                    paths.append(np)
    return paths


def supervisor_lock_path(proj):
    return os.path.join(wf_dir(norm_project(proj)), "supervisor.lock")


def _collect_session_env():
    present = []
    values = {}
    for k in sorted(os.environ.keys()):
        ku = k.upper()
        if any(frag in ku for frag in SENSITIVE_ENV_FRAGMENTS):
            continue
        if k in SAFE_SESSION_ENV_KEYS:
            val = os.environ.get(k)
            if val is not None and str(val).strip():
                present.append(k)
                values[k] = redact_home(str(val))
        elif ku.startswith("CLAUDE_") and any(tok in ku for tok in ("SESSION", "CONVERSATION", "ENTRYPOINT")):
            val = os.environ.get(k)
            if val is not None and str(val).strip():
                present.append(k)
    return {"present": present, "values": values}


def _resolve_lock_owner(procs=None):
    if procs is None:
        procs = list_processes()
    by_pid, _ = build_process_index(procs)
    spid = _self_pid()
    claude_pid = _find_claude_ancestor_pid(by_pid, spid)
    if claude_pid is not None:
        op = by_pid[claude_pid]
        return {
            "pid": op["pid"],
            "name": op.get("name"),
            "creation_date": op.get("creation_date"),
            "creation_ts": op.get("creation_ts"),
            "kind": "claude_ancestor",
        }, procs, by_pid
    if spid in by_pid and by_pid[spid].get("ppid") in by_pid:
        op = by_pid[by_pid[spid]["ppid"]]
        return {
            "pid": op["pid"],
            "name": op.get("name"),
            "creation_date": op.get("creation_date"),
            "creation_ts": op.get("creation_ts"),
            "kind": "parent_process",
        }, procs, by_pid
    return {
        "pid": os.getppid(),
        "name": None,
        "creation_date": None,
        "creation_ts": None,
        "kind": "ppid_fallback",
    }, procs, by_pid


def _has_valid_creation_ts(rec):
    if not isinstance(rec, dict):
        return False
    ts = rec.get("creation_ts")
    if ts is None or isinstance(ts, bool):
        return False
    try:
        val = float(ts)
    except (TypeError, ValueError):
        return False
    return math.isfinite(val)


def _lock_has_verifiable_owner(lock_data):
    return isinstance(lock_data, dict) and _has_valid_creation_ts(lock_data.get("owner"))


def _identities_match(owner_rec, proc_rec):
    if not _has_valid_creation_ts(owner_rec) or not _has_valid_creation_ts(proc_rec):
        return False
    opid = owner_rec.get("pid")
    ppid = proc_rec.get("pid")
    if not isinstance(opid, int) or isinstance(opid, bool) or opid != ppid:
        return False
    if abs(float(owner_rec["creation_ts"]) - float(proc_rec["creation_ts"])) > 0.001:
        return False
    o_date = owner_rec.get("creation_date")
    p_date = proc_rec.get("creation_date")
    if o_date and p_date and str(o_date) != str(p_date):
        return False
    if owner_rec.get("kind") == "claude_ancestor" and proc_rec.get("kind") != "claude_ancestor":
        if not is_claude_code_process(proc_rec):
            return False
    o_name = owner_rec.get("name")
    p_name = proc_rec.get("name")
    if o_name and p_name and str(o_name).lower() != str(p_name).lower():
        return False
    return True


def _is_lock_live(lock_data, by_pid):
    if not _lock_has_verifiable_owner(lock_data):
        return False
    owner = lock_data["owner"]
    opid = owner.get("pid")
    if not isinstance(opid, int) or isinstance(opid, bool) or opid not in by_pid:
        return False
    return _identities_match(owner, by_pid[opid])


def _live_lock_message(lock_data):
    dt = parse_iso((lock_data or {}).get("acquired_utc")) or parse_iso(((lock_data or {}).get("owner") or {}).get("creation_date"))
    hhmm = dt.astimezone().strftime("%H:%M") if dt else "unknown"
    return "Another Claude session started at {} is already supervising this project. Finish or close it first.".format(hhmm)


def _exclusive_create_and_replace(target_path, text):
    d = os.path.dirname(target_path) or "."
    os.makedirs(d, exist_ok=True)
    rand = hashlib.sha256(os.urandom(16)).hexdigest()[:8]
    tmp = os.path.join(d, ".supervisor.lock.{}.{}.tmp".format(os.getpid(), rand))
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, target_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def acquire_supervisor_lock(args, proj):
    proj = norm_project(proj)
    if not os.path.isdir(proj):
        return {"ok": False, "error": "not a directory", "path": proj}, 2
    os.makedirs(wf_dir(proj), exist_ok=True)
    lpath = supervisor_lock_path(proj)
    with _MutexGuard(proj):
        caller, _procs, by_pid = _resolve_lock_owner()
        if not _has_valid_creation_ts(caller):
            return {
                "ok": False,
                "acquired": False,
                "unresolvable_owner": True,
                "error": "Cannot acquire supervisor lock: unable to determine process creation time for the current session.",
                "lock_path": lpath,
            }, 10
        now_s = iso(now_utc())
        stale_takeover_msg = None
        if os.path.isfile(lpath):
            existing = read_json(lpath)
            if isinstance(existing, dict) and _identities_match(existing.get("owner"), caller):
                updated = dict(existing)
                updated["heartbeat_utc"] = now_s
                updated["session_env"] = _collect_session_env()
                _exclusive_create_and_replace(lpath, json.dumps(updated, indent=2, ensure_ascii=False) + "\n")
                register_project(args, proj)
                return {
                    "ok": True,
                    "acquired": True,
                    "already_owned": True,
                    "took_over_stale": False,
                    "lock_path": lpath,
                    "lock": updated,
                }, 0
            if not _lock_has_verifiable_owner(existing):
                return {
                    "ok": False,
                    "acquired": False,
                    "locked_by_other": True,
                    "unverifiable_owner": True,
                    "error": "Supervisor lock is held by an unverified session (missing owner creation time). Run `agyctl lock release --other --i-understand` if the user explicitly asked to release it.",
                    "lock_path": lpath,
                    "holder": existing if isinstance(existing, dict) else None,
                }, 10
            if isinstance(existing, dict) and _is_lock_live(existing, by_pid):
                msg = _live_lock_message(existing)
                return {
                    "ok": False,
                    "acquired": False,
                    "locked_by_other": True,
                    "error": msg,
                    "lock_path": lpath,
                    "holder": existing,
                }, 10
            prev_pid = ((existing or {}).get("owner") or {}).get("pid") if isinstance(existing, dict) else None
            stale_takeover_msg = (
                "Took over stale supervisor lock (previous session PID {} is no longer running)."
                .format(prev_pid if prev_pid is not None else "unknown")
            )
        lock_doc = {
            "schema": 1,
            "project": proj,
            "owner": caller,
            "session_env": _collect_session_env(),
            "acquired_utc": now_s,
            "heartbeat_utc": now_s,
        }
        _exclusive_create_and_replace(lpath, json.dumps(lock_doc, indent=2, ensure_ascii=False) + "\n")
        register_project(args, proj)
        res = {
            "ok": True,
            "acquired": True,
            "already_owned": False,
            "took_over_stale": stale_takeover_msg is not None,
            "lock_path": lpath,
            "lock": lock_doc,
        }
        if stale_takeover_msg:
            res["message"] = stale_takeover_msg
        return res, 0


def release_supervisor_lock(args, proj, other=False, i_understand=False):
    proj = norm_project(proj)
    lpath = supervisor_lock_path(proj)
    if other and not i_understand:
        return {
            "ok": False,
            "released": False,
            "error": "--other requires --i-understand (never automatic; requires explicit user request)",
            "lock_path": lpath,
        }, 7
    if not os.path.isdir(os.path.dirname(lpath)):
        return {"ok": True, "released": False, "note": "no supervisor lock present", "lock_path": lpath}, 0
    with _MutexGuard(proj):
        if not os.path.isfile(lpath):
            return {"ok": True, "released": False, "note": "no supervisor lock present", "lock_path": lpath}, 0
        existing = read_json(lpath)
        if other and i_understand:
            os.unlink(lpath)
            return {
                "ok": True,
                "released": True,
                "forced_other": True,
                "previous_lock": existing,
                "lock_path": lpath,
            }, 0
        caller, _procs, by_pid = _resolve_lock_owner()
        if isinstance(existing, dict) and _identities_match(existing.get("owner"), caller):
            os.unlink(lpath)
            return {"ok": True, "released": True, "lock_path": lpath}, 0
        if isinstance(existing, dict) and _is_lock_live(existing, by_pid):
            msg = _live_lock_message(existing)
            return {"ok": False, "released": False, "error": msg, "lock_path": lpath}, 10
        return {
            "ok": False,
            "released": False,
            "error": "Lock is owned by another session; pass --other --i-understand only if the user explicitly asked to release it.",
            "lock_path": lpath,
        }, 7


def supervisor_lock_status(args, proj):
    proj = norm_project(proj)
    lpath = supervisor_lock_path(proj)
    if not os.path.isfile(lpath):
        return {
            "ok": True,
            "project": proj,
            "locked": False,
            "live": False,
            "stale": False,
            "owned_by_caller": False,
            "lock_path": lpath,
        }, 0
    caller, _procs, by_pid = _resolve_lock_owner()
    ldata = read_json(lpath)
    verifiable = _lock_has_verifiable_owner(ldata)
    live = _is_lock_live(ldata, by_pid)
    owned = isinstance(ldata, dict) and _identities_match(ldata.get("owner"), caller)
    hb = parse_iso((ldata or {}).get("heartbeat_utc")) if isinstance(ldata, dict) else None
    age_s = round((now_utc() - hb).total_seconds(), 1) if hb else None
    return {
        "ok": True,
        "project": proj,
        "locked": True,
        "live": live,
        "stale": verifiable and not live,
        "verifiable_owner": verifiable,
        "owned_by_caller": owned,
        "heartbeat_age_seconds": age_s,
        "lock": ldata,
        "lock_path": lpath,
    }, 0


def _require_or_refresh_supervisor_lock(args, proj, procs=None):
    proj = norm_project(proj)
    lpath = supervisor_lock_path(proj)
    caller, procs, by_pid = _resolve_lock_owner(procs=procs)
    if os.path.isfile(lpath):
        with _MutexGuard(proj):
            if not os.path.isfile(lpath):
                pass
            else:
                existing = read_json(lpath)
                if isinstance(existing, dict) and _identities_match(existing.get("owner"), caller):
                    updated = dict(existing)
                    updated["heartbeat_utc"] = iso(now_utc())
                    _exclusive_create_and_replace(lpath, json.dumps(updated, indent=2, ensure_ascii=False) + "\n")
                    register_project(args, proj)
                    return True, None, 0
                if not _lock_has_verifiable_owner(existing):
                    return False, "Supervisor lock is held by an unverified session (missing owner creation time). Run `agyctl lock release --other --i-understand` if the user explicitly asked to release it.", 10
                if isinstance(existing, dict) and _is_lock_live(existing, by_pid):
                    return False, _live_lock_message(existing), 10
                return False, "Supervisor lock is stale (previous session no longer running). Run `agyctl lock acquire` to take over.", 10
    simulated_claude = _is_test_mode() and bool(os.environ.get("AGYCTL_PROCS_JSON", "").strip()) and (
        _find_claude_ancestor_pid(by_pid, _self_pid()) is not None
    )
    if not _is_test_mode() or simulated_claude:
        return False, "No supervisor lock held for this project. Run `agyctl lock acquire` first.", 10
    return True, None, 0


def cmd_lock(args):
    proj_raw = getattr(args, "project_dir", None) or os.getcwd()
    proj = norm_project(proj_raw)
    action = args.action
    if action == "acquire":
        res, rc = acquire_supervisor_lock(args, proj)
        if rc == 10:
            return stop_out(res, 10, res["error"])
        if rc == 0 and res.get("message"):
            print(res["message"], file=sys.stderr)
        return out(res, rc)
    if action == "release":
        res, rc = release_supervisor_lock(
            args,
            proj,
            other=bool(getattr(args, "other", False)),
            i_understand=bool(getattr(args, "i_understand", False)),
        )
        if rc == 10:
            return stop_out(res, 10, res["error"])
        return out(res, rc)
    if action == "status":
        res, rc = supervisor_lock_status(args, proj)
        return out(res, rc)
    return out({"ok": False, "error": "unknown lock action"}, 2)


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


def guard_runs_dir():
    override = os.environ.get("AGY_GUARD_STATE_DIR", "").strip()
    if override:
        return os.path.expanduser(override)
    return os.path.join(os.path.expanduser("~"), ".antigravity-dev", "guard-runs")


def load_guard_state_files():
    gdir = guard_runs_dir()
    out_list = []
    if not os.path.isdir(gdir):
        return out_list
    for path in sorted(glob.glob(os.path.join(gdir, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                out_list.append((path, data))
        except Exception:
            pass
    return out_list


def _is_guard_proc_alive(guard_pid, guard_start_ts, by_pid):
    proc = by_pid.get(guard_pid)
    if not proc or not is_agy_guard(proc):
        return False
    p_ts = proc.get("creation_ts")
    if guard_start_ts is not None and p_ts is not None:
        if abs(p_ts - guard_start_ts) > 120.0:
            return False
    return True


def _parent_chain_reaches(pid, target_pid, by_pid, guard_start_ts):
    cur = pid
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        proc = by_pid.get(cur)
        if not proc:
            return False
        if guard_start_ts is not None and proc.get("creation_ts") is not None:
            if proc["creation_ts"] + 5.0 < guard_start_ts:
                return False
        ppid = proc.get("ppid")
        if ppid == target_pid:
            return True
        if not ppid or ppid == cur:
            return False
        cur = ppid
    return False


def _has_live_guard_descendants(guard_pid, guard_start_ts, guard_ended_ts, child_pid, guard_alive, procs, by_pid, children_by_ppid):
    if guard_alive:
        tree = build_descendant_tree(guard_pid, by_pid, children_by_ppid, min_creation_ts=guard_start_ts)
        if flatten_tree_pids(tree):
            return True
    for p in procs:
        pid = p["pid"]
        if pid == guard_pid:
            continue
        p_ts = p.get("creation_ts")
        if guard_start_ts is not None and p_ts is not None and p_ts + 5.0 < guard_start_ts:
            continue
        if guard_ended_ts is not None and p_ts is not None and p_ts > guard_ended_ts + 2.0:
            continue
        if p.get("ppid") == guard_pid:
            return True
        if (is_plugin_agy(p) or (p.get("name") or "").lower() == "agy.exe") and _parent_chain_reaches(pid, guard_pid, by_pid, guard_start_ts):
            return True
        if isinstance(child_pid, int) and pid == child_pid:
            if guard_start_ts is None or p_ts is None or abs(p_ts - guard_start_ts) <= 120.0:
                if (p.get("name") or "").lower() in ("agy.exe", "python.exe", "cmd.exe", "powershell.exe"):
                    return True
    return False


def _wait_for_pid_exit(pid, timeout_s):
    """Wait on a Windows process handle with WaitForSingleObject; return True if exited, False if still alive, None if unavailable."""
    if sys.platform != "win32":
        return None
    if _is_test_mode() and os.environ.get("AGYCTL_PROCS_JSON", "").strip():
        return None
    try:
        k32 = ctypes.windll.kernel32
        SYNCHRONIZE = 0x00100000
        h = k32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if not h:
            return None
        try:
            ms = max(1, int(min(timeout_s, 3600.0) * 1000))
            rc_w = k32.WaitForSingleObject(h, ms)
            return rc_w == 0
        finally:
            k32.CloseHandle(h)
    except Exception:
        return None


def await_run_core(run_id=None, guard_pid=None, max_wait=3900.0, poll_interval=None):
    stability_window = float(os.environ.get("AGYCTL_STDOUT_STABLE_SECONDS", "3.0")) if _is_test_mode() else 3.0
    if poll_interval is None:
        poll_interval = float(os.environ.get("AGYCTL_AWAIT_POLL_SECONDS", "0.5")) if _is_test_mode() else 0.5
    poll_interval = max(0.01, float(poll_interval))

    wrapper_rec = None
    wrapper_cwd = None
    wrapper_start_ts = None
    stdout_path = None
    advisory_wrapper = None

    if run_id:
        rpath = resolve_record_path(run_id)
        if os.path.isfile(rpath):
            try:
                with open(rpath, "r", encoding="utf-8") as fh:
                    wrapper_rec = json.load(fh)
            except Exception as exc:
                if guard_pid is None:
                    return {"ok": False, "status": "unknown", "run_id": run_id, "auditable": False, "error": "failed to read run record: {}".format(exc)}, 9
        elif guard_pid is None:
            return {"ok": False, "status": "unknown", "run_id": run_id, "auditable": False, "error": "run record not found"}, 9

        if isinstance(wrapper_rec, dict):
            argv = wrapper_rec.get("argv")
            argv0 = argv[0] if isinstance(argv, list) and argv else ""
            if argv0 and os.path.basename(str(argv0)).lower() != "agy-guard.exe":
                return {
                    "ok": False,
                    "status": "unknown",
                    "bypass": True,
                    "guard_active": False,
                    "run_id": wrapper_rec.get("run_id") or run_id,
                    "argv0": redact_home(str(argv0)),
                    "auditable": False,
                    "error": "guard bypassed: argv[0] is not agy-guard.exe",
                }, 9
            if guard_pid is None:
                guard_pid = wrapper_rec.get("pid")
            wrapper_cwd = wrapper_rec.get("cwd")
            raw_start = wrapper_rec.get("started_at") or wrapper_rec.get("started_at_utc") or wrapper_rec.get("created_at")
            wrapper_start_ts = float(raw_start) if isinstance(raw_start, (int, float)) else parse_iso_utc(raw_start)
            stdout_path = wrapper_rec.get("stdout_path")
            advisory_wrapper = {
                "state": wrapper_rec.get("state"),
                "exit_code": wrapper_rec.get("exit_code"),
                "ended_at": wrapper_rec.get("ended_at"),
            }

    if not isinstance(guard_pid, int):
        return {"ok": False, "status": "unknown", "run_id": run_id, "auditable": False, "error": "no integer guard_pid available", "advisory_wrapper": advisory_wrapper}, 9

    gpath = os.path.join(guard_runs_dir(), "{}.json".format(guard_pid))
    deadline = time.monotonic() + max(0.0, float(max_wait))
    last_sig = None
    last_sig_change = None
    observed_discrepancy = None

    def _read_and_validate_guard_state():
        gs = None
        if os.path.isfile(gpath):
            try:
                with open(gpath, "r", encoding="utf-8") as fh:
                    gs = json.load(fh)
            except Exception:
                gs = None
        if isinstance(gs, dict):
            g_cwd = gs.get("cwd")
            if wrapper_cwd and g_cwd:
                if os.path.normcase(os.path.abspath(wrapper_cwd)) != os.path.normcase(os.path.abspath(g_cwd)):
                    return None, None, {
                        "ok": False,
                        "status": "unknown",
                        "run_id": run_id,
                        "guard_pid": guard_pid,
                        "auditable": False,
                        "error": "guard state cwd mismatch",
                        "advisory_wrapper": advisory_wrapper,
                    }
            gs_start = parse_iso_utc(gs.get("started_utc"))
            if wrapper_start_ts is not None and gs_start is not None:
                if abs(gs_start - wrapper_start_ts) > 120.0:
                    return None, None, {
                        "ok": False,
                        "status": "unknown",
                        "run_id": run_id,
                        "guard_pid": guard_pid,
                        "auditable": False,
                        "error": "guard state start time mismatch (>120s)",
                        "advisory_wrapper": advisory_wrapper,
                    }
            return gs, gs_start, None
        return None, wrapper_start_ts, None

    while True:
        g_state, g_start_ts, err_obj = _read_and_validate_guard_state()
        if err_obj is not None:
            return err_obj, 9

        procs = list_processes()
        if not isinstance(g_state, dict) or g_state.get("state") == "running":
            # Re-read after list_processes() in case agy-guard exited while listing processes.
            g_state2, g_start_ts2, err_obj2 = _read_and_validate_guard_state()
            if err_obj2 is not None:
                return err_obj2, 9
            if isinstance(g_state2, dict):
                g_state, g_start_ts = g_state2, g_start_ts2

        by_pid, children_by_ppid = build_process_index(procs)
        guard_alive = _is_guard_proc_alive(guard_pid, g_start_ts, by_pid)
        g_ended_utc = g_state.get("ended_utc") if isinstance(g_state, dict) else None
        g_ended_ts = parse_iso_utc(g_ended_utc)
        g_child_pid = g_state.get("child_pid") if isinstance(g_state, dict) else None
        descendants_alive = _has_live_guard_descendants(
            guard_pid, g_start_ts, g_ended_ts, g_child_pid, guard_alive, procs, by_pid, children_by_ppid
        )

        stdout_stable = True
        if stdout_path and os.path.isfile(stdout_path):
            try:
                st = os.stat(stdout_path)
                sig = (st.st_size, st.st_mtime_ns)
            except OSError:
                sig = None
            if sig != last_sig:
                last_sig = sig
                last_sig_change = time.monotonic()
            if stability_window > 0.0 and last_sig_change is not None:
                stdout_stable = (time.monotonic() - last_sig_change) >= stability_window

        w_state = (advisory_wrapper or {}).get("state")
        w_exit = (advisory_wrapper or {}).get("exit_code")
        wrapper_says_done = isinstance(w_state, str) and w_state.lower() in ("finished", "completed", "exited", "done")
        g_status = g_state.get("state") if isinstance(g_state, dict) else None
        g_exit_code = g_state.get("exit_code") if isinstance(g_state, dict) else None
        discrepancy = None
        if wrapper_says_done and (guard_alive or descendants_alive or g_status == "running"):
            discrepancy = "stale_record: wrapper recorded state={} exit_code={} while guard pid {} is still running".format(
                w_state, w_exit, guard_pid
            )
            observed_discrepancy = discrepancy

        if isinstance(g_state, dict):
            valid_exit = isinstance(g_exit_code, int) and not isinstance(g_exit_code, bool)
            if g_status in ("cancelled", "killed") and g_ended_ts is not None and not guard_alive and not descendants_alive:
                ret = {
                    "ok": True,
                    "status": "cancelled",
                    "exit_code": g_exit_code if valid_exit else None,
                    "guard_pid": guard_pid,
                    "run_id": run_id or g_state.get("run_id"),
                    "ended_utc": g_ended_utc,
                    "auditable": True,
                    "advisory_wrapper": advisory_wrapper,
                }
                if observed_discrepancy:
                    ret["discrepancy"] = observed_discrepancy
                return ret, 0
            if g_status == "exited" and valid_exit and g_ended_ts is not None and not guard_alive and not descendants_alive and stdout_stable:
                final_status = "timed_out" if g_exit_code == 124 else "complete"
                ret = {
                    "ok": True,
                    "status": final_status,
                    "exit_code": g_exit_code,
                    "guard_pid": guard_pid,
                    "run_id": run_id or g_state.get("run_id"),
                    "ended_utc": g_ended_utc,
                    "auditable": True,
                    "advisory_wrapper": advisory_wrapper,
                }
                if observed_discrepancy:
                    ret["discrepancy"] = observed_discrepancy
                return ret, 0
            if not guard_alive and not descendants_alive:
                if g_status == "running":
                    return {
                        "ok": False,
                        "status": "crashed",
                        "exit_code": None,
                        "guard_pid": guard_pid,
                        "run_id": run_id or g_state.get("run_id"),
                        "auditable": False,
                        "error": "guard process gone while state=running",
                        "advisory_wrapper": advisory_wrapper,
                    }, 3
                if g_status == "exited" and not valid_exit:
                    return {
                        "ok": False,
                        "status": "crashed",
                        "exit_code": None,
                        "guard_pid": guard_pid,
                        "run_id": run_id or g_state.get("run_id"),
                        "auditable": False,
                        "error": "guard exited without integer exit_code",
                        "advisory_wrapper": advisory_wrapper,
                    }, 3
                if g_status == "exited" and valid_exit and g_ended_ts is None:
                    err_msg = "guard predates 0.10, run repair" if not g_ended_utc else "guard exited without valid ended_utc"
                    res_obj = {
                        "ok": False,
                        "status": "crashed",
                        "exit_code": None,
                        "guard_pid": guard_pid,
                        "run_id": run_id or g_state.get("run_id"),
                        "auditable": False,
                        "error": err_msg,
                        "advisory_wrapper": advisory_wrapper,
                    }
                    if not g_ended_utc:
                        res_obj["next_step"] = "guard predates 0.10: run antigravity-dev repair"
                    return res_obj, 3

        now_m = time.monotonic()
        if now_m >= deadline:
            if not isinstance(g_state, dict):
                return {
                    "ok": False,
                    "status": "unknown",
                    "guard_pid": guard_pid,
                    "run_id": run_id,
                    "auditable": False,
                    "error": "no guard state file found",
                    "advisory_wrapper": advisory_wrapper,
                }, 9
            if discrepancy:
                return {
                    "ok": False,
                    "status": "stale_record",
                    "running": True,
                    "guard_pid": guard_pid,
                    "run_id": run_id or g_state.get("run_id"),
                    "discrepancy": discrepancy,
                    "auditable": False,
                    "advisory_wrapper": advisory_wrapper,
                }, 3
            return {
                "ok": False,
                "status": "running",
                "running": True,
                "guard_pid": guard_pid,
                "run_id": run_id or g_state.get("run_id"),
                "stdout_growing": not stdout_stable,
                "auditable": False,
                "advisory_wrapper": advisory_wrapper,
            }, 3

        rem_wait = max(0.01, deadline - now_m)
        waited_via_os = False
        if guard_alive:
            wait_res = _wait_for_pid_exit(guard_pid, min(5.0, rem_wait))
            if wait_res is not None:
                waited_via_os = True
        if not waited_via_os:
            time.sleep(min(poll_interval, rem_wait))


def _resolve_await_project(args):
    cand = getattr(args, "project_dir", None)
    if not cand and getattr(args, "run_id", None):
        rpath = resolve_record_path(args.run_id)
        rec = read_json(rpath) if os.path.isfile(rpath) else None
        if isinstance(rec, dict):
            cand = rec.get("cwd")
            if not cand and isinstance(rec.get("pid"), int):
                gs = read_json(os.path.join(guard_runs_dir(), "{}.json".format(rec["pid"])))
                if isinstance(gs, dict):
                    cand = gs.get("cwd")
    elif not cand and getattr(args, "guard_pid", None) is not None:
        gs = read_json(os.path.join(guard_runs_dir(), "{}.json".format(args.guard_pid)))
        if isinstance(gs, dict):
            cand = gs.get("cwd")
    if not cand:
        return None
    wf = find_workflow_root(cand)
    if wf:
        return wf
    np = norm_project(cand)
    if os.path.isfile(supervisor_lock_path(np)):
        return np
    if getattr(args, "project_dir", None):
        return np
    return None


def cmd_await_run(args):
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        return stop_out({"ok": False, "error": dd_err}, 9, dd_err)
    lock_proj = _resolve_await_project(args)
    if lock_proj:
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, lock_proj)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": lock_proj}, rc_lock, err_lock)
    res, rc = await_run_core(
        run_id=args.run_id,
        guard_pid=args.guard_pid,
        max_wait=args.max_wait,
        poll_interval=args.poll_interval,
    )
    if lock_proj and os.path.isfile(supervisor_lock_path(lock_proj)):
        _require_or_refresh_supervisor_lock(args, lock_proj)
    print(json.dumps(res, separators=(",", ":")))
    return rc


def _check_wrapper_guard_disagreement(await_res, wrapper_rec):
    reasons = []
    if await_res.get("discrepancy") or await_res.get("status") == "stale_record":
        reasons.append(str(await_res.get("discrepancy") or "wrapper reported done while guard was still running"))
    if isinstance(wrapper_rec, dict):
        w_state = str(wrapper_rec.get("state") or "").lower()
        w_exit = wrapper_rec.get("exit_code")
        g_status = await_res.get("status")
        g_exit = await_res.get("exit_code")
        if isinstance(w_exit, int) and not isinstance(w_exit, bool) and isinstance(g_exit, int) and w_exit != g_exit:
            reasons.append(f"wrapper exit_code={w_exit} != guard exit_code={g_exit}")
        if w_state in ("finished", "completed", "exited", "done") and g_status in ("crashed", "cancelled", "running", "stale_record"):
            reasons.append(f"wrapper state={w_state} != guard status={g_status}")
        if w_state in ("cancelled", "failed", "error") and g_status == "complete" and g_exit == 0:
            reasons.append(f"wrapper state={w_state} != guard status=complete exit_code=0")
        w_end = wrapper_rec.get("ended_at")
        w_end_ts = float(w_end) if isinstance(w_end, (int, float)) else parse_iso_utc(w_end)
        g_end_ts = parse_iso_utc(await_res.get("ended_utc"))
        if w_end_ts is not None and g_end_ts is not None and (w_end_ts + 10.0) < g_end_ts:
            reasons.append("wrapper ended_at precedes guard ended_utc by >10s")
    return bool(reasons), reasons


def _parse_agy_run_usage(stdout_path):
    if not stdout_path or not os.path.isfile(stdout_path):
        return None
    try:
        with open(stdout_path, "r", encoding="utf-8", errors="replace") as fh:
            stdout_text = fh.read()
    except OSError:
        return None
    parsed = _parse_json_stdout(stdout_text)
    if not isinstance(parsed, dict):
        return None
    raw_u = parsed.get("usage")
    if not isinstance(raw_u, dict):
        return None
    norm_u = normalize_usage_tokens(raw_u)
    cache_read = _safe_int(
        raw_u.get("cache_read_input_tokens")
        if raw_u.get("cache_read_input_tokens") is not None
        else (raw_u.get("cache_read_tokens") if raw_u.get("cache_read_tokens") is not None else raw_u.get("cache_read"))
    )
    return {
        "input": norm_u["input_tokens"],
        "output": norm_u["output_tokens"],
        "thinking": norm_u["thinking_tokens"],
        "cache_read": cache_read,
        "total": norm_u["computed_total"],
        "reported_total": norm_u["total_tokens"],
        "total_mismatch": norm_u["total_mismatch"],
    }


def _format_wait_run_summary(res):
    u = res.get("agy_usage") or {}
    u_str = (
        f"in={u.get('input', 0)} out={u.get('output', 0)} total={u.get('total', 0)} "
        f"(thinking={u.get('thinking', 0)} separate) cache_read={u.get('cache_read', 0)}"
        if res.get("agy_usage")
        else "unavailable"
    )
    rep = res.get("report") or {}
    rep_str = ("present" if rep.get("present") else "missing") + (f" ({redact_home(rep['path'])})" if rep.get("path") else "")
    commits = res.get("commits_since_head") or []
    dirty = res.get("git_status") or []
    disagree = "YES (" + "; ".join(res.get("disagreement_reasons") or []) + ")" if res.get("disagreement") else "no"
    lines = [
        f"wait-run {res.get('run_id')}: status={res.get('status')} exit={res.get('exit_code')} ended={res.get('ended_utc') or '-'}",
        f"guard_pid: {res.get('guard_pid')}  disagreement: {disagree}",
        f"agy_usage: {u_str}",
        f"commits_since_head ({res.get('since_head') or '-'}): {len(commits)}" + (f" [{commits[0]}]" if commits else ""),
        f"git_status: {len(dirty)} changed" + (f" ({', '.join(dirty[:3])})" if dirty else " (clean)"),
        f"report: {rep_str}",
    ]
    return "\n".join(lines[:15])


def cmd_wait_run(args):
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        res = {"ok": False, "run_id": args.run_id, "error": dd_err}
        print(json.dumps(res, separators=(",", ":")))
        print(f"wait-run error: {dd_err}", file=sys.stderr)
        return 9
    rpath = resolve_record_path(args.run_id)
    if not os.path.isfile(rpath):
        res = {"ok": False, "run_id": args.run_id, "error": "run record not found", "path": redact_home(rpath)}
        print(json.dumps(res, separators=(",", ":")))
        print("wait-run error: run record not found", file=sys.stderr)
        return 9
    rec = read_json(rpath)
    if not isinstance(rec, dict):
        res = {"ok": False, "run_id": args.run_id, "error": "invalid run record JSON", "path": redact_home(rpath)}
        print(json.dumps(res, separators=(",", ":")))
        print("wait-run error: invalid run record JSON", file=sys.stderr)
        return 9

    argv = rec.get("argv")
    argv0 = argv[0] if isinstance(argv, list) and argv else ""
    guard_pid = rec.get("pid")
    gdst = os.path.abspath(guard_dst(args))
    argv0_exp = os.path.expandvars(str(argv0)) if argv0 else ""
    violation = None
    if not argv0:
        violation = "run record argv[0] is missing"
    elif os.path.basename(argv0_exp).lower() != "agy-guard.exe":
        violation = f"argv[0] is {redact_home(str(argv0))} (not agy-guard.exe)"
    elif not os.path.isfile(gdst):
        # Guard binary ran (argv[0] is agy-guard.exe), so missing gdst is a config/install lookup failure, not a bypass.
        msg = f"installed guard binary missing at {redact_home(gdst)}; run repair"
        res = {
            "ok": False,
            "run_id": args.run_id,
            "guard_pid": guard_pid,
            "argv0": redact_home(str(argv0)),
            "error": msg,
        }
        print(json.dumps(res, separators=(",", ":")))
        print(f"wait-run error: {msg}", file=sys.stderr)
        return 9
    elif os.path.normcase(os.path.abspath(argv0_exp)) != os.path.normcase(gdst):
        violation = f"argv[0] ({redact_home(argv0_exp)}) is not the installed guard ({redact_home(gdst)})"
    elif not isinstance(guard_pid, int):
        violation = "run record has no integer guard pid"

    if violation:
        _ipath, inc = write_incident(args, run_id=args.run_id, reason=violation, argv0=argv0, pid=guard_pid)
        res = {
            "ok": False,
            "run_id": args.run_id,
            "guard_pid": guard_pid,
            "argv0": redact_home(str(argv0)),
            "incident": inc,
            "error": violation,
        }
        print(json.dumps(res, separators=(",", ":")))
        print(f"SECURITY INCIDENT ({inc['incident_id']}): {violation}", file=sys.stderr)
        return 12

    lock_proj = _resolve_await_project(args)
    if lock_proj:
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, lock_proj)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": lock_proj}, rc_lock, err_lock)

    await_res, rc = await_run_core(
        run_id=args.run_id,
        guard_pid=guard_pid,
        max_wait=args.max_wait,
        poll_interval=args.poll_interval,
    )
    if lock_proj and os.path.isfile(supervisor_lock_path(lock_proj)):
        _require_or_refresh_supervisor_lock(args, lock_proj)

    latest_rec = read_json(rpath)
    if not isinstance(latest_rec, dict):
        latest_rec = rec
    disagreement, disagreement_reasons = _check_wrapper_guard_disagreement(await_res, latest_rec)
    agy_usage = _parse_agy_run_usage(latest_rec.get("stdout_path"))

    proj = lock_proj or latest_rec.get("cwd")
    since_head = getattr(args, "since_head", None)
    commits = []
    git_status = []
    report_info = {"path": None, "present": False}
    if proj and os.path.isdir(proj):
        st = read_json(state_file(proj))
        if not since_head:
            since_head = latest_rec.get("base_head")
            if not since_head and isinstance(st, dict):
                cps = (st.get("progress") or {}).get("checkpoints") or []
                cp_head = cps[-1].get("head") if cps and isinstance(cps[-1], dict) else None
                since_head = (
                    (st.get("last_dispatch") or {}).get("head")
                    or (st.get("last_run") or {}).get("head")
                    or cp_head
                    or st.get("last_verified_commit")
                )
        if os.path.exists(os.path.join(proj, ".git")) and not git_config_problems(proj):
            if since_head:
                rc_l, so_l, _ = git(proj, "log", "--oneline", f"{since_head}..HEAD")
                if rc_l == 0:
                    commits = [l for l in so_l.splitlines() if l.strip()][:30]
            rc_s, so_s, _ = git(proj, "status", "--porcelain")
            if rc_s == 0:
                git_status = [l for l in so_s.splitlines() if l.strip()][:30]
        if isinstance(st, dict) and st.get("iteration") is not None:
            rep_path = os.path.join(wf_dir(proj), f"iteration{st['iteration']}-report.md")
            report_info = {"path": rep_path, "present": os.path.isfile(rep_path)}

    res = {
        "ok": bool(await_res.get("ok")),
        "run_id": await_res.get("run_id") or args.run_id,
        "guard_pid": guard_pid,
        "status": await_res.get("status"),
        "exit_code": await_res.get("exit_code"),
        "ended_utc": await_res.get("ended_utc"),
        "auditable": bool(await_res.get("auditable")),
        "disagreement": disagreement,
        "disagreement_reasons": disagreement_reasons,
        "advisory_wrapper": await_res.get("advisory_wrapper"),
        "agy_usage": agy_usage,
        "since_head": since_head,
        "commits_since_head": commits,
        "git_status": git_status,
        "report": report_info,
    }
    if await_res.get("error"):
        res["error"] = await_res["error"]
    print(json.dumps(res, separators=(",", ":"), ensure_ascii=False))
    print(_format_wait_run_summary(res), file=sys.stderr)
    return rc


def cmd_verify_run(args):
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        return stop_out({"ok": False, "guard_active": False, "run_id": args.run_id, "error": dd_err}, 9, dd_err)
    path = resolve_record_path(args.run_id)
    if not os.path.isfile(path):
        return out({"ok": False, "error": "run record not found", "run_id": args.run_id, "path": redact_home(path)}, 1)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rec = json.load(fh)
    except Exception as exc:
        return out({"ok": False, "error": "failed to read run record: {}".format(exc), "run_id": args.run_id}, 1)

    proj_cand = getattr(args, "project_dir", None) or rec.get("cwd")
    if proj_cand:
        wf = find_workflow_root(proj_cand)
        lock_proj = wf or (norm_project(proj_cand) if (os.path.isfile(supervisor_lock_path(proj_cand)) or getattr(args, "project_dir", None)) else None)
        if lock_proj:
            ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, lock_proj)
            if not ok_lock:
                return stop_out({"ok": False, "error": err_lock, "project": lock_proj}, rc_lock, err_lock)

    argv = rec.get("argv")
    argv0 = argv[0] if isinstance(argv, list) and argv else ""
    basename = os.path.basename(str(argv0)).lower()
    run_id = rec.get("run_id") or args.run_id
    if basename == "agy-guard.exe":
        guard_res, _guard_rc = await_run_core(run_id=run_id, guard_pid=rec.get("pid"), max_wait=0.0)
        return out({
            "ok": True,
            "run_id": run_id,
            "argv0": redact_home(str(argv0)),
            "guard_active": True,
            "guard_status": guard_res,
        }, 0)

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
    if winreg is None or _is_test_mode():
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
    elif default_name == "claude":
        if localappdata:
            cands.append(os.path.join(localappdata, "Programs", "claude", "claude.exe"))
            cands.append(os.path.join(localappdata, "AnthropicClaude", "claude.exe"))
        if userprofile:
            cands.append(os.path.join(userprofile, ".local", "bin", "claude.exe"))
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
    override = os.environ.get(env_name) if _is_test_mode() else None
    if override is not None:
        o = override.strip()
        if not o:
            return None
        return [sys.executable, "-B", o] if o.lower().endswith(".py") else [o]
    fake_root = os.environ.get("AGYINST_FAKE_ROOT", "").strip() if _is_test_mode() else ""
    if fake_root:
        for base in (os.path.join(fake_root, "bin"), fake_root):
            for ext in (".cmd", ".exe", ".bat", ".py", ""):
                cand = os.path.join(base, default_name + ext)
                if os.path.isfile(cand):
                    return [sys.executable, "-B", cand] if cand.lower().endswith(".py") else [cand]
        return None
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


def cmd_where(args):
    """Print the resolved data dir, settings path, and guard path (all redacted)."""
    info = resolve_data_dir_info(args)
    sp = settings_path(args)
    dd = info.get("path")
    gd = os.path.join(dd, "bin", "agy-guard.exe") if dd else None
    payload = {
        "ok": not bool(info.get("error")),
        "data_dir": redact_home(dd) if dd else None,
        "data_dir_exists": bool(info.get("exists")),
        "source": info.get("source"),
        "settings": redact_home(sp),
        "guard": redact_home(gd) if gd else None,
        "guard_exists": bool(gd and os.path.isfile(gd)),
    }
    if info.get("error"):
        payload["error"] = info["error"]
        return out(payload, 2)
    return out(payload, 0)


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
    if isinstance(raw.get("allowed_models"), list):
        cfg["allowed_models"] = [str(x) for x in raw["allowed_models"] if isinstance(x, str) and x.strip()]
    if isinstance(raw.get("extra_allowed_models"), list):
        cfg["extra_allowed_models"] = [str(x) for x in raw["extra_allowed_models"] if isinstance(x, str) and x.strip()]
    if isinstance(raw.get("crg_bin"), str):
        cfg["crg_bin"] = raw["crg_bin"]
    return cfg


def managed_default_models(args):
    """AGY_MCP_MODEL from the plugin-managed settings env and the process env (D4)."""
    vals = []
    try:
        s = read_json(settings_path(args), {}) or {}
        v = (s.get("env") or {}).get("AGY_MCP_MODEL") if isinstance(s, dict) and isinstance(s.get("env"), dict) else None
        if isinstance(v, str) and v.strip():
            vals.append(v.strip())
    except Exception:
        pass
    pv = (os.environ.get("AGY_MCP_MODEL") or "").strip()
    if pv:
        vals.append(pv)
    return vals


def get_allowed_models(cfg, args=None):
    """Single allowed-model set shared by the pre-dispatch gate (D4) and rank_models (D5).

    An explicit non-empty `allowed_models` restriction wins unchanged. Otherwise the set is
    ladder UNION the managed default model (AGY_MCP_MODEL; only when `args` is given) UNION
    `extra_allowed_models`. `-xhigh` always requires allow_xhigh. Quota/invalid gates are separate.
    """
    explicit = cfg.get("allowed_models")
    if isinstance(explicit, list) and explicit:
        raw_list = list(explicit)
    else:
        raw_list = list(cfg.get("ladder") or DEFAULT_LADDER)
        if args is not None:
            raw_list += managed_default_models(args)
        raw_list += list(cfg.get("extra_allowed_models") or [])
    allow_xhigh = bool(cfg.get("allow_xhigh", False))
    result = []
    for m in raw_list:
        m = str(m).strip()
        if not m or m in result:
            continue
        if not allow_xhigh and m.lower().endswith("-xhigh"):
            continue
        result.append(m)
    return result


def get_pool_reserve(cfg, pool):
    reserves = cfg.get("reserve") or {}
    if pool in reserves:
        return float(reserves[pool])
    return float(reserves.get("*", DEFAULT_RESERVE))


def cmd_config(args):
    cfg = load_config(args)
    if args.action == "get":
        if not args.key:
            return out({"ok": True, "config": cfg, "default_reserve": DEFAULT_RESERVE,
                        "effective_allowed_models": get_allowed_models(cfg, args)})
        key = args.key
        if key == "extra_allowed_models":
            return out({"ok": True, "key": key, "value": list(cfg.get("extra_allowed_models") or [])})
        if key == "effective_allowed_models":
            return out({"ok": True, "key": key, "value": get_allowed_models(cfg, args)})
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
    elif key in ("ladder", "allowed_models"):
        try:
            parsed = json.loads(raw_val) if raw_val.strip().startswith("[") else [
                x.strip() for x in raw_val.split(",") if x.strip()
            ]
        except ValueError as exc:
            return out({"ok": False, "error": "invalid {} JSON: ".format(key) + str(exc)}, 2)
        if not isinstance(parsed, list) or not parsed or not all(isinstance(x, str) and x for x in parsed):
            return out({"ok": False, "error": "{} must be a non-empty list of model ids".format(key)}, 2)
        val = parsed
        cfg[key] = val
    elif key == "extra_allowed_models":
        try:
            parsed = json.loads(raw_val) if raw_val.strip().startswith("[") else [
                x.strip() for x in raw_val.split(",") if x.strip()
            ]
        except ValueError as exc:
            return out({"ok": False, "error": "invalid extra_allowed_models JSON: " + str(exc)}, 2)
        if not isinstance(parsed, list) or not all(isinstance(x, str) and x.strip() for x in parsed):
            return out({"ok": False, "error": "extra_allowed_models must be a list of model ids"}, 2)
        parsed = [x.strip() for x in parsed]
        refused = {}
        invalid = set(read_json(invalid_models_path(args), []) or [])
        for mid in parsed:
            if mid.lower().endswith("-xhigh") and not cfg.get("allow_xhigh", False):
                refused[mid] = "xhigh requires allow_xhigh=true"
            elif mid in invalid:
                refused[mid] = "marked invalid in invalid-models.json"
        ids = None
        if parsed and not refused:
            ids, _dm, agy_err = list_agy_models_with_names()
            if ids is None and not getattr(args, "offline_ok", False):
                return out({"ok": False, "error": "cannot validate model ids: `agy models` unavailable ({}); "
                            "re-run with --offline-ok to accept unvalidated ids".format(agy_err)}, 2)
            if ids is not None:
                for mid in parsed:
                    if mid not in ids:
                        refused[mid] = "not listed by `agy models`"
        if refused:
            return out({"ok": False, "error": "extra_allowed_models refused", "refused": refused}, 2)
        val = parsed
        cfg["extra_allowed_models"] = val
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


def _usage_retry_delays():
    raw = os.environ.get("AGYCTL_USAGE_RETRY_DELAYS") if _is_test_mode() else None
    if raw is None or not raw.strip():
        return [5.0, 15.0]
    delays = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            val = float(part)
        except ValueError:
            return [5.0, 15.0]
        delays.append(max(0.0, min(val, 30.0)))
    return delays[:2]


def fetch_usage(timeout=None, retry_delays=None, deadline_ts=None):
    if timeout is None:
        try:
            raw_to = os.environ.get("AGYCTL_USAGE_TIMEOUT") if _is_test_mode() else None
            timeout = float(raw_to or 30)
        except ValueError:
            timeout = 30
    cmd = tool_cmd("AGYCTL_AGY", "agy")
    if not cmd:
        return {
            "status": "unknown",
            "error": "agy not found",
            "errors": ["agy not found"],
            "attempts": 1,
            "pools": {},
        }
    delays = list(retry_delays) if retry_delays is not None else _usage_retry_delays()
    max_attempts = 1 + len(delays)
    errors = []
    last_parsed = None
    attempts_done = 0
    for attempt in range(1, max_attempts + 1):
        if deadline_ts is not None:
            rem = deadline_ts - time.monotonic()
            if rem <= 0:
                errors.append("pre-dispatch deadline reached")
                break
            attempt_timeout = max(0.1, min(float(timeout), rem))
        else:
            attempt_timeout = timeout
        attempts_done = attempt
        try:
            rc, so, se = run_cmd(cmd + ["usage", "--json"], timeout=attempt_timeout)
        except Exception as exc:
            rc, so, se = 1, "", str(exc)
        if rc != 0:
            err = (se or so).strip()[-500:] or "agy usage rc={}".format(rc)
            errors.append(err)
            last_parsed = None
        else:
            try:
                parsed = parse_usage_json(so)
            except Exception as exc:
                parsed = {"status": "unknown", "error": "usage parse error: " + str(exc), "pools": {}}
            if parsed.get("status") == "known":
                parsed["attempts"] = attempt
                if errors:
                    parsed["errors"] = errors
                return parsed
            err = parsed.get("error") or "usage status unknown"
            errors.append(err)
            last_parsed = parsed
        if attempt < max_attempts:
            delay = delays[attempt - 1]
            if deadline_ts is not None:
                rem = deadline_ts - time.monotonic()
                if rem <= delay + 0.1:
                    break
            if delay > 0:
                time.sleep(delay)
    if last_parsed is not None:
        last_parsed["attempts"] = attempts_done or max_attempts
        last_parsed["errors"] = errors
        last_parsed["error"] = errors[-1] if errors else "usage status unknown"
        return last_parsed
    return {
        "status": "unknown",
        "error": errors[-1] if errors else "usage status unknown",
        "errors": errors,
        "attempts": attempts_done or max_attempts,
        "pools": {},
    }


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


def list_agy_models_with_names(timeout=60):
    cmd = tool_cmd("AGYCTL_AGY", "agy")
    if not cmd:
        return None, {}, "agy not found"
    rc, so, se = run_cmd(cmd + ["models"], timeout=timeout)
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


def rank_models(ids, tier, allow_xhigh, excluded, usage=None, display_map=None, allowed_models=None):
    if tier == "simple":
        order = ["-low", "-medium"]
    elif tier == "normal":
        order = ["-medium", "-high"]
    else:
        order = ["-high"] + (["-xhigh"] if allow_xhigh else [])
    prefer = (os.environ.get("AGYCTL_PREFER_FAMILY") or "hydrogen").lower()
    allow_env = os.environ.get("AGYCTL_ALLOW_POOLS")
    allowed_pools = [x.strip() for x in allow_env.split(",") if x.strip()] if allow_env else None
    if allowed_models is None:
        allowed_set = set(get_allowed_models({"ladder": DEFAULT_LADDER, "allow_xhigh": bool(allow_xhigh)}))
    else:
        allowed_set = set(allowed_models)
    cands = []
    for mid in ids:
        pool = model_pool(mid, usage, display_map)
        if mid in excluded:
            continue
        if mid not in allowed_set:
            continue
        if allowed_pools is not None and pool not in allowed_pools:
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


def pick_model(args, tier="complex", allow_xhigh=False, ids=None, enforce_allowed=True):
    err = None
    display_map = {}
    if ids is None:
        ids, display_map, err = list_agy_models_with_names()
    if ids is None:
        return None, {"error": err}
    cfg = load_config(args)
    eff_allow_xhigh = bool(allow_xhigh) or bool(cfg.get("allow_xhigh", False))
    if enforce_allowed:
        allowed = get_allowed_models(dict(cfg, allow_xhigh=eff_allow_xhigh), args)
    else:
        allowed = [m for m in ids if eff_allow_xhigh or not str(m).lower().endswith("-xhigh")]
    invalid = set(read_json(invalid_models_path(args), []) or [])
    q = load_quota(args)
    blocked = {m for m in ids if pool_blocked(q, model_pool(m, None, display_map))}
    ranked = rank_models(
        ids, tier, eff_allow_xhigh, invalid | blocked, None, display_map, allowed_models=allowed
    )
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


MODEL_DECISIONS_MAX_BYTES = 2 * 1024 * 1024


def model_decisions_path(args):
    return os.path.join(data_dir(args), "model-decisions.jsonl")


def _policy_version(ladder):
    raw = json.dumps(list(ladder), separators=(",", ":"), ensure_ascii=False)
    return "ladder-v1:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def append_jsonl_capped(path, obj, max_bytes=MODEL_DECISIONS_MAX_BYTES):
    """Append a compact JSON object to a JSONL file atomically while enforcing a byte size cap."""
    new_line = json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n"
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    with _MutexGuard(path, prefix="AgyDevJsonl-"):
        lines = []
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                lines = [ln if ln.endswith("\n") else ln + "\n" for ln in fh if ln.strip()]
        lines.append(new_line)
        if max_bytes and max_bytes > 0:
            encoded = [ln.encode("utf-8") for ln in lines]
            total = sum(len(b) for b in encoded)
            while total > max_bytes and len(lines) > 1:
                total -= len(encoded.pop(0))
                lines.pop(0)
        atomic_write_text(path, "".join(lines))


def _decision_quota_snapshot(cfg, usage, q, pools):
    snap = {}
    usage_pools = (usage.get("pools") or {}) if isinstance(usage, dict) else {}
    q_pools = (q.get("pools") or {}) if isinstance(q, dict) else {}
    for pool_name in sorted(set(pools) | set(usage_pools.keys()) | set(q_pools.keys())):
        if not pool_name or pool_name == "unknown":
            continue
        pinfo = usage_pools.get(pool_name) if isinstance(usage_pools.get(pool_name), dict) else {}
        qent = pool_blocked(q, pool_name)
        w = pinfo.get("weekly") if isinstance(pinfo.get("weekly"), dict) else {}
        h5 = pinfo.get("5h") if isinstance(pinfo.get("5h"), dict) else {}
        snap[pool_name] = {
            "status": pinfo.get("status") or "unknown",
            "weekly_remaining": w.get("remaining_fraction"),
            "weekly_reset_utc": w.get("reset_time"),
            "h5_remaining": h5.get("remaining_fraction"),
            "h5_reset_utc": h5.get("reset_time"),
            "reserve": get_pool_reserve(cfg, pool_name),
            "limit_hit": bool(qent),
            "limit_reset_utc": qent.get("reset_utc") if qent else None,
        }
    return snap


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

    ladder = list(cfg.get("ladder") or DEFAULT_LADDER)
    policy_version = _policy_version(ladder)
    decision_id = "md-" + uuid.uuid4().hex[:16]
    utc = iso(now_utc())

    evaluations = []
    candidates = []
    cand_ladder_indices = []
    for l_idx, mid in enumerate(ladder):
        pool_guess = model_pool(mid, None, display_map)
        if mid not in id_set:
            evaluations.append({"model": mid, "pool": pool_guess, "status": "filtered", "reason": "not_in_agy_models"})
            continue
        if mid in invalid:
            evaluations.append({"model": mid, "pool": pool_guess, "status": "filtered", "reason": "invalid_model"})
            continue
        low = mid.lower()
        if low.endswith("-xhigh") and not allow_xhigh:
            evaluations.append({"model": mid, "pool": pool_guess, "status": "filtered", "reason": "filtered_xhigh"})
            continue
        if low.endswith("-high") and not (complexity == "complex" or failures >= 2):
            evaluations.append({"model": mid, "pool": pool_guess, "status": "filtered", "reason": "filtered_high_tier"})
            continue
        evaluations.append({"model": mid, "pool": pool_guess, "status": "not_reached", "reason": "pending"})
        candidates.append(mid)
        cand_ladder_indices.append(l_idx)

    if not candidates:
        record = {
            "decision_id": decision_id,
            "utc": utc,
            "policy_version": policy_version,
            "complexity": complexity,
            "failures": failures,
            "category": category,
            "learned_from": None,
            "start_index": None,
            "candidates": evaluations,
            "quota_snapshot": {},
            "selected_model": None,
            "selected_pool": None,
            "selection_reason": "no_eligible_candidates",
            "outcome": "no_eligible_candidates",
            "resume_after_utc": None,
        }
        append_jsonl_capped(model_decisions_path(args), record)
        return {
            "ok": False,
            "error": "no eligible ladder candidates present in agy models",
            "decision_id": decision_id,
            "policy_version": policy_version,
            "decision": record,
        }, 6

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
    for ev in evaluations:
        ev["pool"] = model_pool(ev["model"], usage, display_map)
    quota_snapshot = _decision_quota_snapshot(cfg, usage, q, [ev["pool"] for ev in evaluations])

    for c_idx in range(start_idx):
        l_idx = cand_ladder_indices[c_idx]
        evaluations[l_idx]["status"] = "filtered"
        evaluations[l_idx]["reason"] = "before_start_index"

    blocked_details = []
    for idx in range(start_idx, len(candidates)):
        mid = candidates[idx]
        l_idx = cand_ladder_indices[idx]
        pool = evaluations[l_idx]["pool"]
        gate = check_pool_gate(args, cfg, usage, q, pool, model=mid)
        if not gate["blocked"]:
            reasons = ["complexity=" + complexity, "failures=" + str(failures)]
            if learned_from:
                reasons.append("learned_cheaper=" + learned_from)
            if idx > start_idx:
                reasons.append("switched_pool=" + pool)
            reason_str = ", ".join(reasons)
            evaluations[l_idx]["status"] = "selected"
            evaluations[l_idx]["reason"] = reason_str
            for rem_idx in range(idx + 1, len(candidates)):
                rem_l_idx = cand_ladder_indices[rem_idx]
                evaluations[rem_l_idx]["status"] = "not_reached"
                evaluations[rem_l_idx]["reason"] = "after_selected"
            record = {
                "decision_id": decision_id,
                "utc": utc,
                "policy_version": policy_version,
                "complexity": complexity,
                "failures": failures,
                "category": category,
                "learned_from": learned_from,
                "start_index": start_idx,
                "candidates": evaluations,
                "quota_snapshot": quota_snapshot,
                "selected_model": mid,
                "selected_pool": pool,
                "selection_reason": reason_str,
                "outcome": "selected",
                "resume_after_utc": None,
            }
            append_jsonl_capped(model_decisions_path(args), record)
            return {
                "ok": True,
                "model": mid,
                "pool": pool,
                "reason": reason_str,
                "start_index": start_idx,
                "candidates": candidates,
                "decision_id": decision_id,
                "policy_version": policy_version,
                "decision": record,
            }, 0
        evaluations[l_idx]["status"] = "rejected"
        evaluations[l_idx]["reason"] = gate.get("reason") or "blocked"
        blocked_details.append(gate)

    resumes = [(parse_iso(g.get("resume_after_utc")), g.get("resume_after_utc"))
               for g in blocked_details if g.get("resume_after_utc")]
    resumes = [(dt, raw) for dt, raw in resumes if dt is not None]
    earliest = min(resumes, key=lambda x: x[0])[1] if resumes else None
    record = {
        "decision_id": decision_id,
        "utc": utc,
        "policy_version": policy_version,
        "complexity": complexity,
        "failures": failures,
        "category": category,
        "learned_from": learned_from,
        "start_index": start_idx,
        "candidates": evaluations,
        "quota_snapshot": quota_snapshot,
        "selected_model": None,
        "selected_pool": None,
        "selection_reason": "all_candidates_blocked",
        "outcome": "all_candidates_blocked",
        "resume_after_utc": earliest,
    }
    append_jsonl_capped(model_decisions_path(args), record)
    return {
        "ok": False,
        "blocked": True,
        "reason": "all_candidates_blocked",
        "resume_after_utc": earliest,
        "candidates": candidates[start_idx:],
        "details": blocked_details,
        "decision_id": decision_id,
        "policy_version": policy_version,
        "decision": record,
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
            cfg_inv = load_config(args)
            if not cfg_inv.get("allowed_models"):
                nxt, _info = pick_model(args, args.tier or "normal", False, ids=ids, enforce_allowed=False)
            if nxt is None:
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
    if isinstance(usage, dict) and "attempts" in usage:
        gate["attempts"] = usage["attempts"]
        if usage.get("errors"):
            gate["usage_errors"] = usage["errors"]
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
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = load_state(proj)
    usage = fetch_usage()
    pools_snap = {}
    for pname, pinfo in (usage.get("pools") or {}).items():
        if pinfo.get("status") == "known":
            pools_snap[pname] = {
                "weekly": pinfo["weekly"]["remaining_fraction"],
                "5h": pinfo["5h"]["remaining_fraction"],
                "weekly_reset_utc": pinfo["weekly"].get("reset_time"),
                "h5_reset_utc": pinfo["5h"].get("reset_time"),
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


def normalize_usage_tokens(raw_usage):
    if not isinstance(raw_usage, dict):
        raw_usage = {}
    inp = int(raw_usage.get("input_tokens") or 0)
    outp = int(raw_usage.get("output_tokens") or 0)
    think = int(raw_usage.get("thinking_tokens") or 0)
    computed_total = inp + outp
    raw_total = raw_usage.get("total_tokens")
    if raw_total is not None:
        reported_total = int(raw_total)
        mismatch = (reported_total != computed_total)
    else:
        reported_total = computed_total
        mismatch = False
    return {
        "input_tokens": inp,
        "output_tokens": outp,
        "thinking_tokens": think,
        "total_tokens": reported_total,
        "computed_total": computed_total,
        "total_mismatch": mismatch,
    }


def _add_token_totals(target, usage):
    if not isinstance(usage, dict):
        return
    norm = normalize_usage_tokens(usage)
    tok = target.setdefault("tokens", {
        "input_tokens": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "total_tokens": 0,
        "computed_total": 0,
        "total_mismatch": False,
    })
    for k in ("input_tokens", "output_tokens", "thinking_tokens", "total_tokens"):
        tok[k] = int(tok.get(k, 0)) + norm[k]
    tok["computed_total"] = tok["input_tokens"] + tok["output_tokens"]
    tok["total_mismatch"] = (tok["total_tokens"] != tok["computed_total"])


def _record_tokens_in_project(args, proj, iteration, run_id, model_name, outcome_kind, usage, duration_seconds, category):
    st = load_state(proj)
    tbi = st.setdefault("tokens_by_iteration", {})
    it_key = str(iteration)
    norm = normalize_usage_tokens(usage)
    entry = {
        "run_id": run_id,
        "model": model_name,
        "outcome": outcome_kind,
        "input_tokens": norm["input_tokens"],
        "output_tokens": norm["output_tokens"],
        "thinking_tokens": norm["thinking_tokens"],
        "total_tokens": norm["total_tokens"],
        "computed_total": norm["computed_total"],
        "total_mismatch": norm["total_mismatch"],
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
    usage = normalize_usage_tokens(raw_usage)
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
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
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
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = load_state(proj)
    snaps = (st.get("usage_snapshots") or {}).get(str(args.iteration)) or {}
    before = (snaps.get("before") or {}).get("pools") or {}
    after = (snaps.get("after") or {}).get("pools") or {}
    deltas = {}
    for pname in sorted(set(before) & set(after)):
        raw_w = before[pname]["weekly"] - after[pname]["weekly"]
        raw_5 = before[pname]["5h"] - after[pname]["5h"]
        dw = round(max(0.0, raw_w), 6)
        d5 = round(max(0.0, raw_5), 6)
        deltas[pname] = {
            "weekly": dw,
            "5h": d5,
            "weekly_status": "replenished_during_dispatch" if raw_w < 0 else "consumed",
            "5h_status": "replenished_during_dispatch" if raw_5 < 0 else "consumed",
            "replenished_during_dispatch": bool(raw_w < 0 or raw_5 < 0),
        }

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
    if tok_arg:
        tok_arg = normalize_usage_tokens(tok_arg)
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
    if _is_test_mode():
        fake = os.environ.get("AGYCTL_FAKE_REG_JSON", "").strip()
        if not fake:
            return {"hkcu": {}, "hklm": {}}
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
    if _is_test_mode():
        fake = os.environ.get("AGYCTL_FAKE_REG_JSON", "").strip()
        if fake and os.path.isfile(fake):
            data = read_json(fake, {}) or {}
            hkcu = data.setdefault("hkcu", {})
            for k, (val, tstr) in updates.items():
                hkcu[k] = {"value": str(val), "type": "REG_EXPAND_SZ" if tstr == "REG_EXPAND_SZ" else "REG_SZ"}
            for k in deletes:
                hkcu.pop(k, None)
            atomic_write_text(fake, json.dumps(data, indent=2))
        return True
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
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ulong),
        ]
        user32.SendMessageTimeoutW.restype = wintypes.LPARAM
        res_dw = ctypes.c_ulong(0)
        ret = user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(res_dw))
        return bool(ret)
    except Exception:
        return False


def resolve_existing_guard_path(args):
    """Resolve an existing installed agy-guard.exe path and its data dir (AUD-O3F-01)."""
    dd_info = resolve_data_dir_info(args)
    if dd_info.get("source") in ("AGYCTL_DATA_DIR", "--data-dir", "CLAUDE_PLUGIN_DATA", "plugin_cache") and dd_info.get("path"):
        gpath = os.path.join(dd_info["path"], "bin", "agy-guard.exe")
        if os.path.isfile(gpath):
            return os.path.abspath(gpath), dd_info["path"]
    sp = settings_path(args)
    cands = _candidate_data_dirs(args, sp)
    for cand in cands:
        gpath = os.path.join(cand, "bin", "agy-guard.exe")
        mpath = os.path.join(cand, "setup-manifest.json")
        if os.path.isfile(gpath) and os.path.isfile(mpath):
            return os.path.abspath(gpath), cand
    for cand in cands:
        gpath = os.path.join(cand, "bin", "agy-guard.exe")
        if os.path.isfile(gpath):
            return os.path.abspath(gpath), cand
    sdata = read_json(sp, {}) or {}
    s_agy = ((sdata.get("env") or {}).get("AGY_BIN") or "").strip() if isinstance(sdata, dict) else ""
    if s_agy:
        expanded = os.path.abspath(os.path.expandvars(s_agy))
        if os.path.basename(expanded).lower() == "agy-guard.exe" and os.path.isfile(expanded):
            parent = os.path.dirname(expanded)
            ddir = os.path.dirname(parent) if os.path.basename(parent).lower() == "bin" else parent
            return expanded, ddir
    return None, None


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


def _desired_managed_env(args, settings_env, guard_path=None):
    env = dict(STATIC_ENV)
    env["AGY_BIN"] = guard_path or guard_dst(args)
    env["AGY_MCP_MODEL"] = (settings_env or {}).get("AGY_MCP_MODEL") or DEFAULT_LADDER[1]
    return env


def _compute_hkcu_plan(desired, reg_map):
    hkcu = (reg_map or {}).get("hkcu") or {}
    hklm = (reg_map or {}).get("hklm") or {}
    changes = {}
    for k in MANAGED_ENV_KEYS:
        dval = desired.get(k)
        if not dval:
            continue
        if k in hkcu:
            if not _env_value_matches(k, hkcu[k]["value"], dval):
                changes[k] = {
                    "from": redact_home(hkcu[k]["value"]),
                    "to": redact_home(dval),
                    "type": hkcu[k]["type"],
                    "previous_present": True,
                    "previous": hkcu[k]["value"],
                    "previous_type": hkcu[k]["type"],
                    "desired_raw": dval,
                }
        elif k in ("AGY_BIN", "AGY_MCP_MODEL"):
            changes[k] = {
                "from": "<unset>",
                "to": redact_home(dval),
                "type": "REG_SZ",
                "previous_present": False,
                "previous": None,
                "previous_type": "REG_SZ",
                "desired_raw": dval,
            }
    hklm_blockers = []
    for k in MANAGED_ENV_KEYS:
        if k in hklm and not _env_value_matches(k, hklm[k]["value"], desired.get(k)):
            hklm_blockers.append({
                "key": k,
                "current": redact_home(hklm[k]["value"]),
                "desired": redact_home(desired.get(k)),
            })
    return changes, hklm_blockers


def _apply_hkcu_plan_with_backup(args, changes, target_data_dir=None):
    active_data = target_data_dir or data_dir(args)
    mp = os.path.join(active_data, "setup-manifest.json")
    man = read_json(mp, {}) or {}
    hkcu_man = man.setdefault("hkcu_env", {})
    updates = {}
    public_changes = {}
    for k, info in changes.items():
        if k not in hkcu_man:
            hkcu_man[k] = {
                "previous_present": bool(info["previous_present"]),
                "previous": info["previous"],
                "previous_type": info["previous_type"],
                "set": info["desired_raw"],
                "set_type": info["type"],
            }
        else:
            hkcu_man[k]["set"] = info["desired_raw"]
            hkcu_man[k]["set_type"] = info["type"]
        updates[k] = (info["desired_raw"], info["type"])
        public_changes[k] = {"from": info["from"], "to": info["to"], "type": info["type"]}
    broadcast_ok = _write_hkcu_env(updates)
    os.makedirs(active_data, exist_ok=True)
    atomic_write_text(mp, json.dumps(man, indent=2))
    jp = os.path.join(active_data, "install", "journal.json")
    if os.path.isfile(jp):
        jdata = read_json(jp)
        if isinstance(jdata, dict):
            jdata["hkcu_env_backup"] = dict(hkcu_man)
            _save_journal(jp, jdata)
    _update_session_timing(args, setup_utc=iso_us(now_utc()))
    return public_changes, hkcu_man, broadcast_ok


def cmd_set_user_env(args):
    sp = settings_path(args)
    data, _existed, err = load_settings_for_edit(sp)
    if err:
        return out({"ok": False, "error": err}, 2)
    gdst, resolved_data = resolve_existing_guard_path(args)
    if not gdst or not os.path.isfile(gdst):
        return out({
            "ok": False,
            "error": "No existing installed agy-guard.exe found; run install or repair first.",
        }, 2)
    settings_env = (data or {}).get("env") or {}
    desired = _desired_managed_env(args, settings_env, guard_path=gdst)
    reg = read_registry_env()
    changes, hklm_blockers = _compute_hkcu_plan(desired, reg)
    public_plan = {
        k: {"from": v["from"], "to": v["to"], "type": v["type"]}
        for k, v in changes.items()
    }
    if not args.yes:
        return out({
            "ok": True,
            "yes": False,
            "status": "planned",
            "guard_path": redact_home(gdst),
            "changes": public_plan,
            "hklm_blockers": hklm_blockers,
        })
    if not changes:
        return out({
            "ok": True,
            "yes": True,
            "status": "no_changes",
            "guard_path": redact_home(gdst),
            "changes": {},
            "hklm_blockers": hklm_blockers,
        })
    public_changes, _hkcu_man, broadcast_ok = _apply_hkcu_plan_with_backup(
        args, changes, target_data_dir=resolved_data
    )
    return out({
        "ok": True,
        "yes": True,
        "status": "applied",
        "guard_path": redact_home(gdst),
        "changes": public_changes,
        "hklm_blockers": hklm_blockers,
        "broadcast_wm_settingchange": bool(broadcast_ok),
        "restart_required": True,
        "restart_instructions": "Fully quit and reopen Claude Desktop (and Claude Code) so the updated environment takes effect.",
    })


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
    override = os.environ.get("AGYCTL_CSC") if _is_test_mode() else None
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
    if os.path.isfile(GUARD_SRC) and dst_sha == file_sha256(GUARD_SRC):
        return True
    man = read_json(manifest_path(args), {}) or {}
    guard_rec = man.get("guard") if isinstance(man.get("guard"), dict) else {}
    if guard_rec.get("installed_sha256") != dst_sha:
        return False
    if os.path.isfile(GUARD_CS):
        return guard_rec.get("source_sha256") == file_sha256(GUARD_CS)
    return True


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
        _update_session_timing(args, setup_utc=iso_us(now_utc()))
    result["restart_required"] = bool(changes)
    return out(result)


def _candidate_data_dirs(args, sp):
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    raw = [
        os.environ.get("AGYCTL_DATA_DIR"),
        getattr(args, "data_dir", None),
        os.environ.get("CLAUDE_PLUGIN_DATA"),
    ]
    cfg_dirs = [os.path.dirname(sp)]
    if not (_is_test_mode() and (os.environ.get("CLAUDE_CONFIG_DIR") or os.environ.get("AGYCTL_SETTINGS"))):
        cfg_dirs.append(os.path.join(home, ".claude"))
    for cfg_dir in cfg_dirs:
        if cfg_dir:
            raw.extend(sorted(glob.glob(os.path.join(cfg_dir, "plugins", "data", "antigravity-dev-*"))))
    if not (_is_test_mode() and os.environ.get("CLAUDE_CONFIG_DIR")):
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


def _atomic_copy_file(src_path, dst_path):
    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    with open(src_path, "rb") as fh:
        raw = fh.read()
    fd, tmp = tempfile.mkstemp(prefix=".restore-", dir=os.path.dirname(os.path.abspath(dst_path)))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, dst_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _marketplace_source_from_entry(entry):
    if not isinstance(entry, dict):
        return None
    loc = entry.get("installLocation")
    if isinstance(loc, str) and loc.strip() and os.path.exists(loc.strip()):
        return loc.strip()
    src = entry.get("source")
    if isinstance(src, dict):
        for k in ("path", "ref", "url", "repo"):
            val = src.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
    elif isinstance(src, str) and src.strip():
        return src.strip()
    return loc.strip() if isinstance(loc, str) and loc.strip() else None


def _restore_from_journal(args, journal, jpath, active_data, sp):
    dry_run = bool(getattr(args, "dry_run", False))
    res = {
        "ok": True,
        "restore": True,
        "dry_run": dry_run,
        "settings": sp,
        "manifest_data_dir": active_data,
        "journal": redact_home(jpath),
        "restored": {},
        "left_unchanged": {},
        "hkcu_restored": {},
        "hkcu_left_unchanged": {},
    }
    steps_by_name = {
        s.get("name"): s for s in (journal.get("steps") or []) if isinstance(s, dict) and s.get("name")
    }
    prev = journal.get("previous_install") if isinstance(journal.get("previous_install"), dict) else None

    # 1. Settings.json byte-for-byte restore from journal backup
    sstep = steps_by_name.get("settings_env") or {}
    spre = sstep.get("pre_existing") or {}
    if "settings_existed" in spre:
        sbak = spre.get("settings_backup")
        if spre.get("settings_existed") and sbak and os.path.isfile(sbak):
            if not dry_run:
                if os.path.isfile(sp):
                    bdir = os.path.join(active_data, "backups")
                    os.makedirs(bdir, exist_ok=True)
                    bpath = os.path.join(bdir, "settings-pre-uninstall-{}.json".format(now_utc().strftime("%Y%m%dT%H%M%S%fZ")))
                    shutil.copyfile(sp, bpath)
                    res["backup"] = bpath
                _atomic_copy_file(sbak, sp)
            res["settings_restored_byte_for_byte"] = True
            res["restored"]["settings.json"] = redact_home(sbak)
        elif not spre.get("settings_existed") and os.path.isfile(sp):
            if not dry_run:
                os.unlink(sp)
            res["settings_file_removed"] = True

    # 2. HKCU user env restore from journal backup
    hkcu_step = steps_by_name.get("hkcu_env") or {}
    hkcu_bak = journal.get("hkcu_env_backup")
    if not isinstance(hkcu_bak, dict) or not hkcu_bak:
        hkcu_bak = (hkcu_step.get("pre_existing") or {}).get("hkcu")
    if isinstance(hkcu_bak, dict) and hkcu_bak:
        updates = {}
        deletes = []
        for k, info in hkcu_bak.items():
            if info.get("previous_present"):
                updates[k] = (info["previous"], info.get("previous_type", "REG_SZ"))
                res["hkcu_restored"][k] = redact_home(info["previous"])
            else:
                deletes.append(k)
                res["hkcu_restored"][k] = "<removed>"
        if not dry_run and (updates or deletes):
            res["hkcu_broadcast"] = bool(_write_hkcu_env(updates, deletes))

    # 3. Guard binary restore
    gdst = os.path.join(active_data, "bin", "agy-guard.exe")
    gstep = steps_by_name.get("guard_build_and_test") or {}
    gpre = gstep.get("pre_existing") or {}
    if gpre.get("guard_existed") and gpre.get("guard_backup") and os.path.isfile(gpre["guard_backup"]):
        if not dry_run:
            _atomic_copy_file(gpre["guard_backup"], gdst)
        res["guard_restored"] = redact_home(gdst)
    elif os.path.isfile(gdst) and not gpre.get("guard_existed"):
        if not dry_run:
            try:
                os.unlink(gdst)
            except OSError as exc:
                res["guard_remove_error"] = str(exc)
        res["guard_removed"] = redact_home(gdst)

    # 4. Setup manifest restore
    mp = os.path.join(active_data, "setup-manifest.json")
    if prev and "manifest_existed" in prev:
        if prev.get("manifest_existed") and prev.get("manifest_backup") and os.path.isfile(prev["manifest_backup"]):
            if not dry_run:
                _atomic_copy_file(prev["manifest_backup"], mp)
            res["manifest_restored"] = True
        elif not prev.get("manifest_existed") and os.path.isfile(mp):
            if not dry_run:
                os.unlink(mp)
            res["manifest_removed"] = True
    else:
        for sname in ("guard_build_and_test", "settings_env", "hkcu_env"):
            mpre = (steps_by_name.get(sname) or {}).get("pre_existing") or {}
            if "manifest_existed" in mpre:
                if not dry_run:
                    _restore_file_from_backup(mpre.get("manifest_backup"), mp, not mpre.get("manifest_existed"))
                break

    # 5. Previous version / plugin & marketplace restore
    cfg_dir = os.path.dirname(sp)
    km_path = os.path.join(cfg_dir, "plugins", "known_marketplaces.json")
    ip_path = os.path.join(cfg_dir, "plugins", "installed_plugins.json")
    if prev and prev.get("version"):
        prev_ver = prev["version"]
        prev_cache = prev.get("install_path")
        cache_present = bool(prev_cache and os.path.isdir(prev_cache))
        if prev.get("km_existed") and prev.get("km_backup") and os.path.isfile(prev["km_backup"]):
            if not dry_run:
                _atomic_copy_file(prev["km_backup"], km_path)
        elif prev.get("marketplace_entry") is not None and not dry_run:
            km_cur = read_json(km_path, {}) or {}
            km_cur["antigravity-dev"] = prev["marketplace_entry"]
            atomic_write_text(km_path, json.dumps(km_cur, indent=2))

        if cache_present:
            if prev.get("ip_existed") and prev.get("ip_backup") and os.path.isfile(prev["ip_backup"]):
                if not dry_run:
                    _atomic_copy_file(prev["ip_backup"], ip_path)
            elif prev.get("plugin_entry") is not None and not dry_run:
                ip_cur = read_json(ip_path, {"version": 2, "plugins": {}}) or {"version": 2, "plugins": {}}
                ip_cur.setdefault("plugins", {})["antigravity-dev@antigravity-dev"] = prev["plugin_entry"]
                atomic_write_text(ip_path, json.dumps(ip_cur, indent=2))
            res["previous_version_restored"] = {
                "version": prev_ver,
                "method": "cache_present",
                "install_path": redact_home(prev_cache),
            }
        else:
            prev_src = _marketplace_source_from_entry(prev.get("marketplace_entry")) or "https://github.com/nisar87/antigravity-dev"
            claude_cmd = tool_cmd("AGYCTL_CLAUDE", "claude")
            if not dry_run and claude_cmd:
                run_cmd(claude_cmd + ["plugin", "marketplace", "remove", "antigravity-dev"], timeout=60)
                rc_ma, so_ma, se_ma = run_cmd(claude_cmd + ["plugin", "marketplace", "add", prev_src], timeout=120)
                rc_pi, so_pi, se_pi = run_cmd(
                    claude_cmd + ["plugin", "install", "antigravity-dev@antigravity-dev", "--scope", "user", "-y"],
                    timeout=180,
                )
                if rc_ma != 0 or rc_pi != 0:
                    res["previous_version_restore_error"] = (se_pi or se_ma or so_pi or so_ma).strip()
                res["previous_version_restored"] = {
                    "version": prev_ver,
                    "method": "reinstalled_via_claude",
                    "marketplace_source": redact_home(prev_src),
                    "ok": rc_ma == 0 and rc_pi == 0,
                }
            else:
                res["previous_version_restored"] = {
                    "version": prev_ver,
                    "method": "would_reinstall_via_claude" if dry_run else "claude_missing",
                    "marketplace_source": redact_home(prev_src),
                }
    else:
        if not dry_run:
            if "plugin_install" in steps_by_name:
                _rollback_plugin_install(args, steps_by_name["plugin_install"])
            if "marketplaces_add" in steps_by_name:
                _rollback_marketplaces_add(args, steps_by_name["marketplaces_add"])

    # 6. Launcher and shortcuts restore/remove LAST (so uninstall --restore never removes its own launcher mid-flight)
    lstep = steps_by_name.get("launcher_shortcut")
    if lstep and not dry_run:
        l_errs = _rollback_launcher_shortcut(args, lstep)
        if l_errs:
            res["launcher_restore_errors"] = l_errs

    if not dry_run and os.path.isfile(jpath):
        try:
            os.unlink(jpath)
        except OSError:
            pass
    return res


def cmd_uninstall(args):
    sp = settings_path(args)
    sp_key = os.path.normcase(sp)
    active_data = data_dir(args)
    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    if getattr(args, "restore", False):
        jpath = journal_path(args)
        if not os.path.isfile(jpath):
            for cand in _candidate_data_dirs(args, sp):
                cj = os.path.join(cand, "install", "journal.json")
                if os.path.isfile(cj):
                    active_data = cand
                    jpath = cj
                    break
        journal = read_json(jpath) if os.path.isfile(jpath) else None
        if isinstance(journal, dict):
            res = _restore_from_journal(args, journal, jpath, active_data, sp)
            cand_projects = list(known_project_paths(args))
            cwd_wf = find_workflow_root(os.getcwd())
            if cwd_wf and os.path.normcase(cwd_wf) not in {os.path.normcase(p) for p in cand_projects}:
                cand_projects.append(cwd_wf)
            if getattr(args, "project_dir", None):
                np = norm_project(args.project_dir)
                if os.path.normcase(np) not in {os.path.normcase(p) for p in cand_projects}:
                    cand_projects.append(np)
            try:
                caller, _procs, by_pid = _resolve_lock_owner()
            except Exception:
                caller, by_pid = None, {}
            for lp_proj in cand_projects:
                lpath = supervisor_lock_path(lp_proj)
                if not os.path.isfile(lpath):
                    continue
                ldata = read_json(lpath)
                verifiable = _lock_has_verifiable_owner(ldata)
                owned = caller is not None and isinstance(ldata, dict) and _identities_match(ldata.get("owner"), caller)
                live = isinstance(ldata, dict) and _is_lock_live(ldata, by_pid)
                if (owned or (verifiable and not live)) and not args.dry_run:
                    try:
                        with _MutexGuard(lp_proj):
                            if os.path.isfile(lpath):
                                os.unlink(lpath)
                    except OSError:
                        pass
            return out(res)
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
    if not isinstance(hkcu_ent, dict) or not hkcu_ent:
        j_active = read_json(os.path.join(active_data, "install", "journal.json"), {}) or {}
        if isinstance(j_active.get("hkcu_env_backup"), dict) and j_active["hkcu_env_backup"]:
            hkcu_ent = j_active["hkcu_env_backup"]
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
            if "hkcu_env" in man:
                del man["hkcu_env"]
            if man:
                atomic_write_text(mp, json.dumps(man, indent=2))
            elif os.path.isfile(mp):
                os.unlink(mp)
    gdst = os.path.join(active_data, "bin", "agy-guard.exe")
    if not args.dry_run:
        linfo = man.get("launcher")
        if isinstance(linfo, dict):
            lpath = linfo.get("launcher_path")
            lpy = linfo.get("launcher_py_path")
            lac = linfo.get("agyctl_copy_path")
            spath = linfo.get("shortcut_path")
            if linfo.get("shortcut_created") and spath and os.path.isfile(spath):
                try:
                    os.unlink(spath)
                    res["shortcut_removed"] = spath
                except OSError:
                    pass
            dspath = linfo.get("dashboard_shortcut_path")
            if linfo.get("dashboard_shortcut_created") and dspath and os.path.isfile(dspath):
                try:
                    os.unlink(dspath)
                    res["dashboard_shortcut_removed"] = dspath
                except OSError:
                    pass
            for key_flag, path_val, res_key in (
                ("launcher_created", lpath, "launcher_removed"),
                ("launcher_py_created", lpy, "launcher_py_removed"),
                ("agyctl_copy_created", lac, "agyctl_copy_removed"),
            ):
                if linfo.get(key_flag) and path_val and os.path.isfile(path_val):
                    try:
                        os.unlink(path_val)
                        res[res_key] = path_val
                    except OSError:
                        pass
            del man["launcher"]
    remaining = {k: v for k, v in man.items() if k not in ("guard", "launcher")}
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
            if man:
                atomic_write_text(mp, json.dumps(man, indent=2))
            else:
                os.unlink(mp)
        jpath = journal_path(args)
        if os.path.isfile(jpath):
            try:
                os.unlink(jpath)
            except OSError:
                pass
    elif not args.dry_run and man and os.path.isfile(mp):
        atomic_write_text(mp, json.dumps(man, indent=2))
    # Release any caller-owned or stale project supervisor locks across known projects
    cand_projects = list(known_project_paths(args))
    cwd_wf = find_workflow_root(os.getcwd())
    if cwd_wf and os.path.normcase(cwd_wf) not in {os.path.normcase(p) for p in cand_projects}:
        cand_projects.append(cwd_wf)
    if getattr(args, "project_dir", None):
        np = norm_project(args.project_dir)
        if os.path.normcase(np) not in {os.path.normcase(p) for p in cand_projects}:
            cand_projects.append(np)
    try:
        caller, _procs, by_pid = _resolve_lock_owner()
    except Exception:
        caller, by_pid = None, {}
    locks_released = []
    locks_other = []
    for lp_proj in cand_projects:
        lpath = supervisor_lock_path(lp_proj)
        if not os.path.isfile(lpath):
            continue
        ldata = read_json(lpath)
        verifiable = _lock_has_verifiable_owner(ldata)
        owned = caller is not None and isinstance(ldata, dict) and _identities_match(ldata.get("owner"), caller)
        live = isinstance(ldata, dict) and _is_lock_live(ldata, by_pid)
        if owned or (verifiable and not live):
            if args.dry_run:
                locks_released.append(lpath)
            else:
                try:
                    with _MutexGuard(lp_proj):
                        if os.path.isfile(lpath):
                            os.unlink(lpath)
                    locks_released.append(lpath)
                except OSError:
                    pass
        else:
            locks_other.append(lpath)
    if locks_released:
        res["locks_would_release" if args.dry_run else "locks_released"] = locks_released
    if locks_other:
        res["locks_held_by_other"] = locks_other
    return out(res)


def which_tool(name):
    env_map = {
        "python": "AGYCTL_PYTHON",
        "uv": "AGYCTL_UV",
        "git": "AGYCTL_GIT",
        "agy": "AGYCTL_AGY",
        "claude": "AGYCTL_CLAUDE",
    }
    env = env_map[name]
    override = os.environ.get(env, None) if _is_test_mode() else None
    if override is not None:
        if not override.strip():
            return None
        return override.strip()
    if name == "python":
        fake_root = os.environ.get("AGYINST_FAKE_ROOT", "").strip() if _is_test_mode() else ""
        if fake_root:
            c = tool_cmd(env, name)
            return c[-1] if c else None
        return sys.executable
    c = tool_cmd(env, name)
    return c[-1] if c else None


def plugin_installed(args, plugin_id):
    cfg = os.path.dirname(settings_path(args))
    data = read_json(os.path.join(cfg, "plugins", "installed_plugins.json"), {}) or {}
    plugins = data.get("plugins", data)
    return isinstance(plugins, dict) and plugin_id in plugins


def _installed_plugins_map(args):
    cfg = os.path.dirname(settings_path(args))
    data = read_json(os.path.join(cfg, "plugins", "installed_plugins.json"), {}) or {}
    plugins = data.get("plugins", data)
    return dict(plugins) if isinstance(plugins, dict) else {}


def _known_marketplaces_map(args):
    cfg = os.path.dirname(settings_path(args))
    data = read_json(os.path.join(cfg, "plugins", "known_marketplaces.json"), {}) or {}
    return dict(data) if isinstance(data, dict) else {}


def detect_env_conflicts(args, desired, reg_reader=None):
    reg = (reg_reader or read_registry_env)()
    conflicts = []
    for scope_name, reg_map in (("hkcu", reg.get("hkcu") or {}), ("hklm", reg.get("hklm") or {})):
        label = "Windows user environment (HKCU)" if scope_name == "hkcu" else "Windows machine environment (HKLM)"
        for k in MANAGED_ENV_KEYS:
            if k in reg_map:
                cur_val = reg_map[k]["value"]
                dval = desired.get(k)
                if not _env_value_matches(k, cur_val, dval):
                    conflicts.append({
                        "scope": scope_name,
                        "key": k,
                        "current": redact_home(cur_val),
                        "desired": redact_home(dval),
                        "explanation": (
                            "{} has {}={} which differs from the required guard setup ({}). "
                            "Windows environment variables can override settings.json in Claude Desktop / MCP servers (fail closed)."
                            .format(label, k, redact_home(cur_val), redact_home(dval))
                        ),
                    })
    for k in MANAGED_ENV_KEYS:
        if k in os.environ:
            cur_val = os.environ.get(k)
            dval = desired.get(k)
            if not _env_value_matches(k, cur_val, dval):
                conflicts.append({
                    "scope": "process_env",
                    "key": k,
                    "current": redact_home(cur_val),
                    "desired": redact_home(dval),
                    "explanation": (
                        "Current process environment has {}={} which differs from the required guard setup ({}). "
                        "Inherited process environment variables can override settings.json (fail closed)."
                        .format(k, redact_home(cur_val), redact_home(dval))
                    ),
                })
    return conflicts


def _plugin_install_timestamp(args):
    cands = []
    plugins = _installed_plugins_map(args)
    entries = plugins.get("antigravity-dev@antigravity-dev")
    if isinstance(entries, list):
        for ent in entries:
            if isinstance(ent, dict):
                for fld in ("lastUpdated", "installedAt"):
                    ts = parse_iso_utc(ent.get(fld))
                    if ts is not None:
                        cands.append((ts, ent.get(fld)))
    timing = read_json(session_timing_path(args), {}) or {}
    if isinstance(timing, dict):
        ts = parse_iso_utc(timing.get("setup_utc"))
        if ts is not None:
            cands.append((ts, timing.get("setup_utc")))
    j = read_json(journal_path(args), {}) or {}
    if isinstance(j, dict) and j.get("state") == "completed":
        ts = parse_iso_utc(j.get("ended_utc") or j.get("updated_utc"))
        if ts is not None:
            cands.append((ts, j.get("ended_utc") or j.get("updated_utc")))
    if not cands:
        return None, None
    cands.sort(key=lambda x: x[0])
    return cands[-1]


def get_desktop_status(args, procs=None):
    if procs is None:
        try:
            procs = list_processes()
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "desktop_running": False,
                "active_code_sessions": 0,
                "restart_required": False,
                "message": "Could not inspect running Claude Desktop processes.",
            }
    desktop_re = re.compile(r"(?:windowsapps[/\\]claude_[^/\\]*|anthropicclaude[/\\])", re.I)
    code_re = re.compile(r"claude-data[/\\].*[/\\]claude-code[/\\]", re.I)
    desktop_procs = []
    code_procs = []
    for p in procs:
        name_l = (p.get("name") or "").lower()
        base = os.path.splitext(name_l)[0]
        exe_or_cmd = (p.get("executable_path") or "") + " " + (p.get("command_line") or "")
        if base == "claude" and code_re.search(exe_or_cmd):
            code_procs.append(p)
        elif base == "claude" and desktop_re.search(exe_or_cmd):
            desktop_procs.append(p)

    desktop_running = len(desktop_procs) > 0
    started_candidates = [
        (p["creation_ts"], p.get("creation_date"))
        for p in desktop_procs
        if p.get("creation_ts") is not None
    ]
    started_candidates.sort(key=lambda x: x[0])
    desktop_started_ts, desktop_started_utc = started_candidates[0] if started_candidates else (None, None)
    plugin_install_ts, plugin_install_utc = _plugin_install_timestamp(args)

    restart_required = False
    if desktop_running and plugin_install_ts is not None:
        if desktop_started_ts is None or desktop_started_ts < plugin_install_ts:
            restart_required = True

    if restart_required:
        msg = "Claude Desktop must be fully restarted once to see the new plugin"
    elif desktop_running:
        msg = "Claude Desktop is running and up to date (started after plugin install)."
    else:
        msg = "Claude Desktop is not currently running."

    return {
        "ok": True,
        "desktop_running": desktop_running,
        "desktop_process_count": len(desktop_procs),
        "desktop_pids": [p["pid"] for p in desktop_procs],
        "desktop_started_utc": desktop_started_utc,
        "plugin_install_utc": plugin_install_utc,
        "active_code_sessions": len(code_procs),
        "code_session_pids": [p["pid"] for p in code_procs],
        "restart_required": restart_required,
        "message": msg,
    }


def cmd_desktop_status(args):
    st = get_desktop_status(args)
    if getattr(args, "json", False):
        return out(st, 0 if st.get("ok") else 1)
    print("Claude Desktop: {}".format("running" if st.get("desktop_running") else "not running"))
    if st.get("desktop_started_utc"):
        print("Desktop started: {}".format(st["desktop_started_utc"]))
    if st.get("plugin_install_utc"):
        print("Plugin installed: {}".format(st["plugin_install_utc"]))
    print("Active Claude Code sessions: {}".format(st.get("active_code_sessions", 0)))
    print("Restart required: {}".format("yes" if st.get("restart_required") else "no"))
    print(st.get("message", ""))
    return 0 if st.get("ok") else 1


def get_desktop_app_id():
    override = os.environ.get("AGYCTL_DESKTOP_APP_ID", "").strip() if _is_test_mode() else ""
    if override:
        return override
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        "Get-StartApps | Where-Object { $_.AppID -like 'Claude_*!Claude' -or "
        "($_.Name -eq 'Claude' -and $_.AppID -like '*!*' -and $_.AppID -notlike 'Chrome.*') } | "
        "Select-Object Name,AppID | ConvertTo-Json -Compress"
    )
    rc, so, _se = run_cmd(["powershell.exe", "-NoProfile", "-Command", ps], timeout=30)
    if rc != 0 or not so.strip():
        return None
    try:
        data = json.loads(so.strip())
    except Exception:
        return None
    items = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
    for item in items:
        aid = str((item or {}).get("AppID") or "").strip()
        if aid.lower().startswith("claude_") and aid.lower().endswith("!claude"):
            return aid
    for item in items:
        aid = str((item or {}).get("AppID") or "").strip()
        if aid:
            return aid
    return None


def has_active_runs_or_locks(args, procs=None):
    reasons = []
    if procs is None:
        try:
            procs = list_processes()
        except Exception:
            procs = []
    else:
        normed = []
        for item in procs:
            if not isinstance(item, dict):
                continue
            if "creation_ts" in item and "executable_path" in item:
                normed.append(item)
            else:
                np = _normalize_proc_entry(item)
                if np is not None:
                    normed.append(np)
        procs = normed
    by_pid, _children = build_process_index(procs)
    for p in procs:
        if is_agy_guard(p) or is_plugin_agy(p):
            reasons.append("active {} process (pid {})".format(p.get("name"), p.get("pid")))
    for gpath, gst in load_guard_state_files():
        if gst.get("state") == "running":
            gpid = gst.get("guard_pid")
            gstart = parse_iso_utc(gst.get("started_utc"))
            if isinstance(gpid, int) and _is_guard_proc_alive(gpid, gstart, by_pid):
                reasons.append("active guard run (pid {})".format(gpid))
    for path, rec in load_run_records():
        if rec.get("state") == "running":
            pid = rec.get("pid")
            if isinstance(pid, int) and pid in by_pid:
                pname = (by_pid[pid].get("name") or "").lower()
                if pname in ("agy.exe", "agy-guard.exe"):
                    reasons.append("live run record {} (pid {})".format(rec.get("run_id") or os.path.basename(path), pid))
    for proj in known_project_paths(args):
        lpath = supervisor_lock_path(proj)
        if not os.path.isfile(lpath):
            continue
        ldata = read_json(lpath, {}) or {}
        if isinstance(ldata, dict) and _is_lock_live(ldata, by_pid):
            opid = (ldata.get("owner") or {}).get("pid")
            reasons.append("live supervisor lock for {} (pid {})".format(redact_home(proj), opid))
        elif not _lock_has_verifiable_owner(ldata):
            reasons.append("unverified supervisor lock for {} (missing owner creation time)".format(redact_home(proj)))
    return bool(reasons), reasons


def _split_cmd_override(override):
    return [
        t[1:-1] if len(t) >= 2 and t[0] == '"' and t[-1] == '"' else t
        for t in shlex.split(override, posix=False)
    ]


def _default_close_desktop_windows(pids):
    override = os.environ.get("AGYCTL_DESKTOP_CLOSE_CMD", "").strip() if _is_test_mode() else ""
    if override:
        env = os.environ.copy()
        env["AGYCTL_CLOSE_PIDS"] = ",".join(str(p) for p in pids)
        rc, so, se = run_cmd(_split_cmd_override(override), timeout=30, env=env)
        return rc == 0, (se or so).strip()
    if not pids:
        return True, ""
    pid_csv = ",".join(str(int(p)) for p in pids)
    ps = (
        "Get-Process -Id @({}) -ErrorAction SilentlyContinue | "
        "ForEach-Object {{ if ($_.MainWindowHandle -ne 0) {{ [void]$_.CloseMainWindow() }} }}"
    ).format(pid_csv)
    rc, so, se = run_cmd(["powershell.exe", "-NoProfile", "-Command", ps], timeout=30)
    return rc == 0, (se or so).strip()


def _default_launch_desktop_app(app_id):
    override = os.environ.get("AGYCTL_APP_LAUNCHER_CMD", "").strip() if _is_test_mode() else ""
    if override:
        env = os.environ.copy()
        env["AGYCTL_LAUNCH_APP_ID"] = app_id or ""
        rc, so, se = run_cmd(_split_cmd_override(override), timeout=30, env=env)
        return rc == 0, (se or so).strip()
    if not app_id:
        return False, "Claude Desktop AppUserModelID not found"
    target = "shell:AppsFolder\\{}".format(app_id)
    try:
        subprocess.Popen(["explorer.exe", target], close_fds=True)
        return True, ""
    except Exception as exc:
        return False, str(exc)


def desktop_restart_flow(
    args,
    procs_fn=None,
    app_id_fn=None,
    close_fn=None,
    launch_fn=None,
    input_fn=None,
    output_fn=None,
    wait_seconds=None,
    poll_seconds=None,
):
    procs_fn = procs_fn or list_processes
    app_id_fn = app_id_fn or get_desktop_app_id
    close_fn = close_fn or _default_close_desktop_windows
    launch_fn = launch_fn or _default_launch_desktop_app
    if input_fn is None:
        def input_fn(prompt_text=""):
            try:
                sys.stderr.write(prompt_text)
                sys.stderr.flush()
                line = sys.stdin.readline()
                return line.rstrip("\r\n") if line else ""
            except Exception:
                return ""
    output_fn = output_fn or print
    if wait_seconds is None:
        wait_seconds = float(os.environ.get("AGYCTL_DESKTOP_WAIT_SECONDS", "20.0")) if _is_test_mode() else 20.0
    if poll_seconds is None:
        poll_seconds = float(os.environ.get("AGYCTL_DESKTOP_POLL_SECONDS", "0.5")) if _is_test_mode() else 0.5

    def _norm_procs(raw_list):
        out_p = []
        for item in (raw_list or []):
            if not isinstance(item, dict):
                continue
            if "creation_ts" in item and "executable_path" in item:
                out_p.append(item)
            else:
                np = _normalize_proc_entry(item)
                if np is not None:
                    out_p.append(np)
        return out_p

    procs = _norm_procs(procs_fn())
    ds = get_desktop_status(args, procs=procs)
    if not ds.get("desktop_running") or not ds.get("restart_required"):
        return {"ok": True, "action": "not_needed", "desktop_status": ds}, 0

    output_fn("Claude Desktop was started before this plugin was installed or updated, so it cannot see the new skill until restarted.")
    held, reasons = has_active_runs_or_locks(args, procs=procs)
    if held:
        output_fn("An antigravity-dev run is active or a project supervisor lock is held ({}). Do not restart now; finish the active run and run 'antigravity-dev' again.".format("; ".join(reasons)))
        return {"ok": False, "action": "blocked_active_run", "reasons": reasons, "desktop_status": ds}, 3

    sess_count = ds.get("active_code_sessions", 0)
    sess_note = " ({} active)".format(sess_count) if sess_count else ""
    ans = (input_fn("Open Claude Desktop sessions{} will close and can be reopened from the sidebar. Restart Claude Desktop now? [y/N] ".format(sess_note)) or "").strip()
    if not re.match(r"^y(?:es)?$", ans, re.I):
        output_fn("Claude Desktop was not restarted. Restart it later, then run 'antigravity-dev' again.")
        return {"ok": True, "action": "declined", "desktop_status": ds}, 0

    close_ok, close_err = close_fn(ds.get("desktop_pids") or [])
    deadline = time.monotonic() + max(0.0, float(wait_seconds))
    cur_ds = ds
    while True:
        procs = _norm_procs(procs_fn())
        cur_ds = get_desktop_status(args, procs=procs)
        if not cur_ds.get("desktop_running"):
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(max(0.01, float(poll_seconds)))

    if cur_ds.get("desktop_running"):
        output_fn("Claude Desktop is still running. Please quit it from the Windows system tray icon (right-click -> Quit) and press Enter to continue...")
        input_fn("")
        cur_ds = get_desktop_status(args, procs=_norm_procs(procs_fn()))
        if cur_ds.get("desktop_running"):
            output_fn("Claude Desktop is still running; quit it from the tray icon and reopen Claude Desktop manually.")
            return {"ok": False, "action": "still_running", "close_ok": close_ok, "close_err": close_err, "desktop_status": cur_ds}, 1

    app_id = app_id_fn()
    launched, launch_err = launch_fn(app_id)
    if not launched:
        output_fn("Could not relaunch Claude Desktop automatically ({}). Open Claude Desktop from the Start Menu.".format(launch_err))
        return {"ok": False, "action": "launch_failed", "app_id": app_id, "error": launch_err}, 1

    relaunch_wait = float(os.environ.get("AGYCTL_DESKTOP_RELAUNCH_WAIT_SECONDS", "1.0")) if _is_test_mode() else 1.0
    if relaunch_wait > 0:
        time.sleep(min(relaunch_wait, 5.0))
    after_ds = get_desktop_status(args, procs=_norm_procs(procs_fn()))
    output_fn("Claude Desktop restarted.")
    return {"ok": True, "action": "restarted", "app_id": app_id, "desktop_status": after_ds}, 0


def cmd_desktop_restart(args):
    out_fn = (lambda msg: print(msg, file=sys.stderr)) if getattr(args, "json", False) else None
    res, rc = desktop_restart_flow(args, output_fn=out_fn)
    if getattr(args, "json", False):
        return out(res, rc)
    return rc


def compute_effective_env(settings_env, keys=MANAGED_ENV_KEYS):
    eff = {}
    s_env = settings_env if isinstance(settings_env, dict) else {}
    for k in keys:
        if k in s_env and s_env[k] is not None:
            eff[k] = {"value": str(s_env[k]), "source": "settings_json"}
        elif k in os.environ:
            eff[k] = {"value": os.environ[k], "source": "process_env"}
        else:
            eff[k] = {"value": None, "source": "unset"}
    return eff


def journal_path(args):
    return os.path.join(data_dir(args), "install", "journal.json")


def doctor_report(args, fast):
    checks = {}
    for name in ("python", "uv", "git", "agy", "claude"):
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
    eff = compute_effective_env(env)
    checks["settings"] = {"path": sp, "exists": existed, "valid": err is None, "error": err,
                          "managed_keys_present": {k: k in env for k in MANAGED_ENV_KEYS},
                          "agy_bin_is_guard": os.path.normcase(env.get("AGY_BIN", "")) == os.path.normcase(gdst)}
    checks["guard"] = {"source": os.path.isfile(GUARD_SRC), "cs_source": os.path.isfile(GUARD_CS),
                       "installed": os.path.isfile(gdst),
                       "up_to_date": _guard_matches_installed(args, gdst)}
    eff_agy_bin = eff["AGY_BIN"]["value"] or ""
    checks["effective_env"] = {
        k: {"value": redact_home(v["value"]), "source": v["source"]}
        for k, v in eff.items()
    }
    checks["session"] = {
        "AGY_BIN_active": os.path.normcase(eff_agy_bin) == os.path.normcase(gdst),
        "AGY_BIN_source": eff["AGY_BIN"]["source"],
    }
    ekm = (data or {}).get("extraKnownMarketplaces")
    km = _known_marketplaces_map(args)
    has_dep_mp = (
        "agent-delegation-mcp" in km
        or (isinstance(ekm, dict) and (
            "agent-delegation-mcp" in ekm or any("agent-delegation-mcp" in json.dumps(v) for v in ekm.values())
        ))
    )
    checks["dependency_marketplace_present"] = has_dep_mp
    checks["antigravity_dev_installed"] = plugin_installed(args, "antigravity-dev@antigravity-dev")
    checks["agent_delegation_installed"] = plugin_installed(args, "agent-delegation@agent-delegation-mcp")
    desired = _desired_managed_env(args, env)
    checks["env_conflicts"] = detect_env_conflicts(args, desired)
    j = read_json(journal_path(args))
    checks["journal"] = {
        "exists": isinstance(j, dict),
        "state": j.get("state") if isinstance(j, dict) else None,
        "error": j.get("error") if isinstance(j, dict) else None,
    }
    lpath = os.path.join(data_dir(args), "bin", "antigravity-dev.cmd")
    lpy = os.path.join(data_dir(args), "bin", "launcher.py")
    checks["launcher"] = {
        "path": redact_home(lpath),
        "exists": os.path.isfile(lpath) and os.path.isfile(lpy),
    }
    checks["desktop"] = get_desktop_status(args)
    checks["unresolved_incidents"] = len(list_unresolved_incidents(args))
    checks["elevated_admin"] = is_elevated_admin()
    return checks


def _doctor_summary_lines(report):
    c = report["checks"]
    lines = ["Antigravity Dev Doctor ({})".format("OK" if report["ok"] else "NEEDS ATTENTION")]
    tools_str = ", ".join(
        "{}:{}".format(t, "OK" if c[t]["found"] else "MISSING")
        for t in ("claude", "python", "uv", "git", "agy")
    )
    lines.append("Tools: " + tools_str)
    g = c["guard"]
    g_state = "OK (up to date)" if g["up_to_date"] else ("OUTDATED (run repair)" if g["installed"] else "MISSING")
    lines.append("Guard: " + g_state)
    s = c["settings"]
    s_state = "OK" if (s["valid"] and s["agy_bin_is_guard"]) else ("INVALID JSON" if not s["valid"] else "NEEDS SETUP")
    lines.append("Settings ({}): {}".format(redact_home(s["path"]), s_state))
    lines.append("Plugins: antigravity-dev={}, agent-delegation={}".format(
        "installed" if c.get("antigravity_dev_installed") else "missing",
        "installed" if c.get("agent_delegation_installed") else "missing",
    ))
    if c.get("env_conflicts"):
        lines.append("Environment conflicts (fail closed; run `agyctl repair` for HKCU or fix HKLM/parent env):")
        for conf in c["env_conflicts"]:
            lines.append("  - [{}] {}={}".format(conf["scope"], conf["key"], conf["current"]))
    if c.get("journal", {}).get("exists"):
        j = c["journal"]
        lines.append("Install journal: state={}{}".format(j["state"], " ({})".format(j["error"]) if j.get("error") else ""))
    if report.get("warnings"):
        for w in report["warnings"]:
            lines.append("Warning: " + w)
    if report.get("problems"):
        lines.append("Problems: " + ", ".join(report["problems"]))
        lines.append("Next step: run `agyctl.py repair` (or `agyctl.py install --yes-consented`).")
    else:
        lines.append("All core checks passed.")
    return lines


def cmd_doctor(args):
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        if getattr(args, "json", False):
            return out({"ok": False, "problems": ["plugin_data_dir_missing"], "error": dd_err}, 2)
        print(dd_err)
        return 2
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
    if c.get("env_conflicts"):
        problems.append("env_conflicts")
    if c.get("unresolved_incidents"):
        problems.append("unresolved_incidents")
    warnings = []
    if c.get("elevated_admin"):
        warnings.append(
            "elevated_admin: running as elevated administrator; NTFS config-lock deny ACLs are not enforced against elevated processes"
        )
    payload = {"ok": not problems, "problems": problems, "warnings": warnings, "checks": c}
    rc = 0 if not problems else 1
    if getattr(args, "json", False):
        return out(payload, rc)
    for line in _doctor_summary_lines(payload):
        print(line)
    return rc


INSTALL_STEP_ORDER = (
    "marketplaces_add",
    "plugin_install",
    "verify_versions",
    "guard_build_and_test",
    "launcher_shortcut",
    "settings_env",
    "hkcu_env",
)


def _new_install_run_id():
    rand = hashlib.sha256(os.urandom(8)).hexdigest()[:6]
    return "{}-{}".format(now_utc().strftime("%Y%m%dT%H%M%SZ"), rand)


def _install_backup_dir(args):
    return os.path.join(data_dir(args), "install", "backups")


def _backup_file(path, bdir, prefix):
    if not path or not os.path.isfile(path):
        return None
    os.makedirs(bdir, exist_ok=True)
    bpath = os.path.join(bdir, "{}-{}.bak".format(prefix, now_utc().strftime("%Y%m%dT%H%M%S%fZ")))
    shutil.copyfile(path, bpath)
    return bpath


def _restore_file_from_backup(backup_path, dest_path, created_by_run):
    if created_by_run:
        if os.path.isfile(dest_path):
            os.unlink(dest_path)
        return
    if backup_path and os.path.isfile(backup_path):
        os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".restore-", dir=os.path.dirname(dest_path) or ".")
        try:
            os.close(fd)
            shutil.copyfile(backup_path, tmp)
            os.replace(tmp, dest_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def _guard_self_test(exe_path):
    if _is_test_mode() and os.environ.get("AGYCTL_GUARD_SELFTEST_FAIL") == "1":
        return False, "forced guard self-test failure (AGYCTL_GUARD_SELFTEST_FAIL=1)"
    if not os.path.isfile(exe_path):
        return False, "guard executable missing for self-test: " + exe_path
    st_dir = tempfile.mkdtemp(prefix="agy-selftest-")
    try:
        st_py = os.path.join(st_dir, "selftest.py")
        with open(st_py, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("print('AGY_GUARD_SELFTEST_OK')\n")
        state_dir = os.path.join(st_dir, "state")
        os.makedirs(state_dir, exist_ok=True)
        env = os.environ.copy()
        env["AGY_GUARD_REAL_AGY"] = sys.executable
        env["AGY_GUARD_TARGET_PREFIX"] = ""
        env["AGY_GUARD_STATE_DIR"] = state_dir
        env["AGY_GUARD_LOCK_NAMESPACE"] = "selftest-{}-{}".format(os.getpid(), int(time.time() * 1000))
        env["AGY_GUARD_FORCE_JSON"] = "0"
        env.pop("AGY_GUARD_MAX_SECONDS", None)
        rc, so, se = run_cmd([exe_path, "-B", st_py, "--print", "selftest"], cwd=st_dir, timeout=30, env=env)
        if rc != 0 or "AGY_GUARD_SELFTEST_OK" not in so:
            return False, "guard self-test failed (rc={}): {}".format(rc, (se or so).strip()[:200])
        state_files = glob.glob(os.path.join(state_dir, "*.json"))
        if not state_files:
            return False, "guard self-test did not write state file"
        st_data = read_json(state_files[0], {}) or {}
        if st_data.get("state") != "exited" or st_data.get("exit_code") != 0 or not st_data.get("ended_utc"):
            return False, "guard self-test state invalid (pre-0.10 guard?): {}".format(json.dumps(st_data))
        return True, None
    except Exception as exc:
        return False, "guard self-test error: {}".format(exc)
    finally:
        shutil.rmtree(st_dir, ignore_errors=True)


def _build_and_selftest_guard(args, allow_prebuilt=True):
    gdst = guard_dst(args)
    os.makedirs(os.path.dirname(gdst), exist_ok=True)
    tmp = gdst + ".new"
    if os.path.isfile(tmp):
        try:
            os.unlink(tmp)
        except OSError:
            pass
    csc = _find_csc()
    if csc and os.path.isfile(GUARD_CS):
        cmd = csc + ["/nologo", "/optimize+", "/target:exe", "/out:" + tmp, GUARD_CS]
        rc, so, se = run_cmd(cmd, timeout=120)
        if rc != 0 or not os.path.isfile(tmp):
            if os.path.isfile(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            return None, "guard compilation failed: {}".format((se or so or "csc exited {}".format(rc)).strip())
        method = "compiled_from_source"
    else:
        if not allow_prebuilt or (_is_test_mode() and os.environ.get("AGYCTL_NO_PREBUILT_FALLBACK") == "1"):
            return None, "csc.exe not found and prebuilt fallback disabled"
        expected = _expected_guard_sha256()
        if not expected:
            return None, "missing guard/agy-guard.exe.sha256; cannot verify prebuilt agy-guard.exe"
        if not os.path.isfile(GUARD_SRC):
            return None, "missing prebuilt tools/agy-guard.exe"
        actual = (file_sha256(GUARD_SRC) or "").lower()
        if actual != expected:
            return None, "refusing prebuilt agy-guard.exe: SHA-256 mismatch (expected {}, got {})".format(expected, actual)
        shutil.copyfile(GUARD_SRC, tmp)
        method = "prebuilt_fallback"

    built_sha = file_sha256(tmp)
    if not built_sha:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return None, "failed to hash built agy-guard.exe"

    st_ok, st_err = _guard_self_test(tmp)
    if not st_ok:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return None, st_err

    try:
        os.replace(tmp, gdst)
    except OSError as exc:
        if os.path.isfile(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return None, "cannot replace guard (in use?): {}".format(exc)

    final_sha = file_sha256(gdst)
    if final_sha != built_sha:
        return None, "installed guard SHA-256 mismatch after replace"
    return {
        "method": method,
        "source_sha256": file_sha256(GUARD_CS) if os.path.isfile(GUARD_CS) else None,
        "installed_sha256": final_sha,
        "path": gdst,
        "selftest": "ok",
    }, None


def _start_menu_dir():
    override = os.environ.get("AGYCTL_START_MENU_DIR", "").strip() if _is_test_mode() else ""
    if override:
        return os.path.abspath(override)
    fake_root = os.environ.get("AGYINST_FAKE_ROOT", "").strip() if _is_test_mode() else ""
    if fake_root:
        return os.path.abspath(os.path.join(fake_root, "StartMenu"))
    appdata = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.abspath(os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs"))


def _create_shortcut(lnk_path, target_path, working_dir, description, arguments=None):
    if _is_test_mode() and os.environ.get("AGYCTL_FAIL_SHORTCUT") == "1":
        return False, "forced shortcut failure (AGYCTL_FAIL_SHORTCUT=1)"
    os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$s = $ws.CreateShortcut($env:AGY_LNK_PATH); "
        "$s.TargetPath = $env:AGY_LNK_TARGET; "
        "$s.WorkingDirectory = $env:AGY_LNK_WORKDIR; "
        "$s.Description = $env:AGY_LNK_DESC; "
        "if ($env:AGY_LNK_ARGS) { $s.Arguments = $env:AGY_LNK_ARGS }; "
        "$s.Save()"
    )
    env = os.environ.copy()
    env["AGY_LNK_PATH"] = lnk_path
    env["AGY_LNK_TARGET"] = target_path
    env["AGY_LNK_WORKDIR"] = working_dir
    env["AGY_LNK_DESC"] = description
    if arguments:
        env["AGY_LNK_ARGS"] = str(arguments)
    else:
        env.pop("AGY_LNK_ARGS", None)
    rc, so, se = run_cmd(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script], timeout=30, env=env)
    if rc != 0 or not os.path.isfile(lnk_path):
        return False, "failed to create Start-menu shortcut: {}".format((se or so or "rc={}".format(rc)).strip())
    return True, None


def _save_journal(jpath, journal):
    journal["updated_utc"] = iso(now_utc())
    atomic_write_text(jpath, json.dumps(journal, indent=2) + "\n")


def _step_marketplaces_add(args, step, upgrade=False):
    claude_cmd = tool_cmd("AGYCTL_CLAUDE", "claude")
    if not claude_cmd:
        return False, "claude CLI not found", False
    km = _known_marketplaces_map(args)
    pre = step.setdefault("pre_existing", {})
    added = step.setdefault("added", [])
    tag = getattr(args, "tag", None) or "v0.10.0"
    repo_url = "https://github.com/nisar87/antigravity-dev"
    main_src = getattr(args, "marketplace_source", None) or "{}#{}".format(repo_url, tag)
    targets = [
        ("agent-delegation-mcp", "artcar12/agent-delegation-mcp"),
        ("antigravity-dev", main_src),
    ]
    changed = False
    for mp_name, mp_src in targets:
        if mp_name == "antigravity-dev" and upgrade and mp_name in km and mp_name not in added and not step.get("upgraded_marketplace"):
            pre[mp_name] = True
            pre.setdefault("antigravity_dev_entry", km.get(mp_name))
            rc, so, se = run_cmd(claude_cmd + ["plugin", "marketplace", "add", mp_src], timeout=120)
            if rc != 0:
                run_cmd(claude_cmd + ["plugin", "marketplace", "remove", mp_name], timeout=60)
                rc, so, se = run_cmd(claude_cmd + ["plugin", "marketplace", "add", mp_src], timeout=120)
            if rc != 0:
                return False, "marketplace add {} failed (rc={}): {}".format(mp_name, rc, (se or so).strip()), changed
            step["upgraded_marketplace"] = True
            changed = True
            continue
        if mp_name in km and mp_name not in added:
            pre[mp_name] = True
            continue
        if mp_name in added:
            continue
        pre.setdefault(mp_name, False)
        rc, so, se = run_cmd(claude_cmd + ["plugin", "marketplace", "add", mp_src], timeout=120)
        if rc != 0:
            return False, "marketplace add {} failed (rc={}): {}".format(mp_name, rc, (se or so).strip()), changed
        added.append(mp_name)
        changed = True
    step["detail"] = {"targets": [t[0] for t in targets], "added": list(added), "pre_existing": dict(pre),
                      "upgraded": bool(step.get("upgraded_marketplace"))}
    return True, None, changed


def _rollback_marketplaces_add(args, step):
    claude_cmd = tool_cmd("AGYCTL_CLAUDE", "claude")
    added = list(step.get("added") or [])
    pre = step.get("pre_existing") or {}
    errors = []
    if claude_cmd:
        for mp_name in reversed(added):
            if pre.get(mp_name):
                continue
            rc, so, se = run_cmd(claude_cmd + ["plugin", "marketplace", "remove", mp_name], timeout=60)
            if rc != 0:
                errors.append("marketplace remove {}: {}".format(mp_name, (se or so).strip()))
    return errors


def _step_plugin_install(args, step, upgrade=False):
    claude_cmd = tool_cmd("AGYCTL_CLAUDE", "claude")
    if not claude_cmd:
        return False, "claude CLI not found", False
    pre_plugins = _installed_plugins_map(args)
    pre = step.setdefault("pre_existing", {})
    added = step.setdefault("added", [])
    for pid in ("antigravity-dev@antigravity-dev", "agent-delegation@agent-delegation-mcp"):
        if pid not in pre:
            pre[pid] = pid in pre_plugins
    changed = False
    if upgrade and "antigravity-dev@antigravity-dev" in pre_plugins and not step.get("upgraded_plugin"):
        pre.setdefault("antigravity_dev_entry", pre_plugins.get("antigravity-dev@antigravity-dev"))
        rc, so, se = run_cmd(claude_cmd + ["plugin", "install", "antigravity-dev@antigravity-dev", "--scope", "user", "-y"], timeout=180)
        if rc != 0:
            return False, "plugin install antigravity-dev failed (rc={}): {}".format(rc, (se or so).strip()), changed
        step["upgraded_plugin"] = True
        changed = True
    elif "antigravity-dev@antigravity-dev" not in pre_plugins and "antigravity-dev@antigravity-dev" not in added:
        rc, so, se = run_cmd(claude_cmd + ["plugin", "install", "antigravity-dev@antigravity-dev", "--scope", "user", "-y"], timeout=180)
        if rc != 0:
            return False, "plugin install antigravity-dev failed (rc={}): {}".format(rc, (se or so).strip()), changed
        added.append("antigravity-dev@antigravity-dev")
        changed = True
    cur_plugins = _installed_plugins_map(args)
    if "agent-delegation@agent-delegation-mcp" in cur_plugins and not pre.get("agent-delegation@agent-delegation-mcp"):
        if "agent-delegation@agent-delegation-mcp" not in added:
            added.append("agent-delegation@agent-delegation-mcp")
    elif "agent-delegation@agent-delegation-mcp" not in cur_plugins and "agent-delegation@agent-delegation-mcp" not in added:
        rc, so, se = run_cmd(claude_cmd + ["plugin", "install", "agent-delegation@agent-delegation-mcp", "--scope", "user", "-y"], timeout=180)
        if rc != 0:
            return False, "plugin install agent-delegation failed (rc={}): {}".format(rc, (se or so).strip()), changed
        added.append("agent-delegation@agent-delegation-mcp")
        changed = True
    step["detail"] = {"added": list(added), "pre_existing": dict(pre)}
    return True, None, changed


def _rollback_plugin_install(args, step):
    claude_cmd = tool_cmd("AGYCTL_CLAUDE", "claude")
    added = list(step.get("added") or [])
    pre = step.get("pre_existing") or {}
    errors = []
    if claude_cmd:
        for pid in reversed(added):
            if pre.get(pid):
                continue
            rc, so, se = run_cmd(claude_cmd + ["plugin", "uninstall", pid, "--scope", "user"], timeout=60)
            if rc != 0:
                errors.append("plugin uninstall {}: {}".format(pid, (se or so).strip()))
    return errors


def _step_verify_versions(args, step):
    plugins = _installed_plugins_map(args)
    versions = {}
    for pid in ("antigravity-dev@antigravity-dev", "agent-delegation@agent-delegation-mcp"):
        entries = plugins.get(pid)
        if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
            return False, "required plugin not installed: {}".format(pid), False
        ver = str(entries[0].get("version") or "").strip()
        if not ver:
            return False, "installed plugin missing version: {}".format(pid), False
        versions[pid] = ver
    proot = getattr(args, "plugin_root", None) or PLUGIN_ROOT
    pj = read_json(os.path.join(proot, ".claude-plugin", "plugin.json"), {}) or {}
    expected_ver = str(pj.get("version") or "").strip()
    if expected_ver and versions["antigravity-dev@antigravity-dev"] != expected_ver:
        return False, "antigravity-dev version mismatch: installed {} != expected {}".format(
            versions["antigravity-dev@antigravity-dev"], expected_ver
        ), False
    step["detail"] = {"versions": versions, "expected_antigravity_dev": expected_ver or None}
    return True, None, False


def _step_guard_build_and_test(args, step, force_rebuild=False):
    gdst = guard_dst(args)
    pre = step.setdefault("pre_existing", {})
    if "guard_existed" not in pre:
        pre["guard_existed"] = os.path.isfile(gdst)
        if pre["guard_existed"]:
            pre["guard_backup"] = _backup_file(gdst, _install_backup_dir(args), "agy-guard.exe")
        mp = manifest_path(args)
        pre["manifest_existed"] = os.path.isfile(mp)
        pre["manifest_backup"] = _backup_file(mp, _install_backup_dir(args), "setup-manifest-guard")

    if not force_rebuild and _guard_matches_installed(args, gdst):
        st_ok, st_err = _guard_self_test(gdst)
        if st_ok:
            step["detail"] = {"reused": True, "path": gdst, "installed_sha256": file_sha256(gdst), "selftest": "ok"}
            return True, None, False

    guard_rec, err = _build_and_selftest_guard(args, allow_prebuilt=True)
    if err:
        return False, err, False

    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    man["guard"] = guard_rec
    atomic_write_text(mp, json.dumps(man, indent=2))
    step["added"] = {"guard_created": not pre["guard_existed"], "path": gdst}
    step["detail"] = guard_rec
    return True, None, True


def _rollback_guard_build_and_test(args, step):
    gdst = guard_dst(args)
    pre = step.get("pre_existing") or {}
    errors = []
    try:
        if pre.get("guard_existed"):
            _restore_file_from_backup(pre.get("guard_backup"), gdst, False)
        elif os.path.isfile(gdst):
            os.unlink(gdst)
            try:
                os.rmdir(os.path.dirname(gdst))
            except OSError:
                pass
    except Exception as exc:
        errors.append("restore guard: {}".format(exc))
    mp = manifest_path(args)
    try:
        if "manifest_existed" in pre:
            _restore_file_from_backup(pre.get("manifest_backup"), mp, not pre.get("manifest_existed"))
    except Exception as exc:
        errors.append("restore manifest: {}".format(exc))
    return errors


def _resolve_launcher_source(args):
    explicit = getattr(args, "launcher_source", None)
    if explicit and os.path.isfile(explicit):
        return os.path.abspath(explicit)
    proot = getattr(args, "plugin_root", None) or PLUGIN_ROOT
    for cand in (
        os.path.abspath(os.path.join(proot, "..", "..", "tools", "launcher.py")),
        os.path.abspath(os.path.join(PLUGIN_ROOT, "..", "..", "tools", "launcher.py")),
        os.path.abspath(os.path.join(proot, "tools", "launcher.py")),
        os.path.join(data_dir(args), "bin", "launcher.py"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _sync_file_if_changed(src_path, dst_path):
    with open(src_path, "rb") as fh:
        want = fh.read()
    if os.path.isfile(dst_path):
        with open(dst_path, "rb") as fh:
            if fh.read() == want:
                return False
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(dst_path))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(want)
        os.replace(tmp, dst_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def _step_launcher_shortcut(args, step, input_fn=None):
    bin_dir = os.path.join(data_dir(args), "bin")
    lpath = os.path.join(bin_dir, "antigravity-dev.cmd")
    lpy = os.path.join(bin_dir, "launcher.py")
    lac = os.path.join(bin_dir, "agyctl.py")
    spath = os.path.join(_start_menu_dir(), "Antigravity Dev.lnk")
    dspath = os.path.join(_start_menu_dir(), "Antigravity Dev Dashboard.lnk")
    pre = step.setdefault("pre_existing", {})
    if "launcher_existed" not in pre:
        pre["launcher_existed"] = os.path.isfile(lpath)
        if pre["launcher_existed"]:
            pre["launcher_backup"] = _backup_file(lpath, _install_backup_dir(args), "launcher")
    if "launcher_py_existed" not in pre:
        pre["launcher_py_existed"] = os.path.isfile(lpy)
        if pre["launcher_py_existed"]:
            pre["launcher_py_backup"] = _backup_file(lpy, _install_backup_dir(args), "launcher-py")
    if "agyctl_copy_existed" not in pre:
        pre["agyctl_copy_existed"] = os.path.isfile(lac)
        if pre["agyctl_copy_existed"]:
            pre["agyctl_copy_backup"] = _backup_file(lac, _install_backup_dir(args), "agyctl-copy")
    if "shortcut_existed" not in pre:
        pre["shortcut_existed"] = os.path.isfile(spath)
        if pre["shortcut_existed"]:
            pre["shortcut_backup"] = _backup_file(spath, _install_backup_dir(args), "shortcut")
    if "dashboard_shortcut_existed" not in pre:
        pre["dashboard_shortcut_existed"] = os.path.isfile(dspath)
        if pre["dashboard_shortcut_existed"]:
            pre["dashboard_shortcut_backup"] = _backup_file(dspath, _install_backup_dir(args), "dashboard-shortcut")

    launcher_src = _resolve_launcher_source(args)
    if not launcher_src:
        return False, "tools/launcher.py not found for launcher installation", False

    py_exe = which_tool("python") or sys.executable
    target_body = getattr(args, "launcher_target", None)
    shim_body = target_body or (
        "@echo off\r\n"
        "(goto) 2>nul & \"{}\" -B \"%~dp0launcher.py\" --data-dir \"{}\" %*\r\n".format(py_exe, data_dir(args))
    )

    changed = False
    if _sync_file_if_changed(launcher_src, lpy):
        changed = True
    agyctl_src = os.path.join(getattr(args, "plugin_root", None) or PLUGIN_ROOT, "tools", "agyctl.py")
    if not os.path.isfile(agyctl_src):
        agyctl_src = os.path.abspath(__file__)
    if _sync_file_if_changed(agyctl_src, lac):
        changed = True

    cur_shim_bytes = None
    if os.path.isfile(lpath):
        with open(lpath, "rb") as fh:
            cur_shim_bytes = fh.read()
    if cur_shim_bytes != shim_body.encode("utf-8"):
        atomic_write_text(lpath, shim_body)
        changed = True
    home_dir = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    if not os.path.isfile(spath) or changed:
        ok, err = _create_shortcut(spath, lpath, home_dir, "Antigravity Dev Launcher")
        if not ok:
            return False, err, changed
        changed = True

    # Optional Dashboard Start-menu shortcut: created ONLY with explicit consent
    dash_consented = bool(getattr(args, "dashboard_shortcut", False))
    non_interactive = bool(
        getattr(args, "yes", False)
        or getattr(args, "yes_consented", False)
        or getattr(args, "json", False)
    )
    if not dash_consented and not non_interactive and (input_fn is not None or sys.stdin.isatty()):
        if input_fn is None:
            def ask(prompt_text=""):
                try:
                    sys.stderr.write(prompt_text)
                    sys.stderr.flush()
                    line = sys.stdin.readline()
                    return line.rstrip("\r\n") if line else ""
                except Exception:
                    return ""
        else:
            ask = input_fn
        try:
            ans = (ask("Create a Start-menu shortcut for Antigravity Dev Dashboard? [y/N] ") or "").strip()
        except EOFError:
            ans = ""
        dash_consented = bool(re.match(r"^y(?:es)?$", ans, re.I))

    dash_created = False
    if dash_consented:
        if not os.path.isfile(dspath) or changed:
            ok_d, err_d = _create_shortcut(
                dspath,
                lpath,
                home_dir,
                "Antigravity Dev Telemetry Dashboard",
                arguments="dashboard",
            )
            if not ok_d:
                return False, err_d, changed
            changed = True
        dash_created = not pre["dashboard_shortcut_existed"]

    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    prior_linfo = man.get("launcher") if isinstance(man.get("launcher"), dict) else {}
    eff_dash_created = dash_created or bool(prior_linfo.get("dashboard_shortcut_created"))
    eff_dash_path = dspath if (dash_consented or os.path.isfile(dspath)) else prior_linfo.get("dashboard_shortcut_path")
    man["launcher"] = {
        "launcher_path": lpath,
        "launcher_py_path": lpy,
        "agyctl_copy_path": lac,
        "shortcut_path": spath,
        "launcher_created": not pre["launcher_existed"],
        "launcher_py_created": not pre["launcher_py_existed"],
        "agyctl_copy_created": not pre["agyctl_copy_existed"],
        "shortcut_created": not pre["shortcut_existed"],
        "dashboard_shortcut_path": eff_dash_path,
        "dashboard_shortcut_created": eff_dash_created,
    }
    atomic_write_text(mp, json.dumps(man, indent=2))
    step["added"] = {
        "launcher_path": lpath,
        "launcher_py_path": lpy,
        "agyctl_copy_path": lac,
        "shortcut_path": spath,
        "launcher_created": not pre["launcher_existed"],
        "launcher_py_created": not pre["launcher_py_existed"],
        "agyctl_copy_created": not pre["agyctl_copy_existed"],
        "shortcut_created": not pre["shortcut_existed"],
        "dashboard_shortcut_path": dspath if dash_consented else None,
        "dashboard_shortcut_created": dash_created,
    }
    step["detail"] = {
        "launcher_path": lpath,
        "launcher_py_path": lpy,
        "shortcut_path": spath,
        "dashboard_shortcut_path": dspath if dash_consented else None,
        "dashboard_shortcut_skipped": not dash_consented,
        "reused": not changed,
    }
    return True, None, changed


def _rollback_launcher_shortcut(args, step):
    pre = step.get("pre_existing") or {}
    added = step.get("added") or {}
    bin_dir = os.path.join(data_dir(args), "bin")
    lpath = added.get("launcher_path") or os.path.join(bin_dir, "antigravity-dev.cmd")
    lpy = added.get("launcher_py_path") or os.path.join(bin_dir, "launcher.py")
    lac = added.get("agyctl_copy_path") or os.path.join(bin_dir, "agyctl.py")
    spath = added.get("shortcut_path") or os.path.join(_start_menu_dir(), "Antigravity Dev.lnk")
    dspath = added.get("dashboard_shortcut_path") or os.path.join(_start_menu_dir(), "Antigravity Dev Dashboard.lnk")
    errors = []
    for existed_key, backup_key, dest_path, label in (
        ("dashboard_shortcut_existed", "dashboard_shortcut_backup", dspath, "dashboard shortcut"),
        ("shortcut_existed", "shortcut_backup", spath, "shortcut"),
        ("launcher_existed", "launcher_backup", lpath, "launcher"),
        ("launcher_py_existed", "launcher_py_backup", lpy, "launcher.py"),
        ("agyctl_copy_existed", "agyctl_copy_backup", lac, "agyctl.py"),
    ):
        try:
            if existed_key in pre and (label != "dashboard shortcut" or added.get("dashboard_shortcut_created") or pre.get(existed_key)):
                _restore_file_from_backup(pre.get(backup_key), dest_path, not pre.get(existed_key))
        except Exception as exc:
            errors.append("restore {}: {}".format(label, exc))
    return errors


def _migrate_desired_env(args, cur_env, preserve_existing=False):
    want, model_note = desired_env(args, cur_env)
    if preserve_existing and isinstance(cur_env, dict):
        if cur_env.get("AGY_MCP_MODEL"):
            want["AGY_MCP_MODEL"] = str(cur_env["AGY_MCP_MODEL"])
            model_note = None
        for k in NUMERIC_TIMEOUT_KEYS:
            if k in cur_env and _env_value_matches(k, cur_env[k], want[k]):
                want[k] = str(cur_env[k])
    return want, model_note


def _step_settings_env(args, step, preserve_existing=False):
    gdst = guard_dst(args)
    if not os.path.isfile(gdst):
        return False, "refusing to write settings.json: agy-guard.exe missing at " + gdst, False
    sp = settings_path(args)
    data, existed, err = load_settings_for_edit(sp)
    if err:
        return False, err, False

    cur_env = dict(data.get("env") or {})
    want, model_note = _migrate_desired_env(args, cur_env, preserve_existing=preserve_existing)
    changes = {k: {"from": cur_env.get(k), "to": v} for k, v in want.items() if cur_env.get(k) != v}

    pre = step.setdefault("pre_existing", {})
    if "settings_existed" not in pre:
        pre["settings_existed"] = existed
        if existed:
            pre["settings_backup"] = _backup_file(sp, _install_backup_dir(args), "settings")
        mp = manifest_path(args)
        pre["manifest_existed"] = os.path.isfile(mp)
        pre["manifest_backup"] = _backup_file(mp, _install_backup_dir(args), "setup-manifest-settings")

    if not changes:
        step["detail"] = {"changed": False, "settings": sp, "model_note": model_note}
        return True, None, False

    data.setdefault("env", {})
    data["env"].update(want)
    atomic_write_text(sp, json.dumps(data, indent=2) + "\n")

    mp = manifest_path(args)
    man = read_json(mp, {}) or {}
    sp_key = os.path.normcase(sp)
    ent = man.setdefault(sp_key, {"settings": sp, "file_created": not existed, "keys": {}})
    for k, v in want.items():
        if k not in ent["keys"]:
            ent["keys"][k] = {"previous_present": k in cur_env, "previous": cur_env.get(k), "set": v}
        else:
            ent["keys"][k]["set"] = v
    atomic_write_text(mp, json.dumps(man, indent=2))
    _update_session_timing(args, setup_utc=iso_us(now_utc()))

    step["added"] = {"settings_created": not pre["settings_existed"], "changes": changes}
    step["detail"] = {
        "changed": True,
        "settings": sp,
        "backup": pre.get("settings_backup"),
        "env_changes": changes,
        "model_note": model_note,
    }
    return True, None, True


def _rollback_settings_env(args, step):
    sp = settings_path(args)
    mp = manifest_path(args)
    pre = step.get("pre_existing") or {}
    errors = []
    try:
        if "settings_existed" in pre:
            _restore_file_from_backup(pre.get("settings_backup"), sp, not pre.get("settings_existed"))
    except Exception as exc:
        errors.append("restore settings: {}".format(exc))
    try:
        if "manifest_existed" in pre:
            _restore_file_from_backup(pre.get("manifest_backup"), mp, not pre.get("manifest_existed"))
    except Exception as exc:
        errors.append("restore manifest: {}".format(exc))
    return errors


def _step_hkcu_env(args, step, preserve_existing=False, yes=False, input_fn=None):
    gdst = guard_dst(args)
    if not os.path.isfile(gdst):
        return False, "refusing to write HKCU env: agy-guard.exe missing at " + gdst, False
    sp = settings_path(args)
    data, _existed, err = load_settings_for_edit(sp)
    if err:
        return False, err, False
    cur_env = dict((data or {}).get("env") or {})
    desired, _ = _migrate_desired_env(args, cur_env, preserve_existing=preserve_existing)
    desired["AGY_BIN"] = gdst
    reg = read_registry_env()
    changes, hklm_blockers = _compute_hkcu_plan(desired, reg)
    if not changes:
        step["detail"] = {"status": "no_changes", "hklm_blockers": hklm_blockers}
        return True, None, False
    if not yes:
        if input_fn is None:
            def input_fn(prompt_text=""):
                try:
                    sys.stderr.write(prompt_text)
                    sys.stderr.flush()
                    line = sys.stdin.readline()
                    return line.rstrip("\r\n") if line else ""
                except Exception:
                    return ""
        keys_str = ", ".join(sorted(changes.keys()))
        ans = (input_fn(
            "Windows user environment (HKCU) needs update for {} -> guard setup. Update HKCU now? [y/N] ".format(keys_str)
        ) or "").strip()
        if not re.match(r"^y(?:es)?$", ans, re.I):
            step["detail"] = {
                "status": "declined",
                "planned": {k: {"from": v["from"], "to": v["to"]} for k, v in changes.items()},
                "hklm_blockers": hklm_blockers,
            }
            return True, None, False

    mp = manifest_path(args)
    pre = step.setdefault("pre_existing", {})
    if "manifest_existed" not in pre:
        pre["manifest_existed"] = os.path.isfile(mp)
        pre["manifest_backup"] = _backup_file(mp, _install_backup_dir(args), "setup-manifest-hkcu")
    pre_hkcu = pre.setdefault("hkcu", {})
    for k, info in changes.items():
        if k not in pre_hkcu:
            pre_hkcu[k] = {
                "previous_present": bool(info["previous_present"]),
                "previous": info["previous"],
                "previous_type": info["previous_type"],
                "set": info["desired_raw"],
                "set_type": info["type"],
            }
    public_changes, hkcu_man, broadcast_ok = _apply_hkcu_plan_with_backup(
        args, changes, target_data_dir=data_dir(args)
    )
    step["added"] = {"hkcu_keys": sorted(public_changes.keys())}
    step["detail"] = {
        "status": "applied",
        "changes": public_changes,
        "backup": hkcu_man,
        "broadcast_wm_settingchange": bool(broadcast_ok),
        "hklm_blockers": hklm_blockers,
    }
    return True, None, True


def _rollback_hkcu_env(args, step):
    pre = step.get("pre_existing") or {}
    pre_hkcu = pre.get("hkcu") or {}
    errors = []
    if pre_hkcu:
        try:
            cur_hkcu = read_registry_env()["hkcu"]
            updates = {}
            deletes = []
            for k, info in pre_hkcu.items():
                cur_val = cur_hkcu.get(k, {}).get("value")
                if cur_val == info.get("set"):
                    if info.get("previous_present"):
                        updates[k] = (info["previous"], info.get("previous_type", "REG_SZ"))
                    else:
                        deletes.append(k)
            if updates or deletes:
                _write_hkcu_env(updates, deletes)
        except Exception as exc:
            errors.append("restore hkcu_env: {}".format(exc))
    mp = manifest_path(args)
    try:
        if "manifest_existed" in pre:
            _restore_file_from_backup(pre.get("manifest_backup"), mp, not pre.get("manifest_existed"))
    except Exception as exc:
        errors.append("restore manifest (hkcu): {}".format(exc))
    return errors


def _rollback_journal(args, journal, jpath, err_msg):
    rb_errors = []
    rb_handlers = {
        "hkcu_env": _rollback_hkcu_env,
        "settings_env": _rollback_settings_env,
        "launcher_shortcut": _rollback_launcher_shortcut,
        "guard_build_and_test": _rollback_guard_build_and_test,
        "plugin_install": _rollback_plugin_install,
        "marketplaces_add": _rollback_marketplaces_add,
    }
    for step in reversed(journal.get("steps") or []):
        if step.get("status") not in ("completed", "in_progress", "failed"):
            continue
        fn = rb_handlers.get(step.get("name"))
        if fn:
            errs = fn(args, step)
            rb_errors.extend(errs)
        if step.get("status") != "failed":
            step["status"] = "rolled_back"
    journal["state"] = "rolled_back"
    journal["error"] = err_msg
    journal["rollback_errors"] = rb_errors
    journal["ended_utc"] = iso(now_utc())
    _save_journal(jpath, journal)


def _init_journal(tag, mode="install"):
    return {
        "schema": 1,
        "run_id": _new_install_run_id(),
        "mode": mode,
        "tag": tag,
        "state": "in_progress",
        "started_utc": iso(now_utc()),
        "updated_utc": iso(now_utc()),
        "ended_utc": None,
        "error": None,
        "rollback_errors": [],
        "steps": [
            {"name": sname, "status": "pending", "started_utc": None, "ended_utc": None, "error": None}
            for sname in INSTALL_STEP_ORDER
        ],
    }


def _detect_existing_install(args, tag, existing_journal=None):
    explicit_upgrade = bool(getattr(args, "upgrade", False))
    plugins = _installed_plugins_map(args)
    km = _known_marketplaces_map(args)
    mp = manifest_path(args)
    has_manifest = os.path.isfile(mp)
    ent = plugins.get("antigravity-dev@antigravity-dev")
    first = ent[0] if isinstance(ent, list) and ent and isinstance(ent[0], dict) else {}
    existing_ver = str(first.get("version") or "").strip()
    install_path = str(first.get("installPath") or "").strip() or None
    has_completed_same_tag = (
        isinstance(existing_journal, dict)
        and existing_journal.get("state") == "completed"
        and existing_journal.get("tag") == tag
    )
    if has_completed_same_tag and not explicit_upgrade:
        return None
    pre_journal_install = (existing_journal is None) and (bool(first) or has_manifest)
    diff_tag_upgrade = isinstance(existing_journal, dict) and existing_journal.get("state") == "completed" and existing_journal.get("tag") != tag
    if not (explicit_upgrade or pre_journal_install or diff_tag_upgrade):
        return None
    return {
        "version": existing_ver or "0.9.0",
        "install_path": install_path,
        "plugin_entry": ent,
        "marketplace_entry": km.get("antigravity-dev"),
    }


def _run_install_transaction(args, mode="install", force_guard_rebuild=False, preserve_existing_env=False,
                             skip_missing_claude_in_update=False, hkcu_yes=False, input_fn=None):
    tag = getattr(args, "tag", None) or "v0.10.0"
    jpath = journal_path(args)
    existing_j = read_json(jpath)
    resumed = False
    is_upgrade = False
    upgraded_from = None
    if mode == "install" and isinstance(existing_j, dict) and existing_j.get("state") == "in_progress":
        journal = existing_j
        resumed = True
        is_upgrade = journal.get("mode") == "upgrade" or bool(journal.get("previous_install"))
        if is_upgrade:
            preserve_existing_env = True
            force_guard_rebuild = True
            upgraded_from = (journal.get("previous_install") or {}).get("version")
    else:
        existing_info = _detect_existing_install(args, tag, existing_j) if mode == "install" else None
        if existing_info:
            is_upgrade = True
            preserve_existing_env = True
            force_guard_rebuild = True
            upgraded_from = existing_info["version"]
            journal = _init_journal(tag, mode="upgrade")
            bdir = _install_backup_dir(args)
            cfg_dir = os.path.dirname(settings_path(args))
            km_path = os.path.join(cfg_dir, "plugins", "known_marketplaces.json")
            ip_path = os.path.join(cfg_dir, "plugins", "installed_plugins.json")
            mp = manifest_path(args)
            prev_rec = dict(existing_info)
            prev_rec["km_existed"] = os.path.isfile(km_path)
            if prev_rec["km_existed"]:
                prev_rec["km_backup"] = _backup_file(km_path, bdir, "known_marketplaces")
            prev_rec["ip_existed"] = os.path.isfile(ip_path)
            if prev_rec["ip_existed"]:
                prev_rec["ip_backup"] = _backup_file(ip_path, bdir, "installed_plugins")
            prev_rec["manifest_existed"] = os.path.isfile(mp)
            if prev_rec["manifest_existed"]:
                prev_rec["manifest_backup"] = _backup_file(mp, bdir, "setup-manifest-pre-upgrade")
            journal["previous_install"] = prev_rec
        else:
            journal = _init_journal(tag, mode=mode)
    _save_journal(jpath, journal)

    any_changed = False
    interrupt_after = os.environ.get("AGYCTL_TEST_INTERRUPT_AFTER_STEP", "").strip() if _is_test_mode() else ""

    for step in journal["steps"]:
        sname = step["name"]
        if step.get("status") == "completed":
            continue
        step["status"] = "in_progress"
        step["started_utc"] = step.get("started_utc") or iso(now_utc())
        step["error"] = None
        _save_journal(jpath, journal)

        ok = False
        err = None
        changed = False
        try:
            if sname == "marketplaces_add":
                if skip_missing_claude_in_update and not tool_cmd("AGYCTL_CLAUDE", "claude"):
                    ok, err, changed = True, None, False
                    step["detail"] = {"skipped": "claude CLI not available"}
                else:
                    ok, err, changed = _step_marketplaces_add(args, step, upgrade=is_upgrade)
            elif sname == "plugin_install":
                if skip_missing_claude_in_update and not tool_cmd("AGYCTL_CLAUDE", "claude"):
                    ok, err, changed = True, None, False
                    step["detail"] = {"skipped": "claude CLI not available"}
                else:
                    ok, err, changed = _step_plugin_install(args, step, upgrade=is_upgrade)
            elif sname == "verify_versions":
                if skip_missing_claude_in_update and not tool_cmd("AGYCTL_CLAUDE", "claude") and not _installed_plugins_map(args):
                    ok, err, changed = True, None, False
                    step["detail"] = {"skipped": "offline config migration"}
                else:
                    ok, err, changed = _step_verify_versions(args, step)
            elif sname == "guard_build_and_test":
                ok, err, changed = _step_guard_build_and_test(args, step, force_rebuild=force_guard_rebuild)
            elif sname == "launcher_shortcut":
                ok, err, changed = _step_launcher_shortcut(args, step, input_fn=input_fn)
            elif sname == "settings_env":
                ok, err, changed = _step_settings_env(args, step, preserve_existing=preserve_existing_env)
            elif sname == "hkcu_env":
                ok, err, changed = _step_hkcu_env(
                    args, step, preserve_existing=preserve_existing_env, yes=hkcu_yes, input_fn=input_fn
                )
                if ok and isinstance(step.get("pre_existing"), dict) and step["pre_existing"].get("hkcu"):
                    journal["hkcu_env_backup"] = dict(step["pre_existing"]["hkcu"])
        except Exception as exc:
            ok, err = False, "exception in {}: {}".format(sname, exc)

        if not ok:
            step["status"] = "failed"
            step["ended_utc"] = iso(now_utc())
            step["error"] = err
            _save_journal(jpath, journal)
            _rollback_journal(args, journal, jpath, err)
            return {
                "ok": False,
                "state": journal["state"],
                "failed_step": sname,
                "error": err,
                "rollback_errors": journal.get("rollback_errors") or [],
                "journal": redact_home(jpath),
            }, 1

        step["status"] = "completed"
        step["ended_utc"] = iso(now_utc())
        _save_journal(jpath, journal)
        if changed:
            any_changed = True

        if interrupt_after and sname == interrupt_after:
            sys.exit(99)

    journal["state"] = "completed"
    journal["ended_utc"] = iso(now_utc())
    _save_journal(jpath, journal)

    sp_data, _ex, _serr = load_settings_for_edit(settings_path(args))
    cur_env = (sp_data or {}).get("env") or {}
    desired, _ = _migrate_desired_env(args, cur_env, preserve_existing=preserve_existing_env)
    conflicts = detect_env_conflicts(args, desired)
    desktop = get_desktop_status(args)
    return {
        "ok": True,
        "mode": journal.get("mode", mode),
        "upgraded_from": upgraded_from,
        "state": "completed",
        "changed": any_changed,
        "resumed": resumed,
        "journal": redact_home(jpath),
        "data_dir": redact_home(data_dir(args)),
        "settings": redact_home(settings_path(args)),
        "guard": redact_home(guard_dst(args)),
        "env_conflicts": conflicts,
        "desktop_status": desktop,
    }, 0


def cmd_install(args):
    if getattr(args, "dry_run", False) or not getattr(args, "yes_consented", False):
        plan = {
            "ok": bool(getattr(args, "dry_run", False)),
            "consent_required": not getattr(args, "yes_consented", False),
            "dry_run": bool(getattr(args, "dry_run", False)),
            "steps": list(INSTALL_STEP_ORDER),
            "tag": getattr(args, "tag", None) or "v0.10.0",
            "data_dir": redact_home(data_dir(args)),
            "settings": redact_home(settings_path(args)),
        }
        return out(plan, 0 if getattr(args, "dry_run", False) else 2)
    if getattr(args, "yes_consented", False):
        pass
    res, rc = _run_install_transaction(args, mode="install", hkcu_yes=True)
    return out(res, rc)


def cmd_repair(args):
    if getattr(args, "dry_run", False):
        return out({"ok": True, "dry_run": True, "mode": "repair", "steps": list(INSTALL_STEP_ORDER)})
    yes = bool(getattr(args, "yes", False))
    res, rc = _run_install_transaction(
        args,
        mode="repair",
        force_guard_rebuild=True,
        preserve_existing_env=True,
        skip_missing_claude_in_update=not bool(tool_cmd("AGYCTL_CLAUDE", "claude")),
        hkcu_yes=yes,
    )
    if rc == 0:
        _update_session_timing(args, setup_utc=iso_us(now_utc()))
        jdata = read_json(journal_path(args), {}) or {}
        hkcu_step = next((s for s in (jdata.get("steps") or []) if s.get("name") == "hkcu_env"), {})
        hkcu_detail = hkcu_step.get("detail") or {}
        res["hkcu_env"] = hkcu_detail
        hkcu_conflicts = [c for c in (res.get("env_conflicts") or []) if c.get("scope") == "hkcu"]
        if not hkcu_conflicts:
            res["resolved_incidents"] = resolve_incidents(args)
        else:
            res["resolved_incidents"] = []
        res["restart_instructions"] = (
            "Fully quit and reopen Claude Desktop (and Claude Code) so the updated guard/environment takes effect."
        )
        if not yes and not getattr(args, "json", False) and sys.stdin.isatty():
            ds = res.get("desktop_status") or get_desktop_status(args)
            if ds.get("desktop_running") and ds.get("restart_required"):
                dr_res, _dr_rc = desktop_restart_flow(
                    args,
                    output_fn=lambda msg: print(msg, file=sys.stderr),
                )
                res["desktop_restart"] = dr_res
    return out(res, rc)


def cmd_update(args):
    if getattr(args, "dry_run", False):
        return out({"ok": True, "dry_run": True, "mode": "update", "steps": list(INSTALL_STEP_ORDER)})
    res, rc = _run_install_transaction(
        args,
        mode="update",
        force_guard_rebuild=True,
        preserve_existing_env=True,
        skip_missing_claude_in_update=True,
        hkcu_yes=bool(getattr(args, "yes", False)),
    )
    return out(res, rc)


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
    eff_env = compute_effective_env(settings_env)
    details["effective_env"] = {
        k: {"value": redact_home(v["value"]), "source": v["source"]}
        for k, v in eff_env.items()
    }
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
                json.dumps({"reason": reason, "env_snapshot_hash": snap_hash, "recorded_at": iso_us(now_utc())}, indent=2),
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
    dispatches = st.get("dispatches") or []
    lines += ["", "## Dispatches", "", "| Iteration | Run ID | Model | Selection Reason | Risk Class | Head |",
              "| --- | --- | --- | --- | --- | --- |"]
    for d in dispatches:
        lines.append("| {} | {} | {} | {} | {} | {} |".format(
            d.get("iteration", ""),
            (d.get("run_id") or "-").replace("|", "/"),
            (d.get("model") or "").replace("|", "/"),
            (d.get("selection_reason") or "").replace("|", "/")[:160],
            d.get("risk_class") or "",
            (d.get("head") or "-")[:12],
        ))
    return "\n".join(lines) + "\n"


def save_state(args, proj, st):
    st["updated_utc"] = iso(now_utc())
    text = json.dumps(st, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(state_file(proj), text)
    atomic_write_text(mirror_file(args, proj), text)
    atomic_write_text(os.path.join(wf_dir(proj), "TRACKER.md"), render_tracker(st))
    register_project(args, proj)


def append_md(proj, name, entry):
    p = os.path.join(wf_dir(proj), name)
    with open(p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(entry.rstrip() + "\n\n")


def cmd_init_project(args):
    proj = norm_project(args.project_dir)
    if not os.path.isdir(proj):
        return out({"ok": False, "error": "not a directory", "path": proj}, 2)
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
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
    register_project(args, proj)
    return out({"ok": True, "workflow_dir": d, "created": created, "existing": existing,
                "note": "CLAUDE.md and .claude/ are never touched"})


def cmd_state(args):
    proj = norm_project(args.project_dir)
    is_write = any(x is not None for x in (args.budget, args.iteration, args.status, args.req, args.last_run))
    if is_write:
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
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
    lock_released = False
    if changed:
        save_state(args, proj, st)
        if args.status == "done" and os.path.isfile(supervisor_lock_path(proj)):
            rel_res, _rel_rc = release_supervisor_lock(args, proj)
            lock_released = bool(rel_res.get("released"))
    res_obj = st if args.full else {"ok": True, "iteration": st["iteration"], "budget": st["budget"],
                                    "status": st["status"], "stop_reason": st["stop_reason"],
                                    "requirements": {k: v["status"] for k, v in st["requirements"].items()},
                                    "open_findings": [k for k, f in st["findings"].items() if f["status"] == "open"]}
    if lock_released:
        res_obj["lock_released"] = True
    return out(res_obj)


def stop(args, proj, st, reason):
    st["status"] = "stopped"
    st["stop_reason"] = reason
    save_state(args, proj, st)
    append_md(proj, "HISTORY.md", "- {} iteration {}: STOPPED ({})".format(iso(now_utc()), st["iteration"], reason))


def cmd_finding(args):
    proj = norm_project(args.project_dir)
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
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
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = load_state(proj)
    name = {"history": "HISTORY.md", "audit": "AUDIT-LOG.md", "decision": "DECISIONS.md"}[args.kind]
    append_md(proj, name, "## {} - iteration {}\n\n{}".format(iso(now_utc()), st["iteration"], args.text))
    if args.kind == "audit":
        st["last_audit"] = {"utc": iso(now_utc()), "iteration": st["iteration"], "summary": args.text[:600]}
        save_state(args, proj, st)
    return out({"ok": True, "file": os.path.join(wf_dir(proj), name)})


def cmd_verify(args):
    proj = norm_project(args.project_dir)
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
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
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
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

_HIGH_RISK_PATH_HINTS = (
    "install",
    "guard",
    "hook",
    "security",
    "concurren",
    "mutex",
    "semaphore",
    "lock",
    "auth",
    "secret",
    "credential",
    "acl",
    "permission",
)
_CODE_EXTS = (".py", ".ps1", ".cs", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".kt", ".kts", ".cmd", ".sh", ".json")
_RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


def compute_risk_class(paths=None, declared_risk=None):
    """Deterministically compute risk class (low/medium/high) from paths and optional declared risk."""
    norm_paths = [str(p).strip().replace("\\", "/") for p in (paths or []) if str(p).strip()]
    path_risk = None
    matched_high = []
    for p in norm_paths:
        low_p = p.lower()
        for hint in _HIGH_RISK_PATH_HINTS:
            if hint in low_p:
                matched_high.append(f"{p} ({hint})")
                break
    if matched_high:
        path_risk = "high"
    elif norm_paths:
        if any(p.lower().endswith(_CODE_EXTS) for p in norm_paths) or len(norm_paths) > 3:
            path_risk = "medium"
        else:
            path_risk = "low"

    if declared_risk in _RISK_ORDER:
        if path_risk == "high" and _RISK_ORDER[declared_risk] < _RISK_ORDER["high"]:
            final = "high"
        else:
            final = declared_risk
    else:
        final = path_risk or "medium"
    return final, matched_high


def _resolve_optional_project(args):
    cand = getattr(args, "project_opt", None) or getattr(args, "project_dir", None) or os.getcwd()
    return norm_project(cand)


def cmd_brief(args):
    proj = _resolve_optional_project(args)
    has_wf = os.path.isfile(state_file(proj))
    if has_wf or os.path.isfile(supervisor_lock_path(proj)):
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = load_state(proj) if has_wf else None
    task_text = None
    task_file = getattr(args, "task_file", None)
    if task_file:
        if not os.path.isfile(task_file):
            return out({"ok": False, "error": f"task file not found: {task_file}"}, 2)
        with open(task_file, "r", encoding="utf-8", errors="replace") as fh:
            task_text = fh.read().strip()

    wf_rel = WORKFLOW_SUBDIR.replace("\\", "/")
    rel_report = "{}/iteration{}-report.md".format(wf_rel, args.iteration)
    time_budget = getattr(args, "time_budget", None) or "45 minutes"
    L = [
        "# Iteration {} brief (antigravity-dev)".format(args.iteration),
        "",
        "Working directory: {}. Do not read, write, or touch anything outside it.".format(proj),
        "Never modify CLAUDE.md, .claude/, .git/config, git hooks or anything under {}/ except your report.".format(wf_rel),
        "Never mark requirements verified; never push, force-push, tag, merge, rewrite history, delete branches or deploy.",
        "Commit early after each step passing targeted tests (message starting 'Iteration {}:').".format(args.iteration),
        "Time budget: {} (commit before timeout).".format(time_budget),
        "Write DEV-REPORT to {} (Summary, Changes, Verification commands/results, Open issues).".format(rel_report),
    ]
    if task_text:
        L += ["", "## Task", "", task_text]
    if isinstance(st, dict):
        ids = [x.strip() for x in (args.req or "").split(",") if x.strip()] or \
              [k for k, r in st["requirements"].items() if r["status"] != "VERIFIED"]
        if ids:
            L += ["", "## Requirements for this iteration", ""]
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
    if isinstance(st, dict) and args.set_iteration:
        st["iteration"] = args.iteration
        save_state(args, proj, st)
    return out({"ok": True, "brief_path": path, "report_path": os.path.join(proj, rel_report),
                "chars": len(text), "brief": text})


def cmd_record_dispatch(args):
    proj = _resolve_optional_project(args)
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = load_state(proj)
    raw_paths = []
    for item in (args.paths or []):
        for part in str(item).split(","):
            p = part.strip()
            if p:
                raw_paths.append(p)
    risk_class, high_hints = compute_risk_class(paths=raw_paths, declared_risk=args.risk_class)
    head = args.head
    if not head and os.path.exists(os.path.join(proj, ".git")) and not git_config_problems(proj):
        rc_h, so_h, _ = git(proj, "rev-parse", "HEAD")
        if rc_h == 0:
            head = so_h.strip()
    it_num = args.iteration if args.iteration is not None else st.get("iteration", 0)
    decision_id = (getattr(args, "decision_id", None) or "").strip() or None
    entry = {
        "utc": iso(now_utc()),
        "iteration": it_num,
        "run_id": args.run_id,
        "model": args.model,
        "selection_reason": args.selection_reason.strip(),
        "decision_id": decision_id,
        "selection_mode": "select" if decision_id else "manual",
        "risk_class": risk_class,
        "risk_hints": high_hints,
        "paths": raw_paths,
        "head": head,
    }
    st.setdefault("dispatches", []).append(entry)
    st["dispatches"] = st["dispatches"][-100:]
    st["last_dispatch"] = entry
    if args.run_id:
        st["last_run"] = {"run_id": args.run_id, "utc": entry["utc"], "iteration": it_num, "head": head}
    save_state(args, proj, st)
    return out({"ok": True, "dispatch": entry, "tracker_path": os.path.join(wf_dir(proj), "TRACKER.md")})


_ALLOWED_WIN_USERS = {"<user>", "<name>", "First Last", "WDAGUtilityAccount", "Test"}
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_USERS_PATH_RE = re.compile(r"[Cc]:[/\\]{1,2}" + r"Users[/\\]{1,2}([^/\\\r\n\"'`]+)")
_SECRET_RES = [
    ("anthropic_key", re.compile("sk-" + r"ant-[A-Za-z0-9_-]{8,}")),
    ("google_key", re.compile("AI" + r"za[0-9A-Za-z_-]{16,}")),
    ("github_pat", re.compile("gh" + r"p_[0-9A-Za-z]{16,}")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
]


def _redact_diff_secrets(diff_text):
    out_txt = diff_text or ""
    for _name, rx in _SECRET_RES:
        out_txt = rx.sub(lambda m: m.group(0)[:6] + "...[REDACTED]", out_txt)
    return out_txt


def _scan_diff_for_secrets_and_pii(diff_text):
    user = getpass.getuser()
    findings = []
    cur_rel = ""
    for line in (diff_text or "").splitlines():
        if line.startswith("+++ "):
            rel = line[4:].strip()
            if rel.startswith("b/"):
                rel = rel[2:]
            cur_rel = "" if rel == "/dev/null" else rel.replace("\\", "/")
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        added = line[1:]
        is_test_path = cur_rel.startswith("tests/")
        is_research_test = cur_rel.startswith("tests/research/")
        for kind, rx in _SECRET_RES:
            for m in rx.finditer(added):
                tok = m.group(0)
                findings.append({
                    "file": cur_rel or "<unknown>",
                    "kind": f"secret:{kind}",
                    "redacted": tok[:6] + "...[REDACTED]",
                })
        for m in _EMAIL_RE.finditer(added):
            em = m.group(0)
            if em.endswith((".invalid", "@example.com", "@example.org")):
                continue
            if is_test_path and (
                em.endswith(("@example.net", "@localhost", ".localhost"))
                or em == ("a" + "@b.com")
                or (is_research_test and em.endswith("@x.com"))
            ):
                continue
            dom = em.split("@", 1)[1] if "@" in em else ""
            findings.append({
                "file": cur_rel or "<unknown>",
                "kind": "email",
                "redacted": f"***@{dom}",
            })
        for m in _USERS_PATH_RE.finditer(added):
            name = m.group(1)
            if name not in _ALLOWED_WIN_USERS:
                findings.append({
                    "file": cur_rel or "<unknown>",
                    "kind": "users_path",
                    "redacted": m.group(0).replace(name, "<user>"),
                })
        if user and len(user) > 2 and user.lower() in added.lower():
            findings.append({
                "file": cur_rel or "<unknown>",
                "kind": "current_user",
                "redacted": "<current_user>",
            })
    return findings[:100]


def _extract_test_summary_and_failures(output, exit_code):
    lines = (output or "").splitlines()
    failing_tests = []
    summary_lines = []
    seen_fail = set()
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s.startswith(("FAIL: ", "ERROR: ", "FAILED ", "--- FAIL: ", "[FAIL] ", "Failed ")):
            if s not in seen_fail and len(failing_tests) < 50:
                seen_fail.add(s)
                failing_tests.append(s[:200])
        elif re.match(r"^test\s+.+\.\.\.\s+FAILED$", s):
            if s not in seen_fail and len(failing_tests) < 50:
                seen_fail.add(s)
                failing_tests.append(s[:200])
        if (
            re.search(r"\b(FAST|FULL)\s+SUMMARY:", s)
            or re.match(r"^Ran\s+\d+\s+tests?\s+in\b", s)
            or re.match(r"^(OK|FAILED\s*\(.*)$", s)
            or re.search(r"\b\d+\s+(passed|failed|errors?|skipped)\b", s, re.I)
            or re.match(r"^(Test Run (Successful|Failed)|test result:|Tests:\s+)", s)
        ):
            summary_lines.append(s[:200])
    if not summary_lines:
        summary_lines = [l.strip()[:200] for l in lines if l.strip()][-5:]
    return {
        "summary_lines": summary_lines[-10:],
        "failing_tests": failing_tests,
    }


def _last_run_guard_result(args, st):
    last_run = st.get("last_run") if isinstance(st, dict) else None
    run_id = last_run.get("run_id") if isinstance(last_run, dict) else None
    if not run_id:
        return None
    rpath = resolve_record_path(run_id)
    rec = read_json(rpath) if os.path.isfile(rpath) else None
    if not isinstance(rec, dict):
        return {"run_id": run_id, "found": False}
    guard_pid = rec.get("pid")
    g_state = None
    if isinstance(guard_pid, int):
        gpath = os.path.join(guard_runs_dir(), f"{guard_pid}.json")
        if os.path.isfile(gpath):
            g_state = read_json(gpath)
    advisory_wrapper = {
        "state": rec.get("state"),
        "exit_code": rec.get("exit_code"),
        "ended_at": rec.get("ended_at"),
    }
    pseudo_await = {
        "status": (
            "cancelled" if isinstance(g_state, dict) and g_state.get("state") in ("cancelled", "killed")
            else ("timed_out" if isinstance(g_state, dict) and g_state.get("state") == "exited" and g_state.get("exit_code") == 124
                  else ("complete" if isinstance(g_state, dict) and g_state.get("state") == "exited"
                        else (g_state.get("state") if isinstance(g_state, dict) else "unknown")))
        ),
        "exit_code": g_state.get("exit_code") if isinstance(g_state, dict) else None,
        "ended_utc": g_state.get("ended_utc") if isinstance(g_state, dict) else None,
    }
    disagreement, reasons = _check_wrapper_guard_disagreement(pseudo_await, rec)
    return {
        "run_id": run_id,
        "found": True,
        "guard_pid": guard_pid,
        "guard_state": g_state.get("state") if isinstance(g_state, dict) else None,
        "guard_exit_code": g_state.get("exit_code") if isinstance(g_state, dict) else None,
        "guard_ended_utc": g_state.get("ended_utc") if isinstance(g_state, dict) else None,
        "wrapper": advisory_wrapper,
        "disagreement": disagreement,
        "disagreement_reasons": reasons,
    }


def _write_evidence_bundle(ev_dir, files_map):
    os.makedirs(ev_dir, exist_ok=True)
    written = []
    for name, content in sorted(files_map.items()):
        p = os.path.join(ev_dir, name)
        atomic_write_text(p, content)
        written.append(name)
    sha_lines = []
    for name in sorted(os.listdir(ev_dir)):
        if name == "SHA256SUMS":
            continue
        p = os.path.join(ev_dir, name)
        if os.path.isfile(p):
            sha_lines.append(f"{file_sha256(p)}  {name}")
    sha_path = os.path.join(ev_dir, "SHA256SUMS")
    atomic_write_text(sha_path, "\n".join(sha_lines) + ("\n" if sha_lines else ""))
    return written, sha_path


def _format_audit_pack_summary(res):
    commits = res.get("commits") or []
    changed = res.get("changed_files") or []
    uncomm = res.get("uncommitted") or []
    alerts = res.get("alerts") or []
    rep = res.get("report") or {}
    guard = res.get("last_guard_result")
    tests = res.get("tests")
    pii = res.get("secret_scan") or []
    lines = [
        f"audit-pack: since={res.get('since')} alerts={','.join(alerts) if alerts else 'NONE'}",
        f"commits={len(commits)} changed_files={len(changed)} uncommitted={len(uncomm)}",
        f"protected_changed={res.get('protected_changed')} state_integrity={res.get('state_integrity')} config_lock={res.get('config_lock')}",
        f"secret_pii_findings={len(pii)}",
        f"report: exists={rep.get('exists')} well_formed={rep.get('well_formed')} bytes={rep.get('bytes', 0)}",
    ]
    if guard:
        lines.append(
            f"last_guard: run={guard.get('run_id')} state={guard.get('guard_state')} "
            f"exit={guard.get('guard_exit_code')} disagreement={guard.get('disagreement')}"
        )
    if tests:
        lines.append(
            f"tests: ok={tests.get('ok')} exit={tests.get('exit_code')} seconds={tests.get('seconds')} cmd={tests.get('command')}"
        )
        for sl in (tests.get("summary_lines") or [])[:4]:
            lines.append("  " + sl)
        for ft in (tests.get("failing_tests") or [])[:5]:
            lines.append("  FAIL: " + ft)
    for pf in pii[:3]:
        lines.append(f"  PII/SECRET [{pf['kind']}] {pf['file']}: {pf['redacted']}")
    for c in commits[:4]:
        lines.append("  commit: " + c[:120])
    ev = res.get("evidence") or {}
    if ev.get("dir"):
        lines.append(f"evidence: {redact_home(ev['dir'])} ({len(ev.get('files') or [])} files + SHA256SUMS)")
    return lines[:30]


def _execute_project_tests(args, proj, st, cmdline, timeout=600, allow_pipe=False, log_path=None):
    if not cmdline:
        stacks = detect_stack(proj)
        cmdline = stacks[0]["test"] if stacks and stacks[0]["test"] else None
    if not cmdline:
        return None, ({"ok": False, "error": "no test command detected; pass --cmd"}, 2, None)
    if not allow_pipe:
        reason = lint_test_command(cmdline)
        if reason:
            return None, (
                {
                    "ok": False,
                    "error": "masked-failure lint: " + reason,
                    "command": cmdline,
                    "fix": "Remove the pipe/exit-masking or pass --allow-pipe if intentional (agyctl test already saves the full log and returns the last 30 lines).",
                },
                9,
                "remove shell pipes or redirection from the test command (or pass --allow-pipe if intentional).",
            )
    t0 = time.monotonic()
    test_env = os.environ.copy()
    test_env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryFile() as tf:
        p = subprocess.Popen(
            cmdline, cwd=proj, shell=True, stdout=tf, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, env=test_env, creationflags=0x00000200,
        )
        timed_out = False
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p.pid)
            p.wait(timeout=30)
            rc, timed_out = 124, True
        tf.seek(0)
        output = tf.read().decode("utf-8", "replace")
    tail = output.splitlines()[-30:]
    res = {
        "ok": rc == 0,
        "command": cmdline,
        "exit_code": rc,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - t0, 1),
        "tail": tail,
    }
    if log_path:
        atomic_write_text(log_path, output)
    if isinstance(st, dict):
        st["last_test"] = {k: res[k] for k in ("command", "exit_code", "timed_out", "seconds")}
        st["last_test"]["utc"] = iso(now_utc())
        st["last_test"]["tail"] = tail[-5:]
        save_state(args, proj, st)
    return (res, output), None


def cmd_audit_pack(args):
    proj = norm_project(args.project_dir)
    ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
    if not ok_lock:
        return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = load_state(proj)
    iter_num = args.iteration if getattr(args, "iteration", None) is not None else st.get("iteration", 0)
    res = {"project": proj, "since": args.since, "iteration": iter_num}
    bad = git_config_problems(proj) if os.path.isdir(os.path.join(proj, ".git")) else []
    res["git_config_problems"] = bad
    log_raw = ""
    stat_raw = ""
    diff_raw = ""
    status_raw = ""
    if os.path.isdir(os.path.join(proj, ".git")) and not bad:
        rc, so, _ = git(proj, "log", "--oneline", "{}..HEAD".format(args.since))
        log_raw = so
        res["commits"] = so.splitlines()[:30]
        rc, so, _ = git(proj, "diff", "--stat", args.since, "--")
        stat_raw = so
        res["diff_stat"] = so.splitlines()[-40:]
        rc, so, _ = git(proj, "diff", "--name-status", args.since, "--")
        res["changed_files"] = so.splitlines()[:200]
        rc, so, _ = git(proj, "diff", "--no-color", "--no-ext-diff", args.since, "--")
        diff_raw = so
        rc, so, _ = git(proj, "status", "--porcelain")
        status_raw = so
        res["uncommitted"] = so.splitlines()[:50]

    secret_findings = _scan_diff_for_secrets_and_pii(diff_raw)
    res["secret_scan"] = secret_findings
    res["secret_scan_count"] = len(secret_findings)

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

    res["last_guard_result"] = _last_run_guard_result(args, st)

    ev_dir = os.path.join(wf_dir(proj), "evidence", str(iter_num))
    tests_cmd = getattr(args, "tests", None)
    test_log_text = None
    if tests_cmd:
        test_log_path = os.path.join(ev_dir, "test.log")
        tr_pair, err_pair = _execute_project_tests(
            args, proj, st, tests_cmd,
            timeout=getattr(args, "test_timeout", 600),
            allow_pipe=bool(getattr(args, "allow_pipe", False)),
            log_path=test_log_path,
        )
        if err_pair is not None:
            err_obj, err_rc, err_next = err_pair
            return stop_out(err_obj, err_rc, err_next) if err_next else out(err_obj, err_rc)
        tres, test_log_text = tr_pair
        parsed_t = _extract_test_summary_and_failures(test_log_text, tres["exit_code"])
        res["tests"] = {
            "ok": tres["ok"],
            "command": tres["command"],
            "exit_code": tres["exit_code"],
            "timed_out": tres["timed_out"],
            "seconds": tres["seconds"],
            "summary_lines": parsed_t["summary_lines"],
            "failing_tests": parsed_t["failing_tests"],
            "log_path": test_log_path,
        }

    res["last_test"] = st.get("last_test")
    res["state_integrity"] = integrity(args, proj)
    res["config_lock"] = None
    if st.get("config_locked_utc"):
        _n, sid = current_user_sid()
        d, f = lock_targets(proj)
        items = [acl_state(x, sid) for x in d + f]
        res["config_lock"] = bool(items) and all(i["locked"] for i in items) and \
            os.path.isfile(os.path.join(proj, "CLAUDE.md")) == (res["protected_files"]["CLAUDE.md"]["baseline"] is not None)
    res["alerts"] = [a for a in (
        "PROTECTED_FILE_CHANGED" if res["protected_changed"] else None,
        "GIT_CONFIG_DANGEROUS" if bad else None,
        "STATE_TAMPERED" if res["state_integrity"] != "OK" else None,
        "CONFIG_LOCK_BROKEN" if res["config_lock"] is False else None,
        "REPORT_MISSING" if not res["report"]["exists"] else None,
        "REPORT_MALFORMED" if res["report"]["exists"] and not res["report"]["well_formed"] else None,
        "SECRET_OR_PII_FOUND" if secret_findings else None,
        "TESTS_FAILED" if (tests_cmd and not res["tests"]["ok"]) else None,
    ) if a]

    ev_files = {
        "git-log.txt": log_raw,
        "diff-stat.txt": stat_raw,
        "diff.patch": _redact_diff_secrets(diff_raw),
        "git-status.txt": status_raw,
        "protected-files.json": json.dumps(res["protected_files"], indent=2) + "\n",
        "secret-scan.json": json.dumps(secret_findings, indent=2) + "\n",
        "guard-result.json": json.dumps(res["last_guard_result"], indent=2) + "\n",
    }
    if test_log_text is not None:
        ev_files["test.log"] = test_log_text
    written_files, sha_path = _write_evidence_bundle(ev_dir, ev_files)
    res["evidence"] = {
        "dir": ev_dir,
        "files": written_files,
        "sha256sums": sha_path,
    }
    summary_lines = _format_audit_pack_summary(res)
    res["summary"] = "\n".join(summary_lines)
    print(res["summary"], file=sys.stderr)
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
    if os.path.isfile(state_file(proj)) or os.path.isfile(supervisor_lock_path(proj)):
        ok_lock, err_lock, rc_lock = _require_or_refresh_supervisor_lock(args, proj)
        if not ok_lock:
            return stop_out({"ok": False, "error": err_lock, "project": proj}, rc_lock, err_lock)
    st = read_json(state_file(proj))
    logp = os.path.join(wf_dir(proj), "last-test.log") if os.path.isdir(wf_dir(proj)) else None
    tr_pair, err_pair = _execute_project_tests(
        args, proj, st, args.cmd,
        timeout=args.timeout,
        allow_pipe=bool(getattr(args, "allow_pipe", False)),
        log_path=logp,
    )
    if err_pair is not None:
        err_obj, err_rc, err_next = err_pair
        return stop_out(err_obj, err_rc, err_next) if err_next else out(err_obj, err_rc)
    res, _output = tr_pair
    return out(res, 0 if res["exit_code"] == 0 else 1)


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


# ------------------------------------------------------ incidents & hooks ---

PROTECTED_PROCESS_IMAGES = frozenset({
    "claude.exe", "explorer.exe", "svchost.exe", "csrss.exe", "wininit.exe",
    "services.exe", "lsass.exe", "conhost.exe", "dwm.exe", "smss.exe",
    "winlogon.exe", "system", "registry",
})


def incidents_dir(args):
    return os.path.join(data_dir(args), "incidents")


def list_unresolved_incidents(args):
    idir = incidents_dir(args)
    if not os.path.isdir(idir):
        return []
    out_list = []
    for path in sorted(glob.glob(os.path.join(idir, "*.json"))):
        rec = read_json(path)
        if isinstance(rec, dict) and not rec.get("resolved"):
            out_list.append((path, rec))
    return out_list


def write_incident(args, run_id, reason, argv0=None, pid=None, termination=None, extra=None):
    idir = incidents_dir(args)
    os.makedirs(idir, exist_ok=True)
    rand = hashlib.sha256(os.urandom(8)).hexdigest()[:6]
    inc_id = "inc-{}-{}".format(now_utc().strftime("%Y%m%dT%H%M%SZ"), rand)
    rec = {
        "schema": 1,
        "incident_id": inc_id,
        "created_utc": iso_us(now_utc()),
        "run_id": run_id,
        "reason": reason,
        "argv0": redact_home(str(argv0 or "")),
        "pid": pid,
        "termination": termination,
        "resolved": False,
    }
    if isinstance(extra, dict):
        rec.update(extra)
    ipath = os.path.join(idir, inc_id + ".json")
    atomic_write_text(ipath, json.dumps(rec, indent=2) + "\n")
    return ipath, rec


def resolve_incidents(args, note="resolved by agyctl repair"):
    resolved_ids = []
    for path, rec in list_unresolved_incidents(args):
        rec["resolved"] = True
        rec["resolved_utc"] = iso_us(now_utc())
        rec["resolution_note"] = note
        atomic_write_text(path, json.dumps(rec, indent=2) + "\n")
        if rec.get("incident_id"):
            resolved_ids.append(rec["incident_id"])
    return resolved_ids


def _verify_guard_binary_and_manifest(args, agy_bin_env):
    if os.environ.get("AGY_GUARD_ENV_MODE", "").strip().lower() == "inherit":
        return False, "AGY_GUARD_ENV_MODE=inherit disables environment scrubbing."
    raw = (agy_bin_env or "").strip()
    if not raw:
        return False, "AGY_BIN is not set in the hook environment; guard is inactive."
    expanded = os.path.abspath(os.path.expandvars(raw))
    gdst = os.path.abspath(guard_dst(args))
    if os.path.basename(expanded).lower() != "agy-guard.exe":
        return False, "AGY_BIN ({}) does not resolve to agy-guard.exe.".format(redact_home(raw))
    if not os.path.isfile(gdst):
        return False, "Plugin guard binary is missing at {}; run agyctl repair.".format(redact_home(gdst))
    if os.path.normcase(expanded) != os.path.normcase(gdst):
        return False, "AGY_BIN ({}) does not match the plugin's installed guard ({}).".format(
            redact_home(expanded), redact_home(gdst)
        )
    dst_sha = file_sha256(gdst)
    if not dst_sha:
        return False, "Could not compute SHA-256 of installed agy-guard.exe."
    man = read_json(manifest_path(args), {}) or {}
    guard_rec = man.get("guard") if isinstance(man.get("guard"), dict) else None
    if not guard_rec or not guard_rec.get("installed_sha256"):
        return False, "Setup manifest has no guard hash record; run agyctl repair."
    if str(guard_rec.get("installed_sha256")).lower() != dst_sha.lower():
        return False, "Installed agy-guard.exe hash mismatch against setup manifest; run agyctl repair."
    if os.path.isfile(GUARD_CS) and guard_rec.get("source_sha256"):
        if str(guard_rec.get("source_sha256")).lower() != (file_sha256(GUARD_CS) or "").lower():
            return False, "Installed agy-guard.exe source hash does not match AgyGuard.cs; run agyctl repair."
    return True, "ok"


def _parent_chain_reaches_guard(pid, by_pid):
    cur = pid
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        proc = by_pid.get(cur)
        if not proc:
            return False
        ppid = proc.get("ppid")
        if not ppid or ppid == cur:
            return False
        parent = by_pid.get(ppid)
        if not parent:
            return False
        if proc.get("creation_ts") is not None and parent.get("creation_ts") is not None:
            if proc["creation_ts"] + 5.0 < parent["creation_ts"]:
                return False
        if is_agy_guard(parent):
            return True
        cur = ppid
    return False


def _is_agy_in_guard_job_or_child(proc, by_pid, guard_states):
    if _parent_chain_reaches_guard(proc["pid"], by_pid):
        return True
    p_ts = proc.get("creation_ts")
    for _gpath, gst in guard_states:
        if gst.get("state") != "running":
            continue
        gpid = gst.get("guard_pid")
        gstart = parse_iso_utc(gst.get("started_utc"))
        if not isinstance(gpid, int) or not _is_guard_proc_alive(gpid, gstart, by_pid):
            continue
        if gst.get("child_pid") == proc["pid"]:
            if gstart is None or p_ts is None or abs(p_ts - gstart) <= 120.0:
                return True
    return False


def find_foreign_unguarded_agy(procs, by_pid):
    guard_states = load_guard_state_files()
    foreign = []
    for p in procs:
        if (p.get("name") or "").lower() == "agy.exe":
            if not _is_agy_in_guard_job_or_child(p, by_pid, guard_states):
                foreign.append(p)
    return foreign


def _self_and_ancestor_pids(by_pid):
    protected = set()
    for start in (os.getpid(), _self_pid()):
        cur = start
        seen = set()
        while cur and cur not in seen:
            seen.add(cur)
            protected.add(cur)
            proc = by_pid.get(cur)
            if not proc:
                break
            cur = proc.get("ppid")
    return protected


def _terminate_single_verified_pid(pid, expected_name, expected_creation_ts):
    if expected_creation_ts is None or not expected_name:
        return {"pid": pid, "status": "refused_unverifiable_identity", "terminated": False}
    if expected_name.lower() in PROTECTED_PROCESS_IMAGES:
        return {"pid": pid, "name": expected_name, "status": "refused_protected_image", "terminated": False}
    if sys.platform != "win32":
        return {"pid": pid, "name": expected_name, "status": "unsupported_platform", "terminated": False}

    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    PROCESS_TERMINATE = 0x0001
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000
    STILL_ACTIVE = 259

    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.GetProcessTimes.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME),
    ]
    k32.GetProcessTimes.restype = wintypes.BOOL
    k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.TerminateProcess.restype = wintypes.BOOL
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    h_proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, False, int(pid))
    if not h_proc:
        err = ctypes.get_last_error()
        return {"pid": pid, "name": expected_name, "status": "already_gone" if err == 87 else "open_failed", "win32_error": err, "terminated": False}
    try:
        ec = wintypes.DWORD(0)
        if k32.GetExitCodeProcess(h_proc, ctypes.byref(ec)) and ec.value != STILL_ACTIVE:
            return {"pid": pid, "name": expected_name, "status": "already_gone", "terminated": False}
        ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if not k32.GetProcessTimes(h_proc, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            return {"pid": pid, "name": expected_name, "status": "get_times_failed", "terminated": False}
        ticks = (ct.dwHighDateTime << 32) | ct.dwLowDateTime
        actual_ct = (ticks - 116444736000000000) / 10000000.0
        if abs(actual_ct - float(expected_creation_ts)) > 2.0:
            return {
                "pid": pid,
                "name": expected_name,
                "status": "skipped_creation_time_mismatch",
                "expected_ts": expected_creation_ts,
                "actual_ts": actual_ct,
                "terminated": False,
            }
        buf = ctypes.create_unicode_buffer(1024)
        sz = wintypes.DWORD(1024)
        if not k32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(sz)):
            return {"pid": pid, "name": expected_name, "status": "query_image_failed", "terminated": False}
        actual_name = os.path.basename(buf.value)
        if actual_name.lower() != expected_name.lower():
            return {
                "pid": pid,
                "name": expected_name,
                "actual_name": actual_name,
                "status": "skipped_image_mismatch",
                "terminated": False,
            }
        if not k32.TerminateProcess(h_proc, 1):
            return {"pid": pid, "name": expected_name, "status": "terminate_failed", "win32_error": ctypes.get_last_error(), "terminated": False}
        k32.WaitForSingleObject(h_proc, 5000)
        return {"pid": pid, "name": actual_name, "status": "terminated", "terminated": True}
    finally:
        k32.CloseHandle(h_proc)


def _postorder_tree_nodes(pid, by_pid, children_by_ppid, min_creation_ts=None, visited=None):
    if visited is None:
        visited = set()
    if pid in visited:
        return []
    proc = by_pid.get(pid)
    if not proc:
        return []
    visited.add(pid)
    p_ts = proc.get("creation_ts") or min_creation_ts
    nodes = []
    for child in children_by_ppid.get(pid, []):
        c_ts = child.get("creation_ts")
        if p_ts is not None and c_ts is not None and c_ts + 1.0 < p_ts:
            continue
        nodes.extend(_postorder_tree_nodes(child["pid"], by_pid, children_by_ppid, min_creation_ts=p_ts, visited=visited))
    nodes.append(proc)
    return nodes


def _terminate_verified_process_tree(target_pid, expected_name, expected_creation_ts, procs=None, by_pid=None, children_by_ppid=None):
    if expected_creation_ts is None:
        return {"ok": False, "killed": [], "skipped": [{"pid": target_pid, "reason": "missing_creation_time"}]}
    if procs is None or by_pid is None or children_by_ppid is None:
        procs = list_processes()
        by_pid, children_by_ppid = build_process_index(procs)
    target = by_pid.get(target_pid)
    if not target:
        return {"ok": True, "killed": [], "skipped": [{"pid": target_pid, "reason": "already_gone"}]}
    t_ct = target.get("creation_ts")
    if t_ct is None or abs(t_ct - float(expected_creation_ts)) > 15.0:
        return {"ok": False, "killed": [], "skipped": [{"pid": target_pid, "reason": "creation_time_mismatch"}]}
    if expected_name and (target.get("name") or "").lower() != expected_name.lower():
        return {"ok": False, "killed": [], "skipped": [{"pid": target_pid, "reason": "image_name_mismatch"}]}

    protected_pids = _self_and_ancestor_pids(by_pid)
    ordered_nodes = _postorder_tree_nodes(target_pid, by_pid, children_by_ppid, min_creation_ts=t_ct)

    if _is_test_mode() and os.environ.get("AGYCTL_PROCS_JSON", "").strip():
        would_kill = []
        skipped = []
        for node in ordered_nodes:
            npid = node["pid"]
            nname = node.get("name") or ""
            if npid in protected_pids or nname.lower() in PROTECTED_PROCESS_IMAGES or node.get("creation_ts") is None:
                skipped.append({"pid": npid, "name": nname, "reason": "protected_or_unverifiable"})
            else:
                would_kill.append({"pid": npid, "name": nname, "status": "simulated_terminated", "terminated": True})
        return {"ok": True, "simulated": True, "killed": would_kill, "skipped": skipped}

    killed = []
    skipped = []
    for node in ordered_nodes:
        npid = node["pid"]
        nname = node.get("name") or ""
        nct = node.get("creation_ts")
        if npid in protected_pids or nname.lower() in PROTECTED_PROCESS_IMAGES:
            skipped.append({"pid": npid, "name": nname, "reason": "protected"})
            continue
        res = _terminate_single_verified_pid(npid, nname, nct)
        if res.get("terminated"):
            killed.append(res)
        else:
            skipped.append(res)
    return {"ok": True, "killed": killed, "skipped": skipped}


def _pre_dispatch_deny(reason, code="denied", details=None):
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
        "code": code,
    }
    if details is not None:
        payload["details"] = details
    return payload, reason, 2


PRE_DISPATCH_DEADLINE_SECONDS = 45.0


def _pre_dispatch_deadline_seconds():
    if _is_test_mode():
        raw = os.environ.get("AGYCTL_PRE_DISPATCH_DEADLINE", "").strip()
        if raw:
            try:
                return max(0.05, min(float(raw), 120.0))
            except ValueError:
                pass
    return PRE_DISPATCH_DEADLINE_SECONDS


def _deadline_denial(deadline_ts, deadline_secs):
    if time.monotonic() >= deadline_ts:
        return _pre_dispatch_deny(
            "Dispatch refused: pre-dispatch gate reached its {:.0f}s internal hard deadline.".format(deadline_secs),
            code="pre_dispatch_deadline",
        )
    return None


def _evaluate_pre_dispatch_platform_and_incidents(args):
    if not _is_windows():
        return (
            "antigravity-dev is Windows-only; dispatch_agy is blocked on non-Windows platforms.",
            "non_windows",
            None,
        )
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        return dd_err, "plugin_data_dir_missing", None
    unresolved = list_unresolved_incidents(args)
    if unresolved:
        inc_ids = ", ".join((rec.get("incident_id") or os.path.basename(p)) for p, rec in unresolved)
        return (
            "Dispatch refused: an unresolved unguarded-dispatch incident exists ({}). "
            "Run `agyctl repair` and restart Claude Desktop / Claude Code before dispatching again."
            .format(inc_ids),
            "unresolved_incident",
            {"incident_ids": [rec.get("incident_id") for _p, rec in unresolved]},
        )
    return None


def _evaluate_pre_dispatch_env_and_model(args, model, reg_reader=None):
    cfg = load_config(args)
    allowed_models = get_allowed_models(cfg, args)
    model = str(model or "").strip()
    if not model:
        return (
            "Dispatch refused: tool_input.model must explicitly specify an allowed model.",
            "missing_model",
            None,
        )
    if model.lower().endswith("-xhigh") and not cfg.get("allow_xhigh", False):
        return (
            "Dispatch refused: model '{}' is disabled because allow_xhigh=false in config.".format(model),
            "disallowed_model",
            None,
        )
    if model not in allowed_models:
        return (
            "Dispatch refused: model '{}' is not in the allowed model list from config ({}).".format(
                model, ", ".join(allowed_models)
            ),
            "disallowed_model",
            None,
        )
    invalid_models = set(read_json(invalid_models_path(args), []) or [])
    if model in invalid_models:
        return (
            "Dispatch refused: model '{}' is marked invalid in invalid-models.json.".format(model),
            "invalid_model",
            None,
        )

    guard_ok, guard_reason = _verify_guard_binary_and_manifest(args, os.environ.get("AGY_BIN", ""))
    if not guard_ok:
        return guard_reason, "guard_env_invalid", None

    sp = settings_path(args)
    sdata = read_json(sp, {}) or {}
    settings_env = (sdata.get("env") or {}) if isinstance(sdata, dict) else {}
    gdst = guard_dst(args)
    if not _env_value_matches("AGY_BIN", settings_env.get("AGY_BIN") or "", gdst):
        return (
            "settings.json AGY_BIN does not point to the plugin's installed guard; run `agyctl repair` and restart Claude.",
            "settings_env_invalid",
            None,
        )

    desired = _desired_managed_env(args, settings_env, guard_path=gdst)
    reg = (reg_reader or read_registry_env)()
    for k in MANAGED_ENV_KEYS:
        dval = desired.get(k)
        if k in (reg.get("hklm") or {}) and not _env_value_matches(k, reg["hklm"][k]["value"], dval):
            return (
                "Dispatch refused: Windows machine environment (HKLM) has conflicting {}={}. "
                "An administrator must update or remove it in System Environment Variables."
                .format(k, redact_home(reg["hklm"][k]["value"])),
                "hklm_conflict",
                None,
            )
        if k in (reg.get("hkcu") or {}) and not _env_value_matches(k, reg["hkcu"][k]["value"], dval):
            return (
                "Dispatch refused: Windows user environment (HKCU) has conflicting {}={}. "
                "Run `agyctl repair --yes` (or `antigravity-dev repair`) and fully quit and reopen Claude Desktop / Claude Code."
                .format(k, redact_home(reg["hkcu"][k]["value"])),
                "hkcu_conflict",
                None,
            )
        if k in os.environ and not _env_value_matches(k, os.environ.get(k), dval):
            return (
                "Dispatch refused: inherited process environment has conflicting {}={}. "
                "Fully quit and reopen Claude Desktop / Claude Code from a clean environment."
                .format(k, redact_home(os.environ.get(k))),
                "process_env_conflict",
                None,
            )
    return None


def _evaluate_pre_dispatch_procs(args, procs, by_pid, children_by_ppid):
    sp = settings_path(args)
    claude_pid = _find_claude_ancestor_pid(by_pid, _self_pid())
    if claude_pid is not None:
        ref_ts = _setup_ref_timestamp(args, sp=sp, has_managed_keys=True)
        if ref_ts is None:
            return (
                "Dispatch refused: setup/repair timestamp is missing. Run `agyctl repair` and restart Claude.",
                "missing_setup_timestamp",
                None,
            )
        desc_pids = flatten_tree_pids(build_descendant_tree(claude_pid, by_pid, children_by_ppid))
        stale_mcps = []
        for dpid in desc_pids:
            dp = by_pid.get(dpid)
            if not dp or not is_agy_mcp_server(dp):
                continue
            cts = dp.get("creation_ts")
            if cts is not None and cts < ref_ts:
                stale_mcps.append(dp["pid"])
        if stale_mcps:
            return (
                "Dispatch refused: the agy MCP server (PID {}) in this Claude session started before the last setup/repair "
                "and may hold stale environment variables. Fully quit and reopen Claude Desktop / Claude Code, then resume."
                .format(", ".join(str(x) for x in stale_mcps)),
                "stale_mcp_server",
                None,
            )

    foreign_agy = find_foreign_unguarded_agy(procs, by_pid)
    if foreign_agy:
        pids_str = ", ".join(str(p["pid"]) for p in foreign_agy)
        return (
            "Dispatch refused: live unguarded agy.exe process(es) detected (PID {}) outside an agy-guard Job Object / parent."
            .format(pids_str),
            "foreign_unguarded_agy",
            None,
        )
    return None


def _evaluate_pre_dispatch_quota(
    args, model, deadline_ts=None, deadline_secs=None, usage_fn=None, models_fn=None, short_hook_usage=False
):
    cfg = load_config(args)
    q = load_quota(args)
    if usage_fn is not None:
        usage = usage_fn()
    else:
        rem = max(0.2, deadline_ts - time.monotonic()) if deadline_ts is not None else 15.0
        if short_hook_usage:
            hook_delays = None if (_is_test_mode() and os.environ.get("AGYCTL_USAGE_RETRY_DELAYS", "").strip()) else [5.0]
            usage = fetch_usage(timeout=min(15.0, rem), retry_delays=hook_delays, deadline_ts=deadline_ts)
        else:
            usage = fetch_usage(timeout=min(15.0, rem), deadline_ts=deadline_ts)
    if deadline_ts is not None and deadline_secs is not None:
        denial = _deadline_denial(deadline_ts, deadline_secs)
        if denial is not None:
            return None, ("deadline", denial)
    if models_fn is not None:
        _, display_map, _ = models_fn()
    else:
        rem = max(0.2, deadline_ts - time.monotonic()) if deadline_ts is not None else 15.0
        _, display_map, _ = list_agy_models_with_names(timeout=min(15.0, rem))
    if deadline_ts is not None and deadline_secs is not None:
        denial = _deadline_denial(deadline_ts, deadline_secs)
        if denial is not None:
            return None, ("deadline", denial)
    pool = model_pool(model, usage, display_map)
    gate = check_pool_gate(args, cfg, usage, q, pool, model=model)
    if gate.get("blocked"):
        reason_code = gate.get("reason") or "quota_blocked"
        reset = gate.get("resume_after_utc")
        if reason_code == "quota_unknown":
            msg = "Dispatch refused: Antigravity quota status is unknown ({}). Retry later; never bypass quota.".format(
                usage.get("error") or "agy usage unavailable"
            )
        else:
            msg = "Dispatch refused: quota gate blocked ({}) for pool '{}'{}. Wait for reset; never use force.".format(
                reason_code, pool, " until {}".format(reset) if reset else ""
            )
        return None, (msg, reason_code, gate)
    return {"pool": pool, "gate": gate}, None


def evaluate_pre_dispatch(args, stdin_data=None, reg_reader=None, procs_fn=None, usage_fn=None, models_fn=None):
    deadline_secs = _pre_dispatch_deadline_seconds()
    deadline_ts = time.monotonic() + deadline_secs

    fail = _evaluate_pre_dispatch_platform_and_incidents(args)
    if fail is not None:
        return _pre_dispatch_deny(fail[0], code=fail[1], details=fail[2])

    if stdin_data is None:
        stdin_data = _hook_read_stdin()
    if not isinstance(stdin_data, dict):
        return _pre_dispatch_deny("Pre-dispatch hook received invalid input payload.", code="invalid_input")
    tool_input = stdin_data.get("tool_input")
    if not isinstance(tool_input, dict):
        return _pre_dispatch_deny("Pre-dispatch hook requires tool_input in the hook payload.", code="missing_tool_input")
    if tool_input.get("force"):
        return _pre_dispatch_deny("Dispatch refused: force=True is forbidden.", code="force_forbidden")

    model = str(tool_input.get("model") or "").strip()
    fail = _evaluate_pre_dispatch_env_and_model(args, model, reg_reader=reg_reader)
    if fail is not None:
        return _pre_dispatch_deny(fail[0], code=fail[1], details=fail[2])

    denial = _deadline_denial(deadline_ts, deadline_secs)
    if denial is not None:
        return denial
    try:
        if procs_fn is not None:
            procs = procs_fn()
        else:
            rem = max(0.5, deadline_ts - time.monotonic())
            procs = list_processes(timeout=min(15.0, rem))
    except Exception as exc:
        denial = _deadline_denial(deadline_ts, deadline_secs)
        if denial is not None:
            return denial
        return _pre_dispatch_deny(
            "Dispatch refused: could not inspect running processes ({}).".format(exc),
            code="process_list_failed",
        )
    denial = _deadline_denial(deadline_ts, deadline_secs)
    if denial is not None:
        return denial
    by_pid, children_by_ppid = build_process_index(procs)

    fail = _evaluate_pre_dispatch_procs(args, procs, by_pid, children_by_ppid)
    if fail is not None:
        return _pre_dispatch_deny(fail[0], code=fail[1], details=fail[2])

    denial = _deadline_denial(deadline_ts, deadline_secs)
    if denial is not None:
        return denial
    qres, qfail = _evaluate_pre_dispatch_quota(
        args, model, deadline_ts=deadline_ts, deadline_secs=deadline_secs,
        usage_fn=usage_fn, models_fn=models_fn, short_hook_usage=True,
    )
    if qfail is not None:
        if qfail[0] == "deadline":
            return qfail[1]
        return _pre_dispatch_deny(qfail[0], code=qfail[1], details=qfail[2])

    return {
        "ok": True,
        "continue": True,
        "decision": "allow",
        "model": model,
        "pool": qres["pool"],
    }, None, 0


def cmd_hook_pre_dispatch(args):
    try:
        payload, deny_reason, rc = evaluate_pre_dispatch(args)
    except PluginDataDirError as exc:
        payload, deny_reason, rc = _pre_dispatch_deny(str(exc), code="plugin_data_dir_missing")
    except Exception as exc:
        payload, deny_reason, rc = _pre_dispatch_deny(
            "Dispatch refused: pre-dispatch gate error ({}).".format(exc),
            code="hook_error",
        )
    if rc != 0 and deny_reason:
        print(deny_reason, file=sys.stderr)
    print(json.dumps(payload))
    return rc


def _extract_run_id_from_tool_response(resp):
    if isinstance(resp, dict):
        for key in ("run_id", "runId"):
            val = resp.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for key in ("result", "data", "output", "response"):
            if key in resp:
                got = _extract_run_id_from_tool_response(resp[key])
                if got:
                    return got
        if "content" in resp:
            got = _extract_run_id_from_tool_response(resp["content"])
            if got:
                return got
    elif isinstance(resp, list):
        for item in resp:
            got = _extract_run_id_from_tool_response(item)
            if got:
                return got
    elif isinstance(resp, str):
        s = resp.strip()
        if not s:
            return None
        try:
            parsed = json.loads(s)
            got = _extract_run_id_from_tool_response(parsed)
            if got:
                return got
        except ValueError:
            pass
        for pat in (
            r'"run_id"\s*:\s*"([^"]+)"',
            r"'run_id'\s*:\s*'([^']+)'",
            r"\brun_id\b\s*[:=]\s*([A-Za-z0-9_.-]+)",
        ):
            m = re.search(pat, s)
            if m:
                return m.group(1)
    return None


def evaluate_post_dispatch(args, stdin_data=None, procs_fn=None, kill_fn=None):
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        return {"ok": False, "decision": "block", "reason": dd_err, "error": dd_err}, 0
    if stdin_data is None:
        stdin_data = _hook_read_stdin()
    if not isinstance(stdin_data, dict):
        stdin_data = {}
    tool_resp = stdin_data.get("tool_response")
    run_id = _extract_run_id_from_tool_response(tool_resp) or _extract_run_id_from_tool_response(stdin_data)
    if not run_id:
        if isinstance(tool_resp, dict) and tool_resp.get("isError"):
            return {"ok": True, "skipped": "tool_response indicates error before run launch"}, 0
        reason = "Post-dispatch check could not identify run_id from tool_response."
        _ipath, inc = write_incident(args, run_id=None, reason=reason)
        return {
            "decision": "block",
            "reason": (
                "SECURITY INCIDENT ({}): {}. Do NOT dispatch again; run `agyctl repair` before dispatching."
                .format(inc["incident_id"], reason)
            ),
            "incident": inc,
        }, 0

    rpath = resolve_record_path(run_id)
    if not os.path.isfile(rpath):
        reason = "Wrapper run record not found for run_id {}.".format(run_id)
        _ipath, inc = write_incident(args, run_id=run_id, reason=reason)
        return {
            "decision": "block",
            "reason": (
                "SECURITY INCIDENT ({}): {}. Do NOT dispatch again; run `agyctl repair` before dispatching."
                .format(inc["incident_id"], reason)
            ),
            "incident": inc,
        }, 0

    rec = read_json(rpath)
    if not isinstance(rec, dict):
        reason = "Wrapper run record for {} is invalid JSON.".format(run_id)
        _ipath, inc = write_incident(args, run_id=run_id, reason=reason)
        return {
            "decision": "block",
            "reason": (
                "SECURITY INCIDENT ({}): {}. Do NOT dispatch again; run `agyctl repair` before dispatching."
                .format(inc["incident_id"], reason)
            ),
            "incident": inc,
        }, 0

    argv = rec.get("argv")
    argv0 = argv[0] if isinstance(argv, list) and argv else ""
    pid = rec.get("pid")
    raw_start = rec.get("started_at") or rec.get("started_at_utc") or rec.get("created_at")
    rec_start_ts = float(raw_start) if isinstance(raw_start, (int, float)) else parse_iso_utc(raw_start)
    gdst = os.path.abspath(guard_dst(args))

    procs = (procs_fn or list_processes)()
    by_pid, children_by_ppid = build_process_index(procs)

    violations = []
    kill_targets = []
    seen_targets = set()
    config_lookup_error = None

    if not argv0:
        violations.append("run record argv[0] is missing")
    else:
        argv0_exp = os.path.expandvars(str(argv0))
        if os.path.basename(argv0_exp).lower() != "agy-guard.exe":
            violations.append("argv[0] is {} (not agy-guard.exe)".format(redact_home(str(argv0))))
        elif os.path.isabs(argv0_exp) and os.path.normcase(os.path.abspath(argv0_exp)) != os.path.normcase(gdst):
            if not os.path.isfile(gdst):
                config_lookup_error = "installed guard binary missing at {}; run repair".format(redact_home(gdst))
            else:
                violations.append("argv[0] ({}) is not the plugin's installed guard".format(redact_home(argv0_exp)))

    pid_matched_live = False
    if isinstance(pid, int) and pid in by_pid:
        proc = by_pid[pid]
        p_ts = proc.get("creation_ts")
        if rec_start_ts is not None and p_ts is not None and abs(p_ts - rec_start_ts) <= 15.0:
            pid_matched_live = True
            if (proc.get("name") or "").lower() != "agy-guard.exe":
                violations.append("live process at pid {} is {} instead of agy-guard.exe".format(pid, proc.get("name")))
                if pid not in seen_targets:
                    seen_targets.add(pid)
                    kill_targets.append((pid, proc.get("name"), p_ts))

    # Verify any agy.exe started for this run has agy-guard.exe as parent
    guard_states = load_guard_state_files()
    run_desc_pids = set()
    if pid_matched_live:
        run_desc_pids = set(flatten_tree_pids(build_descendant_tree(pid, by_pid, children_by_ppid)))
    rec_cwd = rec.get("cwd")
    rec_cwd_norm = os.path.normcase(os.path.abspath(rec_cwd)) if isinstance(rec_cwd, str) and rec_cwd else None
    other_unguarded = []
    for p in procs:
        if (p.get("name") or "").lower() != "agy.exe":
            continue
        ppid_val = p["pid"]
        p_ts = p.get("creation_ts")
        belongs_to_run = False
        if ppid_val == pid and pid_matched_live:
            belongs_to_run = True
        elif ppid_val in run_desc_pids:
            belongs_to_run = True
        elif rec_start_ts is not None and p_ts is not None and (rec_start_ts - 2.0) <= p_ts <= (rec_start_ts + 30.0):
            cmd_l = (p.get("command_line") or "").lower()
            if run_id.lower() in cmd_l or (rec_cwd_norm and rec_cwd_norm in cmd_l.replace("/", "\\")):
                belongs_to_run = True
        if belongs_to_run:
            if not _parent_chain_reaches_guard(ppid_val, by_pid):
                violations.append("agy.exe pid {} does not have agy-guard.exe as parent".format(ppid_val))
                if ppid_val not in seen_targets and p_ts is not None:
                    seen_targets.add(ppid_val)
                    kill_targets.append((ppid_val, p.get("name"), p_ts))
        elif not _is_agy_in_guard_job_or_child(p, by_pid, guard_states):
            other_unguarded.append({
                "pid": ppid_val,
                "name": p.get("name"),
                "creation_date": p.get("creation_date"),
                "command_line": redact_home(p.get("command_line") or ""),
            })
            violations.append(
                "other unguarded agy.exe PID {} found (not proven to belong to this run; NOT terminated - inspect PID {})"
                .format(ppid_val, ppid_val)
            )

    if not violations:
        if config_lookup_error:
            return {
                "ok": False,
                "decision": "block",
                "reason": config_lookup_error,
                "error": config_lookup_error,
            }, 0
        return {
            "ok": True,
            "guarded": True,
            "run_id": run_id,
            "argv0": redact_home(str(argv0)),
        }, 0

    term_results = []
    killer = kill_fn or _terminate_verified_process_tree
    for tpid, tname, tct in kill_targets:
        term_results.append(
            killer(tpid, tname, tct, procs=procs, by_pid=by_pid, children_by_ppid=children_by_ppid)
        )

    reason_text = "; ".join(violations)
    inc_extra = {"other_unguarded_agy": other_unguarded} if other_unguarded else None
    _ipath, inc = write_incident(
        args,
        run_id=run_id,
        reason=reason_text,
        argv0=argv0,
        pid=pid,
        termination=term_results,
        extra=inc_extra,
    )
    other_pids = ", ".join(str(x["pid"]) for x in other_unguarded)
    if kill_targets and other_unguarded:
        action_note = (
            "Any verified unguarded process tree for this run was terminated; "
            "other unguarded agy.exe PID(s) {} were NOT terminated (inspect PID(s) {} manually) "
            "and an incident record was written."
        ).format(other_pids, other_pids)
    elif other_unguarded:
        action_note = (
            "Other unguarded agy.exe PID(s) {} were NOT terminated (not proven to belong to this run; "
            "inspect PID(s) {} manually) and an incident record was written."
        ).format(other_pids, other_pids)
    else:
        action_note = "Any verified unguarded process tree was terminated and an incident record was written."
    block_msg = (
        "SECURITY INCIDENT ({}): dispatch_agy run {} was NOT guarded ({}). "
        "{} "
        "Do NOT dispatch again. Run `agyctl repair` and restart Claude Desktop / Claude Code."
    ).format(inc["incident_id"], run_id, reason_text, action_note)
    return {
        "decision": "block",
        "reason": block_msg,
        "incident": inc,
        "termination": term_results,
    }, 0


def cmd_hook_post_dispatch(args):
    try:
        payload, rc = evaluate_post_dispatch(args)
    except PluginDataDirError as exc:
        payload = {"ok": False, "decision": "block", "reason": str(exc), "error": str(exc)}
        rc = 0
    except Exception as exc:
        reason = "Post-dispatch verification error: {}".format(exc)
        payload = {
            "ok": False,
            "decision": "block",
            "reason": reason,
            "error": str(exc),
        }
        rc = 2
    print(json.dumps(payload))
    return rc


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
            _update_session_timing(args, session_start_utc=iso_us(now_utc()))
            warnings = []
            unresolved = list_unresolved_incidents(args)
            if unresolved:
                inc_ids = ", ".join((rec.get("incident_id") or os.path.basename(p)) for p, rec in unresolved)
                warnings.append(
                    "[antigravity-dev] SECURITY INCIDENT unresolved ({}). Dispatch is blocked until `agyctl repair` succeeds."
                    .format(inc_ids)
                )
            sp = settings_path(args)
            sdata = read_json(sp, {}) or {}
            settings_env = (sdata.get("env") or {}) if isinstance(sdata, dict) else {}
            gdst, _rdir = resolve_existing_guard_path(args)
            desired = _desired_managed_env(args, settings_env, guard_path=gdst or guard_dst(args))
            conflicts = detect_env_conflicts(args, desired)
            if conflicts:
                hkcu_keys = sorted({c["key"] for c in conflicts if c["scope"] == "hkcu"})
                hklm_keys = sorted({c["key"] for c in conflicts if c["scope"] == "hklm"})
                proc_keys = sorted({c["key"] for c in conflicts if c["scope"] == "process_env"})
                if hkcu_keys:
                    warnings.append(
                        "[antigravity-dev] Warning: Windows user environment (HKCU) conflicts for {}. "
                        "Run `agyctl repair` (with consent) and fully quit and reopen Claude Desktop before dispatching."
                        .format(", ".join(hkcu_keys))
                    )
                if hklm_keys:
                    warnings.append(
                        "[antigravity-dev] Warning: Windows machine environment (HKLM) conflicts for {}. "
                        "An administrator must update or remove them in System Environment Variables."
                        .format(", ".join(hklm_keys))
                    )
                if proc_keys:
                    warnings.append(
                        "[antigravity-dev] Warning: Inherited process environment conflicts for {}. "
                        "Fully quit and reopen Claude Desktop / Claude Code from a clean environment."
                        .format(", ".join(proc_keys))
                    )
            for w in warnings:
                print(w)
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
    elevated = is_elevated_admin()
    res = {"project": proj, "already_locked": already, "commands": [" ".join(c) for c in cmds],
           "dry_run": bool(args.dry_run), "elevated_admin": elevated, "effective_protection": not elevated}
    if elevated:
        res["warning"] = (
            "Current process is an elevated administrator; NTFS ACL deny ACEs are not enforced against elevated administrator processes."
        )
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
    res["effective_protection"] = bool(res["ok"]) and not elevated
    res["unlock"] = "agyctl unlock-config <dir> (needs UAC elevation)"
    return out(res, 0 if res["ok"] else 1)


def cmd_check_lock(args):
    proj = norm_project(args.project_dir)
    _name, sid = current_user_sid()
    dirs, files = lock_targets(proj)
    items = [acl_state(p, sid) for p in dirs + files]
    locked = bool(items) and all(i["locked"] for i in items)
    elevated = is_elevated_admin()
    res = {
        "project": proj,
        "locked": locked,
        "elevated_admin": elevated,
        "effective_protection": bool(locked) and not elevated,
        "items": items,
        "protected_hashes": protected_hashes(proj),
    }
    if elevated:
        res["warning"] = (
            "Current process is an elevated administrator; NTFS ACL deny ACEs are not enforced against elevated administrator processes."
        )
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
    dd_err = _check_plugin_data_dir_ready(args)
    if dd_err:
        return stop_out({"ok": False, "guard_active": False, "error": dd_err}, 9, dd_err)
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


def _safe_int(val):
    if isinstance(val, bool) or val is None:
        return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _display_transcript_path(path, show_path=False):
    if not path:
        return ""
    if show_path:
        return redact_home(os.path.abspath(path))
    return os.path.basename(os.path.normpath(path)) or redact_home(path)


def measure_transcript(path, first=None, since=None, until=None, show_path=False):
    """Measure a Claude transcript JSONL, deduplicating responses by requestId (fallback message.id)."""
    if first is not None and first < 0:
        return {"ok": False, "error": "--first must be >= 0"}, 2
    since_ts = None
    until_ts = None
    if since:
        since_ts = parse_iso_utc(since)
        if since_ts is None:
            return {"ok": False, "error": f"invalid --since ISO timestamp: {since}"}, 2
    if until:
        until_ts = parse_iso_utc(until)
        if until_ts is None:
            return {"ok": False, "error": f"invalid --until ISO timestamp: {until}"}, 2
    if not path or not os.path.isfile(path):
        disp = _display_transcript_path(path, show_path=show_path)
        return {"ok": False, "error": f"transcript file not found: {disp}"}, 2

    responses = {}
    malformed_lines = 0
    lines_read = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line_no, raw_line in enumerate(fh, 1):
            s = raw_line.strip()
            if not s:
                continue
            lines_read += 1
            try:
                obj = json.loads(s)
            except ValueError:
                malformed_lines += 1
                continue
            if not isinstance(obj, dict):
                malformed_lines += 1
                continue
            if obj.get("type") != "assistant":
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue

            ts_str = obj.get("timestamp")
            ts_val = parse_iso_utc(ts_str) if isinstance(ts_str, str) else None
            if since_ts is not None and (ts_val is None or ts_val < since_ts):
                continue
            if until_ts is not None and (ts_val is None or ts_val > until_ts):
                continue

            req_key = (
                obj.get("requestId")
                or obj.get("request_id")
                or msg.get("id")
                or f"__line_{line_no}"
            )
            entry = responses.get(req_key)
            if entry is None:
                entry = {
                    "usage": usage,
                    "model": None,
                    "first_ts": None,
                    "last_ts": None,
                    "tool_ids": set(),
                    "anon_tool_calls": 0,
                }
                responses[req_key] = entry
            else:
                entry["usage"] = usage

            model = msg.get("model")
            if isinstance(model, str) and model.strip():
                entry["model"] = model.strip()
            if isinstance(ts_str, str) and ts_val is not None:
                if entry["first_ts"] is None or ts_val < entry["first_ts"][0]:
                    entry["first_ts"] = (ts_val, ts_str)
                if entry["last_ts"] is None or ts_val > entry["last_ts"][0]:
                    entry["last_ts"] = (ts_val, ts_str)

            content = msg.get("content")
            if isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict) and blk.get("type") == "tool_use":
                        tid = blk.get("id")
                        if isinstance(tid, str) and tid:
                            entry["tool_ids"].add(tid)
                        else:
                            entry["anon_tool_calls"] += 1

    selected = list(responses.values())
    if first is not None:
        selected = selected[:first]

    total_input = 0
    total_output = 0
    total_thinking = 0
    total_cache_read = 0
    total_cache_write = 0
    total_cache_write_5m = 0
    total_cache_write_1h = 0
    total_tool_calls = 0
    models = {}
    min_ts = None
    max_ts = None

    for ent in selected:
        u = ent["usage"]
        total_input += _safe_int(u.get("input_tokens"))
        total_output += _safe_int(u.get("output_tokens"))
        details = u.get("output_tokens_details")
        if isinstance(details, dict):
            total_thinking += _safe_int(details.get("thinking_tokens"))
        total_cache_read += _safe_int(u.get("cache_read_input_tokens"))
        cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
        cw5 = _safe_int(cc.get("ephemeral_5m_input_tokens"))
        cw1h = _safe_int(cc.get("ephemeral_1h_input_tokens"))
        cwt = (
            _safe_int(u.get("cache_creation_input_tokens"))
            if u.get("cache_creation_input_tokens") is not None
            else (cw5 + cw1h)
        )
        total_cache_write_5m += cw5
        total_cache_write_1h += cw1h
        total_cache_write += cwt
        total_tool_calls += len(ent["tool_ids"]) + ent["anon_tool_calls"]
        mname = ent["model"] or "unknown"
        models[mname] = models.get(mname, 0) + 1
        if ent["first_ts"] is not None:
            if min_ts is None or ent["first_ts"][0] < min_ts[0]:
                min_ts = ent["first_ts"]
        if ent["last_ts"] is not None:
            if max_ts is None or ent["last_ts"][0] > max_ts[0]:
                max_ts = ent["last_ts"]

    return {
        "ok": True,
        "path": _display_transcript_path(path, show_path=show_path),
        "responses": len(selected),
        "input": total_input,
        "output": total_output,
        "thinking": total_thinking,
        "cache_read": total_cache_read,
        "cache_write": total_cache_write,
        "cache_write_5m": total_cache_write_5m,
        "cache_write_1h": total_cache_write_1h,
        "tool_calls": total_tool_calls,
        "first_timestamp": min_ts[1] if min_ts else None,
        "last_timestamp": max_ts[1] if max_ts else None,
        "models": dict(sorted(models.items())),
        "lines_read": lines_read,
        "malformed_lines": malformed_lines,
    }, 0


def format_measure_text(res):
    if not res.get("ok"):
        return "error: " + str(res.get("error") or "measure failed")
    models_str = ", ".join(f"{k}={v}" for k, v in (res.get("models") or {}).items()) or "none"
    lines = [
        f"transcript: {res.get('path') or '-'}",
        f"responses: {res['responses']}  tool_calls: {res['tool_calls']}",
        f"input: {res['input']}  output: {res['output']} (thinking: {res['thinking']}, part of output)",
        f"cache_read: {res['cache_read']}  cache_write: {res['cache_write']} (5m: {res['cache_write_5m']}, 1h: {res['cache_write_1h']})",
        f"models: {models_str}",
        f"timestamps: {res['first_timestamp'] or '-'} .. {res['last_timestamp'] or '-'}",
    ]
    if res.get("malformed_lines"):
        lines.append(f"malformed_lines: {res['malformed_lines']}")
    return "\n".join(lines)


def cmd_measure(args):
    res, rc = measure_transcript(
        args.transcript,
        first=args.first,
        since=args.since,
        until=args.until,
        show_path=bool(getattr(args, "show_path", False)),
    )
    if getattr(args, "json", False):
        return out(res, rc)
    print(format_measure_text(res))
    return rc


def _load_telemetry_cli():
    tools_dir = os.path.dirname(os.path.abspath(__file__))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    return importlib.import_module("telemetry.cli")


def _load_telemetry_module(submod):
    tools_dir = os.path.dirname(os.path.abspath(__file__))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    return importlib.import_module(f"telemetry.{submod}")


def _resolve_telemetry_dirs(args):
    info = resolve_data_dir_info(args)
    db_override = getattr(args, "db", None)
    if db_override and str(db_override).strip():
        dd = info.get("path") if info.get("confirmed") else None
    else:
        dd = data_dir(args)

    arg_runs = getattr(args, "runs_dir", None)
    if arg_runs and str(arg_runs).strip():
        rdir = os.path.abspath(str(arg_runs).strip())
    elif _is_test_mode():
        env_r = os.environ.get("AGYCTL_RUNS_DIR") or os.environ.get("AGENT_MCP_RUN_DIR")
        rdir = os.path.expanduser(env_r.strip()) if (env_r and env_r.strip()) else None
    else:
        rdir = get_runs_dir()

    arg_guard = getattr(args, "guard_runs_dir", None)
    if arg_guard and str(arg_guard).strip():
        gdir = os.path.abspath(str(arg_guard).strip())
    elif _is_test_mode():
        env_g = os.environ.get("AGY_GUARD_STATE_DIR", "").strip()
        if env_g:
            gdir = os.path.expanduser(env_g)
        elif dd:
            cand = os.path.join(dd, "guard-runs")
            gdir = cand if os.path.isdir(cand) else None
        else:
            gdir = None
    else:
        gdir = guard_runs_dir()

    arg_roots = getattr(args, "transcript_roots", None) or []
    if arg_roots:
        troots = [os.path.abspath(os.path.expanduser(r)) for r in arg_roots if r and str(r).strip()]
    elif _is_test_mode():
        cfg_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
        troots = [os.path.join(os.path.abspath(cfg_env), "projects")] if cfg_env else []
    else:
        cfg_env = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
        cfg = os.path.abspath(cfg_env) if cfg_env else os.path.join(
            os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".claude"
        )
        troots = [os.path.join(cfg, "projects")]

    return dd, info, rdir, gdir, troots


def cmd_telemetry(args):
    tel_cli = _load_telemetry_cli()
    dd, info, rdir, gdir, troots = _resolve_telemetry_dirs(args)
    action = args.telemetry_action
    as_json = bool(getattr(args, "json", False))
    db_override = getattr(args, "db", None)

    if action == "where":
        return tel_cli.run_where(
            db_override=db_override,
            data_dir=dd,
            data_dir_source=info.get("source"),
            runs_dir=rdir,
            guard_runs_dir=gdir,
            as_json=as_json,
        )
    if action == "ingest":
        return tel_cli.run_ingest(
            db_override=db_override,
            data_dir=dd,
            transcript_roots=troots,
            projects=getattr(args, "projects", None) or [],
            runs_dir=rdir,
            guard_runs_dir=gdir,
            as_json=as_json,
        )
    if action == "report":
        return tel_cli.run_report(
            db_override=db_override,
            data_dir=dd,
            project_filter=getattr(args, "project_dir", None),
            period=getattr(args, "period", "all"),
            report_format=getattr(args, "report_format", None),
            out_dir=getattr(args, "out_dir", None),
            now_utc=getattr(args, "now_utc", None),
            as_json=as_json,
        )
    if action == "export-evidence":
        return tel_cli.run_export_evidence(
            db_override=db_override,
            data_dir=dd,
            project_id=getattr(args, "project_id", None),
            out_zip=getattr(args, "out_zip", None),
            evidence_dir=getattr(args, "evidence_dir", None),
            period=getattr(args, "period", "all"),
            as_json=as_json,
        )
    if action == "model-advice":
        return tel_cli.run_model_advice(
            db_override=db_override,
            data_dir=dd,
            project_filter=getattr(args, "project_dir", None),
            category=getattr(args, "category", None),
            risk_class=getattr(args, "risk_class", None),
            size_band=getattr(args, "size_band", None),
            policy_path=getattr(args, "policy_path", None),
            as_json=as_json,
        )
    return 2


def cmd_dashboard(args):
    tel_schema = _load_telemetry_module("schema")
    tel_server = _load_telemetry_module("server")
    try:
        host = tel_server.validate_bind_host(getattr(args, "host", "127.0.0.1"))
    except ValueError as exc:
        return out({"ok": False, "error": str(exc)}, 2)

    dd, _info, rdir, gdir, troots = _resolve_telemetry_dirs(args)
    db_path = tel_schema.resolve_db_path(db_override=getattr(args, "db", None), resolved_data_dir=dd)
    try:
        return tel_server.serve_dashboard(
            db_path=db_path,
            data_dir=dd,
            transcript_roots=troots,
            projects=getattr(args, "projects", None) or [],
            runs_dir=rdir,
            guard_runs_dir=gdir,
            evidence_dir=getattr(args, "evidence_dir", None),
            host=host,
            port=int(getattr(args, "port", 0)),
            idle_timeout_s=float(getattr(args, "idle_timeout", 1200.0)),
            refresh_cooldown_s=float(getattr(args, "refresh_cooldown", 5.0)),
            no_browser=bool(getattr(args, "no_browser", False)),
            usage_fetcher=fetch_usage,
        )
    except ValueError as exc:
        return out({"ok": False, "error": str(exc)}, 2)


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
    p = sp("preflight", cmd_preflight)
    p.add_argument("--project-dir", default=None)
    p = sp("preflight-all", cmd_preflight_all)
    p.add_argument("--project", "--project-dir", dest="project_dir", required=True)
    p.add_argument("--model", required=True)
    p = sp("await-run", cmd_await_run)
    p.add_argument("--run-id", default=None)
    p.add_argument("--guard-pid", type=int, default=None)
    p.add_argument("--max-wait", type=float, default=3900.0)
    p.add_argument("--poll-interval", type=float, default=None)
    p.add_argument("--project-dir", default=None)
    p = sp("wait-run", cmd_wait_run)
    p.add_argument("--run-id", required=True)
    p.add_argument("--max-wait", type=float, default=3900.0)
    p.add_argument("--poll-interval", type=float, default=None)
    p.add_argument("--project-dir", default=None)
    p.add_argument("--since-head", default=None)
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
    p = sp("where", cmd_where)
    p.add_argument("--json", action="store_true")
    p = sp("usage", cmd_usage)
    p.add_argument("--json", action="store_true")
    p = sp("config", cmd_config)
    p.add_argument("action", choices=["get", "set"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p.add_argument("--offline-ok", action="store_true",
                   help="extra_allowed_models: accept ids when `agy models` is unavailable")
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
    p.add_argument("--json", action="store_true")
    p = sp("desktop-status", cmd_desktop_status)
    p.add_argument("--json", action="store_true")
    p = sp("desktop-restart", cmd_desktop_restart)
    p.add_argument("--json", action="store_true")
    p = sp("install", cmd_install)
    p.add_argument("--yes-consented", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--upgrade", action="store_true")
    p.add_argument("--tag", default="v0.10.0")
    p.add_argument("--marketplace-source", default=None)
    p.add_argument("--plugin-root", default=None)
    p.add_argument("--launcher-source", default=None)
    p.add_argument("--launcher-target", default=None)
    p.add_argument("--dashboard-shortcut", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sp("repair", cmd_repair)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--tag", default="v0.10.0")
    p.add_argument("--marketplace-source", default=None)
    p.add_argument("--plugin-root", default=None)
    p.add_argument("--dashboard-shortcut", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sp("update", cmd_update)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--tag", default="v0.10.0")
    p.add_argument("--marketplace-source", default=None)
    p.add_argument("--plugin-root", default=None)
    p.add_argument("--json", action="store_true")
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
    p.add_argument("--restore", action="store_true")
    p.add_argument("--project-dir", default=None)
    p = sp("lock", cmd_lock)
    p.add_argument("action", choices=["acquire", "release", "status"])
    p.add_argument("project_dir", nargs="?", default=None)
    p.add_argument("--other", action="store_true")
    p.add_argument("--i-understand", action="store_true")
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
    sp("hook-pre-dispatch", cmd_hook_pre_dispatch)
    sp("hook-post-dispatch", cmd_hook_post_dispatch)
    sp("progress", cmd_progress, True)
    p = sp("verify", cmd_verify, True)
    p.add_argument("--req", required=True)
    p.add_argument("--evidence", required=True)
    p = sp("brief", cmd_brief)
    p.add_argument("project_dir", nargs="?", default=None)
    p.add_argument("--project", dest="project_opt", default=None)
    p.add_argument("--iteration", type=int, required=True)
    p.add_argument("--req", default="")
    p.add_argument("--extra", default="")
    p.add_argument("--task-file", default=None)
    p.add_argument("--time-budget", default="45 minutes")
    p.add_argument("--set-iteration", action="store_true")
    p = sp("record-dispatch", cmd_record_dispatch)
    p.add_argument("project_dir", nargs="?", default=None)
    p.add_argument("--project", dest="project_opt", default=None)
    p.add_argument("--iteration", type=int, default=None)
    p.add_argument("--run-id", default=None)
    p.add_argument("--model", required=True)
    p.add_argument("--reason", "--selection-reason", dest="selection_reason", required=True)
    p.add_argument("--decision-id", default=None)
    p.add_argument("--risk", "--risk-class", dest="risk_class", choices=["low", "medium", "high"], default=None)
    p.add_argument("--paths", nargs="*", default=None)
    p.add_argument("--head", default=None)
    p = sp("audit-pack", cmd_audit_pack, True)
    p.add_argument("--since", required=True)
    p.add_argument("--tests", default=None)
    p.add_argument("--test-timeout", type=int, default=600)
    p.add_argument("--allow-pipe", action="store_true")
    p.add_argument("--iteration", type=int, default=None)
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
    p = sp("measure", cmd_measure)
    p.add_argument("transcript")
    p.add_argument("--first", type=int, default=None)
    p.add_argument("--since", default=None)
    p.add_argument("--until", default=None)
    p.add_argument("--show-path", action="store_true")
    p.add_argument("--json", action="store_true")

    p_tel = sub.add_parser("telemetry")
    p_tel.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    p_tel.add_argument("--settings", default=argparse.SUPPRESS)
    tel_sub = p_tel.add_subparsers(dest="telemetry_action", required=True)

    def _tel_sp(name):
        tp = tel_sub.add_parser(name)
        tp.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
        tp.add_argument("--settings", default=argparse.SUPPRESS)
        tp.add_argument("--db", default=None)
        tp.add_argument("--json", action="store_true")
        tp.set_defaults(func=cmd_telemetry)
        return tp

    tp_ing = _tel_sp("ingest")
    tp_ing.add_argument("--transcript-root", dest="transcript_roots", action="append", default=[])
    tp_ing.add_argument("--project", dest="projects", action="append", default=[])
    tp_ing.add_argument("--runs-dir", default=None)
    tp_ing.add_argument("--guard-runs-dir", default=None)

    tp_rep = _tel_sp("report")
    tp_rep.add_argument("--project", dest="project_dir", default=None)
    tp_rep.add_argument("--period", choices=["day", "week", "month", "all"], default="all")
    tp_rep.add_argument("--format", dest="report_format", choices=["md", "html", "csv", "json"], default=None)
    tp_rep.add_argument("--out", dest="out_dir", default=None)
    tp_rep.add_argument("--now", dest="now_utc", default=None)

    tp_exp = _tel_sp("export-evidence")
    tp_exp.add_argument("--project", dest="project_id", required=True)
    tp_exp.add_argument("--out", dest="out_zip", required=True)
    tp_exp.add_argument("--period", choices=["day", "week", "month", "all"], default="all")
    tp_exp.add_argument("--evidence-dir", default=None)

    _tel_sp("where")

    tp_adv = _tel_sp("model-advice")
    tp_adv.add_argument("--project", dest="project_dir", default=None)
    tp_adv.add_argument("--category", default=None)
    tp_adv.add_argument("--risk", dest="risk_class", choices=["low", "medium", "high"], default=None)
    tp_adv.add_argument("--size-band", dest="size_band", choices=["S", "M", "L"], default=None)
    tp_adv.add_argument("--policy", dest="policy_path", default=None)

    p_dash = sp("dashboard", cmd_dashboard)
    p_dash.add_argument("--db", default=None)
    p_dash.add_argument("--host", default="127.0.0.1")
    p_dash.add_argument("--port", type=int, default=0)
    p_dash.add_argument("--idle-timeout", type=float, default=1200.0)
    p_dash.add_argument("--refresh-cooldown", type=float, default=5.0)
    p_dash.add_argument("--no-browser", action="store_true")
    p_dash.add_argument("--transcript-root", dest="transcript_roots", action="append", default=[])
    p_dash.add_argument("--project", dest="projects", action="append", default=[])
    p_dash.add_argument("--runs-dir", default=None)
    p_dash.add_argument("--guard-runs-dir", default=None)
    p_dash.add_argument("--evidence-dir", default=None)
    return parser


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        return args.func(args)
    except PluginDataDirError as exc:
        return out({"ok": False, "error": str(exc)}, 2)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


if __name__ == "__main__":
    sys.exit(main())
