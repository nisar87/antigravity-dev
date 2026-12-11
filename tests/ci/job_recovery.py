#!/usr/bin/env python3
"""CI Job (f): interrupted install resume, delete guard -> doctor -> repair, 2nd project ensure, dispatch gate."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

try:
    import winreg
except ImportError:
    winreg = None

CI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(CI_DIR, "..", ".."))
SHIMS_DIR = os.path.join(CI_DIR, "shims")
if CI_DIR not in sys.path:
    sys.path.insert(0, CI_DIR)

from common import (  # noqa: E402
    is_disposable_ci_runner,
    redact_text,
    require_fake_registry_or_ci,
    write_evidence,
)

HKCU_SUBKEY = r"Environment"
MANAGED_KEYS = (
    "AGY_BIN",
    "AGY_MCP_MODEL",
    "AGENT_MCP_QUOTA_CHECK_TIMEOUT",
    "MCP_TIMEOUT",
    "AGY_MCP_FATAL_PATTERNS",
    "AGY_GUARD_FORCE_JSON",
)


def snapshot_real_hkcu():
    if winreg is None or not is_disposable_ci_runner():
        return {}
    saved = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_SUBKEY, 0, winreg.KEY_READ) as kh:
        for k in MANAGED_KEYS:
            try:
                val, rtype = winreg.QueryValueEx(kh, k)
                saved[k] = (True, val, rtype)
            except FileNotFoundError:
                saved[k] = (False, None, None)
    return saved


def restore_real_hkcu(saved):
    if winreg is None or not saved:
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_SUBKEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ) as kh:
        for k, (present, val, rtype) in saved.items():
            if present:
                winreg.SetValueEx(kh, k, 0, rtype, val)
            else:
                try:
                    winreg.DeleteValue(kh, k)
                except FileNotFoundError:
                    pass


def kill_proc_tree(pid):
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="CI Job (f): recovery, repair, 2nd project ensure, dispatch gate.")
    parser.add_argument("--tag", default="v0.11.0-rc1")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "recovery"))
    parser.add_argument("--fake-registry", action="store_true")
    args = parser.parse_args(argv)

    if not require_fake_registry_or_ci(args.fake_registry):
        return 2

    saved_hkcu = snapshot_real_hkcu() if not args.fake_registry else {}
    tmp = tempfile.mkdtemp(prefix="ci-recovery-")
    try:
        dist_dir = os.path.join(tmp, "dist")
        make_rel = os.path.join(REPO_ROOT, "tools", "make_release.py")
        p_rel = subprocess.run(
            [sys.executable, "-B", make_rel, "--tag", args.tag, "--output-dir", dist_dir],
            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
        )
        if p_rel.returncode != 0:
            write_evidence(args.evidence_dir, "recovery", {"ok": False, "error": p_rel.stderr or p_rel.stdout})
            return 1
        dist_zip = os.path.join(dist_dir, f"antigravity-dev-{args.tag}.zip")
        dist_ps1 = os.path.join(dist_dir, "install.ps1")

        iso_home = os.path.join(tmp, "home")
        iso_appdata = os.path.join(iso_home, "AppData", "Roaming")
        iso_local = os.path.join(iso_home, "AppData", "Local")
        iso_cfg = os.path.join(iso_home, ".claude")
        iso_data = os.path.join(iso_home, ".antigravity-dev")
        shim_logs = os.path.join(tmp, "shim-logs")
        shim_state = os.path.join(tmp, "shim-state")
        winget_bin = os.path.join(tmp, "winget-bin")
        for d in (iso_home, iso_appdata, iso_local, iso_cfg, iso_data, shim_logs, shim_state, winget_bin):
            os.makedirs(d, exist_ok=True)

        env = os.environ.copy()
        for k in list(env.keys()):
            if k == "CLAUDECODE" or k.startswith(("AGY_", "AGYCTL_", "AGYINST_", "MCP_", "CLAUDE", "AGENT_MCP_")):
                env.pop(k, None)
        env["PATH"] = SHIMS_DIR + os.pathsep + winget_bin + os.pathsep + env.get("PATH", "")
        env["AGY_CI_PYTHON"] = sys.executable
        env["AGY_CI_SHIM_LOG_DIR"] = shim_logs
        env["AGY_CI_SHIM_STATE_DIR"] = shim_state
        env["AGY_CI_WINGET_BIN_DIR"] = winget_bin
        env["USERPROFILE"] = iso_home
        env["APPDATA"] = iso_appdata
        env["LOCALAPPDATA"] = iso_local
        env["CLAUDE_CONFIG_DIR"] = iso_cfg

        use_fake_reg = bool(args.fake_registry)
        if use_fake_reg:
            reg_file = os.path.join(tmp, "fake-reg.json")
            with open(reg_file, "w", encoding="utf-8") as fh:
                json.dump({"hkcu": {}, "hklm": {}}, fh)
            env["AGYCTL_TEST"] = "1"
            env["AGYCTL_FAKE_REG_JSON"] = reg_file
            env["AGYCTL_PROCS_JSON"] = "[]"

        # 1. Interrupted install (kill mid-run after journal shows an in_progress step), then rerun completes
        journal_path = os.path.join(iso_data, "install", "journal.json")
        install_cmd = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", dist_ps1,
            "-ArchivePath", dist_zip,
            "-Tag", args.tag,
            "-InstallDir", iso_data,
            "-Yes",
        ]
        slow_env = dict(env, AGY_CI_SHIM_DELAY_MS="3500")
        proc = subprocess.Popen(
            install_cmd, env=slow_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        saw_in_progress = False
        killed_mid_run = False
        deadline = time.monotonic() + 60.0
        try:
            while time.monotonic() < deadline:
                if os.path.isfile(journal_path):
                    try:
                        j_mid = json.load(open(journal_path, "r", encoding="utf-8"))
                        if j_mid.get("state") == "in_progress" and any(
                            s.get("status") == "in_progress" for s in (j_mid.get("steps") or [])
                        ):
                            saw_in_progress = True
                            kill_proc_tree(proc.pid)
                            killed_mid_run = True
                            break
                    except Exception:
                        pass
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
        finally:
            if proc.poll() is None:
                kill_proc_tree(proc.pid)
            proc.communicate(timeout=15)

        j_after_kill = json.load(open(journal_path, "r", encoding="utf-8")) if os.path.isfile(journal_path) else {}
        j_after_kill_copy = os.path.join(tmp, "journal-after-kill.json")
        if os.path.isfile(journal_path):
            shutil.copyfile(journal_path, j_after_kill_copy)
        interrupted_state_ok = saw_in_progress and killed_mid_run and j_after_kill.get("state") == "in_progress"

        p_rerun = subprocess.run(
            install_cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        j_after_rerun = json.load(open(journal_path, "r", encoding="utf-8")) if os.path.isfile(journal_path) else {}
        rerun_ok = p_rerun.returncode == 0 and j_after_rerun.get("state") == "completed"

        # Resolve installed plugin agyctl.py (same copy used by hooks and launcher)
        ip_path = os.path.join(iso_cfg, "plugins", "installed_plugins.json")
        ip_json = json.load(open(ip_path, "r", encoding="utf-8")) if os.path.isfile(ip_path) else {}
        plug_ent = ((ip_json.get("plugins") or {}).get("antigravity-dev@antigravity-dev") or [{}])[0]
        agyctl_bin = os.path.join(plug_ent.get("installPath") or "", "tools", "agyctl.py")
        if not os.path.isfile(agyctl_bin):
            agyctl_bin = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools", "agyctl.py")
        launcher_cmd = os.path.join(iso_data, "bin", "antigravity-dev.cmd")

        # 2. Delete guard -> doctor reports it -> repair restores -> doctor healthy
        guard_path = os.path.join(iso_data, "bin", "agy-guard.exe")
        os.unlink(guard_path)

        p_doc1 = subprocess.run(
            ["cmd.exe", "/c", launcher_cmd, "doctor", "--json", "--data-dir", iso_data],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        doc1 = json.loads(p_doc1.stdout) if p_doc1.stdout.strip().startswith("{") else {}
        doctor_detected_missing = (p_doc1.returncode != 0) and not (doc1.get("checks") or {}).get("guard", {}).get("installed", True)

        p_rep = subprocess.run(
            ["cmd.exe", "/c", launcher_cmd, "repair", "--yes", "--json", "--data-dir", iso_data],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
        )
        p_doc2 = subprocess.run(
            ["cmd.exe", "/c", launcher_cmd, "doctor", "--json", "--data-dir", iso_data],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        doc2 = json.loads(p_doc2.stdout) if p_doc2.stdout.strip().startswith("{") else {}
        repair_restored_ok = p_rep.returncode == 0 and os.path.isfile(guard_path) and p_doc2.returncode == 0 and bool(doc2.get("ok"))

        # 3. Second project needs no setup (ensure actions == ['none'])
        settings_path = os.path.join(iso_cfg, "settings.json")
        s_env = (json.load(open(settings_path, "r", encoding="utf-8")).get("env") or {})
        sess_env = dict(env)
        for k, v in s_env.items():
            sess_env[str(k)] = str(v)

        proj2 = os.path.join(tmp, "second-project")
        os.makedirs(proj2, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=proj2, check=False)

        time.sleep(0.05)
        subprocess.run(
            [sys.executable, "-B", agyctl_bin, "hook-session-start", "--data-dir", iso_data],
            input=json.dumps({"cwd": proj2, "source": "startup"}),
            env=sess_env, capture_output=True, text=True, timeout=30, check=False,
        )
        p_ens = subprocess.run(
            [sys.executable, "-B", agyctl_bin, "ensure", "--data-dir", iso_data],
            cwd=proj2, env=sess_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        ens_json = json.loads(p_ens.stdout) if p_ens.stdout.strip().startswith("{") else {}
        second_project_ok = p_ens.returncode == 0 and ens_json.get("actions") == ["none"]

        # 4. Dispatch gate: hook-pre-dispatch denies with raw agy.exe AGY_BIN and allows with the guard
        payload = json.dumps({
            "hook_event_name": "PreToolUse",
            "tool_name": "mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy",
            "tool_input": {"model": "gemini-4-hydrogen-medium", "prompt": "ci test", "cwd": proj2},
        })
        deny_env = dict(sess_env, AGY_BIN=r"C:\raw\agy.exe")
        p_deny = subprocess.run(
            [sys.executable, "-B", agyctl_bin, "hook-pre-dispatch", "--data-dir", iso_data],
            input=payload, env=deny_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        deny_json = json.loads(p_deny.stdout) if p_deny.stdout.strip().startswith("{") else {}
        deny_ok = (
            p_deny.returncode == 2
            and (deny_json.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"
        )

        p_allow = subprocess.run(
            [sys.executable, "-B", agyctl_bin, "hook-pre-dispatch", "--data-dir", iso_data],
            input=payload, env=sess_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        allow_json = json.loads(p_allow.stdout) if p_allow.stdout.strip().startswith("{") else {}
        allow_ok = p_allow.returncode == 0 and allow_json.get("decision") == "allow"

        ok = (
            interrupted_state_ok
            and rerun_ok
            and doctor_detected_missing
            and repair_restored_ok
            and second_project_ok
            and deny_ok
            and allow_ok
        )
        summary = {
            "ok": ok,
            "job": "recovery",
            "saw_in_progress": saw_in_progress,
            "killed_mid_run": killed_mid_run,
            "journal_state_after_kill": j_after_kill.get("state"),
            "interrupted_state_ok": interrupted_state_ok,
            "rerun_completed_ok": rerun_ok,
            "doctor_detected_missing_guard": doctor_detected_missing,
            "repair_restored_guard": repair_restored_ok,
            "second_project_ensure_actions": ens_json.get("actions"),
            "second_project_ok": second_project_ok,
            "pre_dispatch_deny_raw_agy": deny_ok,
            "pre_dispatch_allow_guard": allow_ok,
            "used_fake_registry": use_fake_reg,
        }
        if not ok:
            summary["first_run_rc"] = proc.returncode
            summary["rerun_out"] = redact_text((p_rerun.stdout + p_rerun.stderr)[-800:])
            summary["repair_out"] = redact_text((p_rep.stdout + p_rep.stderr)[-600:])
            summary["ensure_out"] = redact_text((p_ens.stdout + p_ens.stderr)[-500:])
            summary["deny_out"] = redact_text(p_deny.stdout[-500:])
            summary["allow_out"] = redact_text(p_allow.stdout[-500:])

        write_evidence(
            args.evidence_dir,
            "recovery",
            summary,
            copy_files={
                "journal-after-kill.json": j_after_kill_copy,
                "journal-after-rerun.json": journal_path,
            },
            markdown_lines=[
                "### CI Job: `recovery`",
                f"- **Status**: `{'PASS' if ok else 'FAIL'}`",
                f"- **Interrupted install -> rerun**: `interrupted={interrupted_state_ok}`, `rerun={rerun_ok}`",
                f"- **Delete guard -> doctor -> repair**: `detected={doctor_detected_missing}`, `repaired={repair_restored_ok}`",
                f"- **Second project `ensure`**: `actions={ens_json.get('actions')}`",
                f"- **Dispatch gate (`hook-pre-dispatch`)**: `deny_raw_agy={deny_ok}`, `allow_guard={allow_ok}`",
            ],
        )
        print(json.dumps(summary, indent=2))
        return 0 if ok else 1
    finally:
        restore_real_hkcu(saved_hkcu)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
