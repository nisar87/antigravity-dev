#!/usr/bin/env python3
"""CI Job (e): install 0.9.0 (caf6a80), upgrade in place to RC, verify preservation + HKCU repair, rollback via uninstall --restore."""

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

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
    redact_text,
    require_fake_registry_or_ci,
    run_guard_selftest,
    write_evidence,
)

HKCU_SUBKEY = r"Environment"
MANAGED_HKCU_KEYS = (
    "AGY_BIN",
    "AGY_MCP_MODEL",
    "AGENT_MCP_QUOTA_CHECK_TIMEOUT",
    "MCP_TIMEOUT",
    "AGY_MCP_FATAL_PATTERNS",
    "AGY_GUARD_FORCE_JSON",
)


class RegistryScope:
    """Manage either real disposable CI HKCU registry or fake-reg JSON for local checks."""

    def __init__(self, fake_path=None):
        self.fake_path = fake_path
        self.saved_real = {}

    def read(self, name):
        if self.fake_path:
            data = json.load(open(self.fake_path, "r", encoding="utf-8"))
            ent = (data.get("hkcu") or {}).get(name)
            return ent.get("value") if isinstance(ent, dict) else None
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_SUBKEY, 0, winreg.KEY_READ) as kh:
            try:
                val, _rtype = winreg.QueryValueEx(kh, name)
                return str(val)
            except FileNotFoundError:
                return None

    def snapshot(self, names):
        if self.fake_path:
            return
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_SUBKEY, 0, winreg.KEY_READ) as kh:
            for n in names:
                try:
                    val, rtype = winreg.QueryValueEx(kh, n)
                    self.saved_real[n] = (True, val, rtype)
                except FileNotFoundError:
                    self.saved_real[n] = (False, None, None)

    def write(self, name, value):
        if self.fake_path:
            data = json.load(open(self.fake_path, "r", encoding="utf-8"))
            data.setdefault("hkcu", {})[name] = {"value": str(value), "type": "REG_SZ"}
            with open(self.fake_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(data, fh, indent=2)
            return
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_SUBKEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ) as kh:
            winreg.SetValueEx(kh, name, 0, winreg.REG_SZ, str(value))

    def restore_saved(self):
        if self.fake_path or not self.saved_real:
            return
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HKCU_SUBKEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ) as kh:
            for n, (present, val, rtype) in self.saved_real.items():
                if present:
                    winreg.SetValueEx(kh, n, 0, rtype, val)
                else:
                    try:
                        winreg.DeleteValue(kh, n)
                    except FileNotFoundError:
                        pass


