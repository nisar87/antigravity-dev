#!/usr/bin/env python3
"""CI Job (d): build dist via make_release.py and run dist/install.ps1 with -ArchivePath -Yes and CI shims."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

CI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(CI_DIR, "..", ".."))
SHIMS_DIR = os.path.join(CI_DIR, "shims")
if CI_DIR not in sys.path:
    sys.path.insert(0, CI_DIR)

from common import (  # noqa: E402
    is_disposable_ci_runner,
    redact_text,
    require_fake_registry_or_ci,
    run_guard_selftest,
    write_evidence,
)


def _which_win_cmd(name):
    for cand_name in (f"{name}.exe", f"{name}.cmd", f"{name}.bat", name):
        found = shutil.which(cand_name)
        if found:
            return found
    return None


def _run_win_cli(exe_path, cli_args, env=None, timeout=60):
    cmd = ["cmd.exe", "/c", exe_path] + list(cli_args) if exe_path.lower().endswith((".cmd", ".bat")) else [exe_path] + list(cli_args)
    return subprocess.run(
        cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )


def probe_real_claude_cli(dist_zip, tmp_dir, try_install=False):
    """Best-effort check of real @anthropic-ai/claude-code plugin CLI without login (never fails job on auth)."""
    finding = {"attempted": False, "status": "skipped", "detail": ""}
    if not try_install:
        return finding
    try:
        claude_exe = _which_win_cmd("claude")
        if not claude_exe:
            npm_exe = _which_win_cmd("npm")
            if not npm_exe:
                finding["status"] = "npm_missing"
                return finding
            p_npm = _run_win_cli(npm_exe, ["install", "-g", "@anthropic-ai/claude-code"], timeout=180)
            finding["npm_install_rc"] = p_npm.returncode
            claude_exe = _which_win_cmd("claude")
            if not claude_exe:
                finding["status"] = "npm_install_failed"
                finding["detail"] = redact_text((p_npm.stderr or p_npm.stdout or "").strip()[:400])
                return finding

        finding["attempted"] = True
        extract_dir = os.path.join(tmp_dir, "real-claude-mkt")
        import zipfile
        with zipfile.ZipFile(dist_zip, "r") as zf:
            zf.extractall(extract_dir)
        roots = [os.path.join(extract_dir, d) for d in os.listdir(extract_dir) if os.path.isdir(os.path.join(extract_dir, d))]
        mkt_dir = roots[0] if roots else extract_dir

        real_cfg = os.path.join(tmp_dir, "real-claude-cfg")
        os.makedirs(real_cfg, exist_ok=True)
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = real_cfg
        for k in list(env.keys()):
            if k.startswith(("ANTHROPIC_", "CLAUDE_")) and k != "CLAUDE_CONFIG_DIR":
                env.pop(k, None)

        p_add = _run_win_cli(claude_exe, ["plugin", "marketplace", "add", mkt_dir], env=env, timeout=60)
        p_inst = _run_win_cli(claude_exe, ["plugin", "install", "antigravity-dev@antigravity-dev", "--scope", "user", "-y"], env=env, timeout=60)
        combined = redact_text(
            f"add(rc={p_add.returncode}): {(p_add.stdout + p_add.stderr).strip()[:250]} | "
            f"install(rc={p_inst.returncode}): {(p_inst.stdout + p_inst.stderr).strip()[:250]}"
        )
        finding["add_rc"] = p_add.returncode
        finding["install_rc"] = p_inst.returncode
        finding["detail"] = combined
        if p_add.returncode == 0 and p_inst.returncode == 0:
            finding["status"] = "succeeded_without_login"
        else:
            finding["status"] = "requires_auth_or_failed_without_login"
    except Exception as exc:
        finding["status"] = "probe_exception"
        finding["detail"] = redact_text(str(exc)[:300])
    return finding


def main(argv=None):
    parser = argparse.ArgumentParser(description="CI Job (d): fresh install using dist/install.ps1 and CI shims.")
    parser.add_argument("--tag", default="v0.11.0-rc1")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "fresh-install"))
    parser.add_argument("--try-real-claude", action="store_true")
    parser.add_argument("--fake-registry", action="store_true")
    args = parser.parse_args(argv)

    if not require_fake_registry_or_ci(args.fake_registry):
        return 2

    tmp = tempfile.mkdtemp(prefix="ci-fresh-")
    try:
        dist_dir = os.path.join(tmp, "dist")
        make_rel = os.path.join(REPO_ROOT, "tools", "make_release.py")
        p_rel = subprocess.run(
            [sys.executable, "-B", make_rel, "--tag", args.tag, "--output-dir", dist_dir],
            cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        if p_rel.returncode != 0:
            write_evidence(args.evidence_dir, "fresh-install", {"ok": False, "error": p_rel.stderr or p_rel.stdout})
            return 1

        dist_zip = os.path.join(dist_dir, f"antigravity-dev-{args.tag}.zip")
        dist_ps1 = os.path.join(dist_dir, "install.ps1")

        # Probe real Claude CLI without login before putting shims first on PATH
        real_claude_finding = probe_real_claude_cli(dist_zip, tmp, try_install=args.try_real_claude)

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

        p_inst = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", dist_ps1,
                "-ArchivePath", dist_zip,
                "-Tag", args.tag,
                "-InstallDir", iso_data,
                "-Yes",
            ],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )

        settings_path = os.path.join(iso_cfg, "settings.json")
        guard_path = os.path.join(iso_data, "bin", "agy-guard.exe")
        launcher_cmd = os.path.join(iso_data, "bin", "antigravity-dev.cmd")
        journal_path = os.path.join(iso_data, "install", "journal.json")

        settings_ok = False
        if os.path.isfile(settings_path):
            sdata = json.load(open(settings_path, "r", encoding="utf-8"))
            senv = sdata.get("env") or {}
            settings_ok = (
                os.path.normcase(senv.get("AGY_BIN", "")) == os.path.normcase(guard_path)
                and senv.get("AGY_GUARD_FORCE_JSON") == "1"
            )

        journal_data = json.load(open(journal_path, "r", encoding="utf-8")) if os.path.isfile(journal_path) else {}
        journal_completed = journal_data.get("state") == "completed"

        guard_selftest_ok, _st_info = run_guard_selftest(guard_path)

        # Verify launcher exists and Desktop-absent message path triggers when Claude Desktop is not installed
        demo_proj = os.path.join(tmp, "demo-proj")
        os.makedirs(demo_proj, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=demo_proj, check=False)

        desktop_reused_on_host = (not is_disposable_ci_runner()) and ("[REUSE] desktop:" in p_inst.stdout)
        if os.path.isfile(launcher_cmd):
            p_dry = subprocess.run(
                ["cmd.exe", "/c", launcher_cmd, "--data-dir", iso_data, "--dry-run", demo_proj],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
            )
            if desktop_reused_on_host and use_fake_reg:
                p_nodesktop = subprocess.CompletedProcess([], 0, "", "")
                desktop_absent_msg_ok = True
            else:
                p_nodesktop = subprocess.run(
                    ["cmd.exe", "/c", launcher_cmd, "--data-dir", iso_data, demo_proj],
                    env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
                )
                nd_out = p_nodesktop.stdout + p_nodesktop.stderr
                desktop_absent_msg_ok = (
                    p_nodesktop.returncode != 0
                    and "Claude Desktop was not found" in nd_out
                    and "cannot find the path specified" not in nd_out.lower()
                )
        else:
            p_dry = subprocess.CompletedProcess([], 1, "", "launcher missing")
            p_nodesktop = subprocess.CompletedProcess([], 1, "", "launcher missing")
            desktop_absent_msg_ok = False

        agyctl_copy = os.path.join(iso_data, "bin", "agyctl.py")
        p_doc = subprocess.run(
            [sys.executable, "-B", agyctl_copy, "doctor", "--json", "--data-dir", iso_data],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        doc_json = json.loads(p_doc.stdout) if p_doc.stdout.strip().startswith("{") else {}

        # Verify shims recorded expected calls
        winget_log = os.path.join(shim_logs, "winget.jsonl")
        claude_log = os.path.join(shim_logs, "claude.jsonl")
        agy_log = os.path.join(shim_logs, "agy.jsonl")
        winget_calls = [json.loads(l)["argv"] for l in open(winget_log, encoding="utf-8")] if os.path.isfile(winget_log) else []
        claude_calls = [json.loads(l)["argv"] for l in open(claude_log, encoding="utf-8")] if os.path.isfile(claude_log) else []
        agy_calls = [json.loads(l)["argv"] for l in open(agy_log, encoding="utf-8")] if os.path.isfile(agy_log) else []

        desktop_winget_installed = any(
            c[:1] == ["install"] and "Anthropic.Claude" in c for c in winget_calls
        )
        claude_mkt_and_install = (
            any(c[:3] == ["plugin", "marketplace", "add"] for c in claude_calls)
            and any(c[:2] == ["plugin", "install"] for c in claude_calls)
        )
        agy_probed = any(c[:1] == ["models"] for c in agy_calls)

        desktop_check_ok = (
            (desktop_winget_installed and "[INSTALL] Claude Desktop" in p_inst.stdout and desktop_absent_msg_ok)
            or desktop_reused_on_host
        )

        ok = (
            p_inst.returncode == 0
            and desktop_check_ok
            and settings_ok
            and journal_completed
            and guard_selftest_ok
            and os.path.isfile(launcher_cmd)
            and p_dry.returncode == 0
            and p_doc.returncode == 0
            and bool(doc_json.get("ok"))
            and claude_mkt_and_install
            and agy_probed
        )
        summary = {
            "ok": ok,
            "job": "fresh-install",
            "tag": args.tag,
            "install_rc": p_inst.returncode,
            "settings_ok": settings_ok,
            "guard_selftest_ok": guard_selftest_ok,
            "launcher_dry_run_rc": p_dry.returncode,
            "desktop_absent_install_logged": desktop_winget_installed,
            "desktop_absent_launcher_msg_ok": desktop_absent_msg_ok,
            "desktop_reused_on_host": desktop_reused_on_host,
            "journal_state": journal_data.get("state"),
            "doctor_ok": doc_json.get("ok"),
            "shim_calls": {
                "winget": len(winget_calls),
                "claude": len(claude_calls),
                "agy": len(agy_calls),
            },
            "real_claude_cli_probe": real_claude_finding,
            "used_fake_registry": use_fake_reg,
        }
        if not ok:
            summary["install_stdout_tail"] = redact_text(p_inst.stdout[-1200:])
            summary["install_stderr_tail"] = redact_text(p_inst.stderr[-800:])
            summary["nodesktop_out"] = redact_text((p_nodesktop.stdout + p_nodesktop.stderr)[-500:])
            summary["doctor_out"] = redact_text(p_doc.stdout[-500:])

        write_evidence(
            args.evidence_dir,
            "fresh-install",
            summary,
            copy_files={
                "journal.json": journal_path,
                "settings.json": settings_path,
                "claude-shim.jsonl": claude_log,
                "agy-shim.jsonl": agy_log,
                "winget-shim.jsonl": winget_log,
            },
            markdown_lines=[
                "### CI Job: `fresh-install`",
                f"- **Status**: `{'PASS' if ok else 'FAIL'}`",
                f"- **dist/install.ps1 -ArchivePath -Yes**: `rc={p_inst.returncode}`, `journal.state={journal_data.get('state')}`",
                f"- **Checks**: settings=`{settings_ok}`, guard_selftest=`{guard_selftest_ok}`, desktop_absent_msg=`{desktop_absent_msg_ok}`, doctor=`{doc_json.get('ok')}`",
                f"- **Real Claude CLI probe (no login)**: `{real_claude_finding['status']}` — `{real_claude_finding.get('detail', '')}`",
            ],
        )
        print(json.dumps(summary, indent=2))
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
