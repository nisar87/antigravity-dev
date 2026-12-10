#!/usr/bin/env python3
"""Process control and diagnostics CLI for agy-guard and plugin-launched agy."""

import argparse
import datetime
import glob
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


def list_processes():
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
    result = []
    for item in data:
        if not isinstance(item, dict):
            continue
        pid = item.get("ProcessId")
        ppid = item.get("ParentProcessId")
        if pid is None:
            continue
        cdate = item.get("CreationDate")
        result.append(
            {
                "pid": int(pid),
                "ppid": int(ppid) if ppid is not None else 0,
                "name": item.get("Name") or "",
                "command_line": item.get("CommandLine") or "",
                "creation_date": cdate,
                "creation_ts": parse_iso_utc(cdate),
            }
        )
    return result


def is_plugin_agy(proc):
    return (
        proc["name"].lower() == "agy.exe"
        and "--dangerously-skip-permissions" in proc["command_line"]
    )


def is_agy_guard(proc):
    return proc["name"].lower() == "agy-guard.exe"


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
    override = os.environ.get("AGYCTL_RUNS_DIR")
    if override and override.strip():
        return override.strip()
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


def cmd_preflight(_args):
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
    for path, rec in load_run_records():
        if "_parse_error" in rec:
            continue
        pid = rec.get("pid")
        if isinstance(pid, int) and pid in by_pid:
            proc_info = by_pid[pid]
            live_records.append(
                {
                    "run_id": rec.get("run_id") or os.path.splitext(os.path.basename(path))[0],
                    "record_path": path,
                    "recorded_state": rec.get("state"),
                    "pid": pid,
                    "live_process_name": proc_info["name"],
                    "live_command_line": proc_info["command_line"],
                }
            )
    ok = (not guards) and (not plugin_agy) and (not live_records)
    out = {
        "ok": ok,
        "agy_guards": guards,
        "plugin_agy": plugin_agy,
        "live_run_records": live_records,
    }
    print(json.dumps(out, indent=2))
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


def cmd_not_implemented(_args):
    print('{"error":"not implemented"}')
    return 2


def build_parser():
    parser = argparse.ArgumentParser(prog="agyctl.py")
    sub = parser.add_subparsers(dest="command", required=True)

    p_procs = sub.add_parser("procs")
    p_procs.set_defaults(func=cmd_procs)

    p_pre = sub.add_parser("preflight")
    p_pre.set_defaults(func=cmd_preflight)

    p_status = sub.add_parser("status")
    p_status.add_argument("run_id")
    p_status.set_defaults(func=cmd_status)

    p_cancel = sub.add_parser("cancel")
    p_cancel.add_argument("run_id", nargs="?")
    p_cancel.add_argument("--all-plugin-runs", action="store_true")
    p_cancel.set_defaults(func=cmd_cancel)

    p_reap = sub.add_parser("reap")
    p_reap.set_defaults(func=cmd_reap)

    for name in ("lock-config", "check-lock", "unlock-instructions"):
        p_stub = sub.add_parser(name)
        p_stub.add_argument("project_dir")
        p_stub.set_defaults(func=cmd_not_implemented)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