def extract_commit_tree(commit_sha, dest_dir):
    tar_bytes = subprocess.check_output(["git", "archive", "--format=tar", commit_sha], cwd=REPO_ROOT)
    os.makedirs(dest_dir, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        tf.extractall(dest_dir)


def main(argv=None):
    parser = argparse.ArgumentParser(description="CI Job (e): 0.9.0 -> RC upgrade & uninstall --restore verification.")
    parser.add_argument("--tag", default="v0.11.0-rc1")
    parser.add_argument("--baseline-commit", default="caf6a80")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "upgrade"))
    parser.add_argument("--fake-registry", action="store_true")
    args = parser.parse_args(argv)

    if not require_fake_registry_or_ci(args.fake_registry):
        return 2

    tmp = tempfile.mkdtemp(prefix="ci-upgrade-")
    reg_scope = None
    try:
        fake_reg_file = None
        if args.fake_registry:
            fake_reg_file = os.path.join(tmp, "fake-reg.json")
            with open(fake_reg_file, "w", encoding="utf-8") as fh:
                json.dump({"hkcu": {}, "hklm": {}}, fh)
        reg_scope = RegistryScope(fake_path=fake_reg_file)
        reg_scope.snapshot(MANAGED_HKCU_KEYS + ("CI_UNRELATED_VAR",))

        dist_dir = os.path.join(tmp, "dist")
        make_rel = os.path.join(REPO_ROOT, "tools", "make_release.py")
        p_rel = subprocess.run(
            [sys.executable, "-B", make_rel, "--tag", args.tag, "--output-dir", dist_dir],
            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
        )
        if p_rel.returncode != 0:
            write_evidence(args.evidence_dir, "upgrade", {"ok": False, "error": p_rel.stderr or p_rel.stdout})
            return 1
        dist_zip = os.path.join(dist_dir, f"antigravity-dev-{args.tag}.zip")
        dist_ps1 = os.path.join(dist_dir, "install.ps1")

        repo_090 = os.path.join(tmp, "repo-090")
        extract_commit_tree(args.baseline_commit, repo_090)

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
        if fake_reg_file:
            env["AGYCTL_TEST"] = "1"
            env["AGYCTL_FAKE_REG_JSON"] = fake_reg_file
            env["AGYCTL_PROCS_JSON"] = "[]"

        # Seed unrelated settings, permissions, another plugin, dummy auth file, and conflicting HKCU AGY_BIN
        plugins_dir = os.path.join(iso_cfg, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)
        with open(os.path.join(plugins_dir, "known_marketplaces.json"), "w", encoding="utf-8") as fh:
            json.dump({"other-mkt": {"source": {"source": "github", "repo": "other/repo"}}}, fh, indent=2)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "version": 2,
                "plugins": {"other-plugin@other-mkt": [{"scope": "user", "version": "2.1.0"}]},
            }, fh, indent=2)

        settings_path = os.path.join(iso_cfg, "settings.json")
        seed_settings = {
            "theme": "dark",
            "permissions": {"allow": ["Read", "Bash(git status*)"], "deny": ["Write(.env)"]},
            "enabledPlugins": {"other-plugin@other-mkt": True},
            "customNested": {"keep": [1, 2, 3]},
            "env": {"USER_NON_MANAGED": "keep-user-env"},
        }
        with open(settings_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(seed_settings, indent=4) + "\n")

        auth_file = os.path.join(iso_cfg, ".credentials.json")
        auth_bytes = b'{"simulated_dummy_auth":"never-touched"}\n'
        with open(auth_file, "wb") as fh:
            fh.write(auth_bytes)

        conflict_agy = r"C:\raw\agy.exe"
        reg_scope.write("AGY_BIN", conflict_agy)
        reg_scope.write("CI_UNRELATED_VAR", "keep-hkcu-value")

        # Install 0.9.0 from caf6a80 tree
        claude_cmd = os.path.join(SHIMS_DIR, "claude.cmd")
        for sub_args in (
            ["plugin", "marketplace", "add", "artcar12/agent-delegation-mcp"],
            ["plugin", "marketplace", "add", repo_090],
            ["plugin", "install", "antigravity-dev@antigravity-dev", "--scope", "user", "-y"],
        ):
            p_c = subprocess.run(
                ["cmd.exe", "/c", claude_cmd] + sub_args,
                env=env, capture_output=True, text=True, check=False,
            )
            if p_c.returncode != 0:
                raise RuntimeError(f"0.9.0 claude {sub_args} failed: {p_c.stderr or p_c.stdout}")

        agyctl_090 = os.path.join(repo_090, "plugins", "antigravity-dev", "tools", "agyctl.py")
        p_090 = subprocess.run(
            [sys.executable, "-B", agyctl_090, "setup", "--data-dir", iso_data],
            env=env, capture_output=True, text=True, check=False,
        )
        if p_090.returncode != 0:
            raise RuntimeError(f"0.9.0 setup failed: {p_090.stdout}\n{p_090.stderr}")

        # Re-format settings.json with 4-space indentation to prove exact byte-for-byte rollback
        s_090 = json.load(open(settings_path, "r", encoding="utf-8"))
        with open(settings_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(s_090, indent=4) + "\n")
        pre_upgrade_settings_bytes = open(settings_path, "rb").read()
        cache_090 = os.path.join(plugins_dir, "cache", "antigravity-dev", "antigravity-dev", "0.9.0")

        # Upgrade in place via dist/install.ps1 -ArchivePath -Yes
        p_up = subprocess.run(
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

        guard_path = os.path.join(iso_data, "bin", "agy-guard.exe")
        journal_path = os.path.join(iso_data, "install", "journal.json")
        jdata = json.load(open(journal_path, "r", encoding="utf-8")) if os.path.isfile(journal_path) else {}
        s_after_up = json.load(open(settings_path, "r", encoding="utf-8"))
        ip_after_up = json.load(open(os.path.join(plugins_dir, "installed_plugins.json"), "r", encoding="utf-8"))
        km_after_up = json.load(open(os.path.join(plugins_dir, "known_marketplaces.json"), "r", encoding="utf-8"))

        hkcu_after_up = reg_scope.read("AGY_BIN")
        hkcu_unrelated_up = reg_scope.read("CI_UNRELATED_VAR")
        hkcu_backup_prev = ((jdata.get("hkcu_env_backup") or {}).get("AGY_BIN") or {}).get("previous")

        guard_valid, _st_info = run_guard_selftest(guard_path)

        upgrade_ok = (
            p_up.returncode == 0
            and "[UPGRADE]" in p_up.stdout
            and jdata.get("mode") == "upgrade"
            and jdata.get("state") == "completed"
            and s_after_up.get("theme") == "dark"
            and s_after_up.get("permissions") == seed_settings["permissions"]
            and s_after_up.get("enabledPlugins") == seed_settings["enabledPlugins"]
            and s_after_up.get("customNested") == seed_settings["customNested"]
            and s_after_up["env"].get("USER_NON_MANAGED") == "keep-user-env"
            and s_after_up["env"].get("AGY_GUARD_FORCE_JSON") == "1"
            and os.path.normcase(s_after_up["env"].get("AGY_BIN", "")) == os.path.normcase(guard_path)
            and "other-plugin@other-mkt" in (ip_after_up.get("plugins") or {})
            and "other-mkt" in km_after_up
            and guard_valid
            and os.path.normcase(hkcu_after_up or "") == os.path.normcase(guard_path)
            and hkcu_backup_prev == conflict_agy
            and hkcu_unrelated_up == "keep-hkcu-value"
            and open(auth_file, "rb").read() == auth_bytes
        )

        # Delete 0.9.0 cache folder before rollback to verify reinstall-when-cache-gone
        if os.path.isdir(cache_090):
            shutil.rmtree(cache_090)

        launcher_cmd = os.path.join(iso_data, "bin", "antigravity-dev.cmd")
        if os.path.isfile(launcher_cmd):
            p_rb = subprocess.run(
                ["cmd.exe", "/c", launcher_cmd, "uninstall", "--restore"],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
            )
        else:
            p_rb = subprocess.CompletedProcess([], 1, "", f"launcher missing: {launcher_cmd}")
        rb_json = json.loads(p_rb.stdout) if p_rb.stdout.strip().startswith("{") else {}

        post_restore_settings_bytes = open(settings_path, "rb").read() if os.path.isfile(settings_path) else b""
        hkcu_after_rb = reg_scope.read("AGY_BIN")
        hkcu_unrelated_rb = reg_scope.read("CI_UNRELATED_VAR")
        ip_after_rb = json.load(open(os.path.join(plugins_dir, "installed_plugins.json"), "r", encoding="utf-8"))

        rollback_ok = (
            p_rb.returncode == 0
            and bool(rb_json.get("restore"))
            and post_restore_settings_bytes == pre_upgrade_settings_bytes
            and hkcu_after_rb == conflict_agy
            and hkcu_unrelated_rb == "keep-hkcu-value"
            and (rb_json.get("previous_version_restored") or {}).get("method") == "reinstalled_via_claude"
            and "antigravity-dev@antigravity-dev" in (ip_after_rb.get("plugins") or {})
            and os.path.isdir(cache_090)
            and open(auth_file, "rb").read() == auth_bytes
        )

        ok = upgrade_ok and rollback_ok
        summary = {
            "ok": ok,
            "job": "upgrade",
            "baseline_commit": args.baseline_commit,
            "tag": args.tag,
            "upgrade_ok": upgrade_ok,
            "rollback_ok": rollback_ok,
            "settings_byte_for_byte_restored": post_restore_settings_bytes == pre_upgrade_settings_bytes,
            "hkcu_repaired_to_guard": os.path.normcase(hkcu_after_up or "") == os.path.normcase(guard_path),
            "hkcu_restored_to_original": hkcu_after_rb == conflict_agy,
            "hkcu_unrelated_preserved": hkcu_unrelated_rb == "keep-hkcu-value",
            "previous_version_restored": rb_json.get("previous_version_restored"),
            "used_fake_registry": bool(fake_reg_file),
        }
        if not ok:
            summary["upgrade_stdout_tail"] = redact_text(p_up.stdout[-1000:])
            summary["rollback_stdout_tail"] = redact_text(p_rb.stdout[-1000:])
            summary["rollback_stderr_tail"] = redact_text(p_rb.stderr[-600:])

        write_evidence(
            args.evidence_dir,
            "upgrade",
            summary,
            copy_files={
                "settings-after-restore.json": settings_path,
                "installed-plugins-after-restore.json": os.path.join(plugins_dir, "installed_plugins.json"),
            },
            markdown_lines=[
                "### CI Job: `upgrade`",
                f"- **Status**: `{'PASS' if ok else 'FAIL'}`",
                f"- **0.9.0 (`{args.baseline_commit}`) -> `{args.tag}`**: `upgrade_ok={upgrade_ok}`, `hkcu_repaired={summary['hkcu_repaired_to_guard']}`",
                f"- **Rollback (`antigravity-dev uninstall --restore`)**: `rollback_ok={rollback_ok}`, `settings_byte_for_byte={summary['settings_byte_for_byte_restored']}`, `hkcu_restored={summary['hkcu_restored_to_original']}`",
            ],
        )
        print(json.dumps(summary, indent=2))
        return 0 if ok else 1
    finally:
        if reg_scope is not None:
            reg_scope.restore_saved()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
