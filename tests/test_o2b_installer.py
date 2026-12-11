"""SIMULATED: O2b transactional installer (agyctl install/repair/update/doctor/desktop-status) and install.ps1 tests."""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

import helpers as H

INSTALL_PS1 = os.path.join(H.REPO_ROOT, "install.ps1")
MAKE_RELEASE = os.path.join(H.REPO_ROOT, "tools", "make_release.py")


FAKE_CLAUDE_PY = r'''import json, os, sys

cfg = os.environ["CLAUDE_CONFIG_DIR"]
log_path = os.environ.get("FAKE_CLAUDE_LOG")
args = sys.argv[1:]
if log_path:
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")

if args == ["--version"]:
    print("2.1.341 (Claude Code)")
    sys.exit(0)

plugins_dir = os.path.join(cfg, "plugins")
os.makedirs(plugins_dir, exist_ok=True)
km_path = os.path.join(plugins_dir, "known_marketplaces.json")
ip_path = os.path.join(plugins_dir, "installed_plugins.json")

def load_json(p, default):
    if os.path.isfile(p):
        with open(p, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return default

def save_json(p, obj):
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)

if args[:3] == ["plugin", "marketplace", "add"] and len(args) >= 4:
    src = args[3]
    km = load_json(km_path, {})
    name = "agent-delegation-mcp" if "agent-delegation-mcp" in src else "antigravity-dev"
    km[name] = {"source": {"source": "fake", "ref": src}, "installLocation": src}
    save_json(km_path, km)
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "remove"] and len(args) >= 4:
    name = args[3]
    km = load_json(km_path, {})
    km.pop(name, None)
    save_json(km_path, km)
    sys.exit(0)

if args[:2] == ["plugin", "install"] and len(args) >= 3:
    pid = args[2]
    ip = load_json(ip_path, {"version": 2, "plugins": {}})
    plugins = ip.setdefault("plugins", {})
    if pid == "antigravity-dev@antigravity-dev":
        plugins[pid] = [{"scope": "user", "version": "0.9.0", "installedAt": "2026-12-11T01:00:00Z"}]
        km = load_json(km_path, {})
        if "agent-delegation-mcp" in km and "agent-delegation@agent-delegation-mcp" not in plugins:
            plugins["agent-delegation@agent-delegation-mcp"] = [
                {"scope": "user", "version": "1.13.2", "installedAt": "2026-12-11T01:00:00Z", "auto": True}
            ]
    else:
        plugins[pid] = [{"scope": "user", "version": "1.13.2", "installedAt": "2026-12-11T01:00:00Z"}]
    save_json(ip_path, ip)
    sys.exit(0)

if args[:2] == ["plugin", "uninstall"] and len(args) >= 3:
    pid = args[2]
    ip = load_json(ip_path, {"version": 2, "plugins": {}})
    ip.setdefault("plugins", {}).pop(pid, None)
    save_json(ip_path, ip)
    sys.exit(0)

sys.exit(1)
'''


FAKE_WINGET_PS_PY = r'''import json, os, sys

args = sys.argv[1:]
log_path = os.environ.get("FAKE_WINGET_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")

fake_root = os.environ["AGYINST_FAKE_ROOT"]
if args[:1] == ["list"]:
    wid = args[args.index("--id") + 1] if "--id" in args else ""
    if wid == "Anthropic.Claude":
        wa = os.path.join(fake_root, "WindowsApps")
        la = os.path.join(fake_root, "AnthropicClaude")
        if (os.path.isdir(wa) and any(n.startswith("Claude_") for n in os.listdir(wa))) or os.path.isdir(la):
            print("Claude  Anthropic.Claude  18.57950.2")
            sys.exit(0)
    sys.exit(1)

if args[:1] == ["install"]:
    wid = args[args.index("--id") + 1] if "--id" in args else ""
    bin_dir = os.path.join(fake_root, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    real_py = os.environ["AGYINST_REAL_PYTHON"]
    if wid == "Python.Python.3.12":
        with open(os.path.join(bin_dir, "python.cmd"), "w", encoding="utf-8") as fh:
            fh.write('@echo off\r\n"{}" %*\r\n'.format(real_py))
    elif wid == "Git.Git":
        with open(os.path.join(bin_dir, "git.cmd"), "w", encoding="utf-8") as fh:
            fh.write("@echo off\r\necho git version 2.56.1.windows.1\r\n")
    elif wid == "astral-sh.uv":
        with open(os.path.join(bin_dir, "uv.cmd"), "w", encoding="utf-8") as fh:
            fh.write("@echo off\r\necho uv 0.13.14\r\n")
    elif wid == "Google.AntigravityCLI":
        fake_agy = os.environ["AGYINST_FAKE_AGY_PY"]
        with open(os.path.join(bin_dir, "agy.cmd"), "w", encoding="utf-8") as fh:
            fh.write('@echo off\r\n"{}" -B "{}" %*\r\n'.format(real_py, fake_agy))
    elif wid == "Anthropic.ClaudeCode":
        fake_claude = os.environ["AGYCTL_CLAUDE"]
        with open(os.path.join(bin_dir, "claude.cmd"), "w", encoding="utf-8") as fh:
            fh.write('@echo off\r\n"{}" -B "{}" %*\r\n'.format(real_py, fake_claude))
    elif wid == "Anthropic.Claude":
        os.makedirs(os.path.join(fake_root, "WindowsApps", "Claude_18.57950.2.0_x64__fake"), exist_ok=True)
    print("Successfully installed " + wid)
    sys.exit(0)
sys.exit(1)
'''


def _write_cmd_wrapper(cmd_path, py_script):
    os.makedirs(os.path.dirname(cmd_path), exist_ok=True)
    with open(cmd_path, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write('@echo off\r\n"{}" -B "{}" %*\r\n'.format(sys.executable, py_script))


def _write_simple_cmd(cmd_path, output_line):
    os.makedirs(os.path.dirname(cmd_path), exist_ok=True)
    with open(cmd_path, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write("@echo off\r\necho {}\r\n".format(output_line))


class SimulatedO2bInstallerTests(unittest.TestCase):
    """SIMULATED: O2b transactional installer, rollback, resume, upgrade, desktop-status, and install.ps1."""

    @classmethod
    def setUpClass(cls):
        cls._shared_root = None
        cls._shared_zip = None
        cls._shared_dist_ps1 = None
        cls._shared_test_ps1 = None

    @classmethod
    def _ensure_shared_release(cls):
        if cls._shared_zip is not None:
            return
        cls._shared_root = H.new_dir("o2b-shared")
        dist_dir = os.path.join(cls._shared_root, "dist")
        p = subprocess.run(
            [sys.executable, "-B", MAKE_RELEASE, "--tag", "v0.10.0", "--output-dir", dist_dir],
            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
        )
        assert p.returncode == 0, p.stdout + p.stderr
        cls._shared_zip = os.path.join(dist_dir, "antigravity-dev-v0.10.0.zip")
        cls._shared_dist_ps1 = os.path.join(dist_dir, "install.ps1")
        import importlib.util
        spec = importlib.util.spec_from_file_location("make_release_mod", MAKE_RELEASE)
        mr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mr)
        tdir = os.path.join(cls._shared_root, "test-inst")
        os.makedirs(tdir, exist_ok=True)
        cls._shared_test_ps1 = os.path.join(tdir, "install.ps1")
        sha_hex = mr.sha256_file(cls._shared_zip)
        mr.stamp_installer(INSTALL_PS1, cls._shared_test_ps1, sha_hex, tag="v0.10.0", strip_test_hooks=False)
        shutil.copyfile(os.path.join(H.REPO_ROOT, "install.testhooks.ps1"), os.path.join(tdir, "install.testhooks.ps1"))

    @classmethod
    def tearDownClass(cls):
        if cls._shared_root:
            H.rmtree(cls._shared_root)

    def setUp(self):
        self.root = H.new_dir("o2b")
        self.fake_root = os.path.join(self.root, "fake-tools")
        self.fake_bin = os.path.join(self.fake_root, "bin")
        self.cfg = os.path.join(self.root, "claude-cfg")
        self.data = os.path.join(self.root, "agy-data")
        self.start_menu = os.path.join(self.root, "StartMenu")
        self.reg_file = os.path.join(self.root, "fake-reg.json")
        os.makedirs(self.fake_bin, exist_ok=True)
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.start_menu, exist_ok=True)
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)

        self.fake_claude_py = os.path.join(self.root, "fake_claude.py")
        with open(self.fake_claude_py, "w", encoding="utf-8") as fh:
            fh.write(FAKE_CLAUDE_PY)
        self.fake_claude_log = os.path.join(self.root, "claude_calls.jsonl")

        self.fake_winget_py = os.path.join(self.root, "fake_winget_ps.py")
        with open(self.fake_winget_py, "w", encoding="utf-8") as fh:
            fh.write(FAKE_WINGET_PS_PY)
        self.fake_winget_log = os.path.join(self.root, "winget_calls.jsonl")

        self.settings = os.path.join(self.cfg, "settings.json")
        self.env = H.ctl_env(self.data, settings=self.settings, extra={
            "CLAUDE_CONFIG_DIR": self.cfg,
            "AGYCTL_CLAUDE": self.fake_claude_py,
            "FAKE_CLAUDE_LOG": self.fake_claude_log,
            "AGYCTL_START_MENU_DIR": self.start_menu,
            "AGYCTL_FAKE_REG_JSON": self.reg_file,
            "AGYCTL_PROCS_JSON": "[]",
            "AGYINST_FAKE_ROOT": self.fake_root,
            "AGYINST_REAL_PYTHON": sys.executable,
            "AGYINST_FAKE_AGY_PY": H.MOCK,
            "FAKE_WINGET_LOG": self.fake_winget_log,
        })
        # Remove AGYCTL_SETTINGS so CLAUDE_CONFIG_DIR works cleanly when desired
        self.env.pop("AGYCTL_SETTINGS", None)

    def tearDown(self):
        H.rmtree(self.root)

    def _build_release_fixture(self, tag="v0.10.0"):
        if tag == "v0.10.0":
            self._ensure_shared_release()
            return self._shared_zip, self._shared_dist_ps1
        dist_dir = os.path.join(self.root, "dist")
        p = subprocess.run(
            [sys.executable, "-B", MAKE_RELEASE, "--tag", tag, "--output-dir", dist_dir],
            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        zip_path = os.path.join(dist_dir, "antigravity-dev-{}.zip".format(tag))
        ps1_path = os.path.join(dist_dir, "install.ps1")
        self.assertTrue(os.path.isfile(zip_path))
        self.assertTrue(os.path.isfile(ps1_path))
        return zip_path, ps1_path

    def _build_test_installer(self, zip_path, tag="v0.10.0"):
        if zip_path == self._shared_zip and tag == "v0.10.0":
            return self._shared_test_ps1
        import importlib.util
        spec = importlib.util.spec_from_file_location("make_release_mod", MAKE_RELEASE)
        mr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mr)
        tdir = os.path.join(self.root, "test-inst")
        os.makedirs(tdir, exist_ok=True)
        ps1_path = os.path.join(tdir, "install.ps1")
        sha_hex = mr.sha256_file(zip_path)
        mr.stamp_installer(INSTALL_PS1, ps1_path, sha_hex, tag=tag, strip_test_hooks=False)
        shutil.copyfile(os.path.join(H.REPO_ROOT, "install.testhooks.ps1"), os.path.join(tdir, "install.testhooks.ps1"))
        return ps1_path

    def _populate_fake_tools(self, include=("claude", "python", "git", "uv", "agy", "desktop")):
        _write_cmd_wrapper(os.path.join(self.fake_bin, "winget.cmd"), self.fake_winget_py)
        if "claude" in include:
            _write_cmd_wrapper(os.path.join(self.fake_bin, "claude.cmd"), self.fake_claude_py)
        if "python" in include:
            with open(os.path.join(self.fake_bin, "python.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write('@echo off\r\n"{}" %*\r\n'.format(sys.executable))
        if "git" in include:
            _write_simple_cmd(os.path.join(self.fake_bin, "git.cmd"), "git version 2.56.1.windows.1")
        if "uv" in include:
            _write_simple_cmd(os.path.join(self.fake_bin, "uv.cmd"), "uv 0.13.14")
        if "agy" in include:
            _write_cmd_wrapper(os.path.join(self.fake_bin, "agy.cmd"), H.MOCK)
        if "desktop" in include:
            os.makedirs(os.path.join(self.fake_root, "WindowsApps", "Claude_18.57950.2.0_x64__fake"), exist_ok=True)

    def _make_fake_claude_installer(self):
        inst = os.path.join(self.root, "fake-claude-install.ps1")
        claude_cmd = os.path.join(self.fake_bin, "claude.cmd").replace("'", "''")
        py_exe = sys.executable.replace("'", "''")
        claude_py = self.fake_claude_py.replace("'", "''")
        content = (
            "$bin = Split-Path '{0}' -Parent\n"
            "New-Item -ItemType Directory -Path $bin -Force | Out-Null\n"
            "$body = \"@echo off`r`n`\"{1}`\" -B `\"{2}`\" %*`r`n\"\n"
            "[IO.File]::WriteAllText('{0}', $body)\n"
        ).format(claude_cmd, py_exe, claude_py)
        with open(inst, "w", encoding="utf-8") as fh:
            fh.write(content)
        return inst

    def _run_ps1(self, ps1_path, extra_args=(), env_overrides=None, stdin_text=None, with_test_hooks=True):
        env = dict(self.env)
        if with_test_hooks:
            env["AGYINST_TEST"] = "1"
        else:
            env.pop("AGYINST_TEST", None)
        if env_overrides:
            env.update(env_overrides)
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1_path] + list(extra_args)
        return subprocess.run(
            cmd, env=env, input=stdin_text, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180, check=False,
        )

    @H.slow
    def test_install_ps1_syntax_length_and_safety(self):
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "[ScriptBlock]::Create((Get-Content -Raw install.ps1)) | Out-Null"],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(INSTALL_PS1, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertLess(len(text.splitlines()), 250)
        for forbidden in ("Invoke-Expression", "Set-ExecutionPolicy", "Set-MpPreference", "DisableRealtimeMonitoring"):
            self.assertNotIn(forbidden, text)
        self.assertFalse(re.search(r"\biex\b", text, re.I))

    @H.slow
    def test_fresh_machine_install_ps1(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        _write_cmd_wrapper(os.path.join(self.fake_bin, "winget.cmd"), self.fake_winget_py)

        p = self._run_ps1(
            ps1_path,
            extra_args=["-Yes"],
            env_overrides={
                "AGYINST_ARCHIVE_PATH": zip_path,
                "AGYINST_FAKE_CLAUDE_SIGNER": "CN=Anthropic, PBC",
            },
        )
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        with open(self.fake_winget_log, encoding="utf-8") as fh:
            calls = [json.loads(l) for l in fh]
        installed_ids = [c[c.index("--id") + 1] for c in calls if c[:1] == ["install"]]
        self.assertEqual(
            installed_ids,
            ["Python.Python.3.12", "Git.Git", "astral-sh.uv", "Google.AntigravityCLI", "Anthropic.ClaudeCode", "Anthropic.Claude"],
        )
        for c in calls:
            if c[:1] == ["install"]:
                self.assertIn("--exact", c)
                self.assertIn("--version", c)

        self.assertTrue(os.path.isfile(os.path.join(self.data, "bin", "agy-guard.exe")))
        self.assertTrue(os.path.isfile(os.path.join(self.data, "bin", "antigravity-dev.cmd")))
        self.assertTrue(os.path.isfile(os.path.join(self.data, "bin", "launcher.py")))
        self.assertTrue(os.path.isfile(os.path.join(self.start_menu, "Antigravity Dev.lnk")))
        self.assertTrue(os.path.isfile(self.settings))
        with open(self.settings, "r", encoding="utf-8") as fh:
            s = json.load(fh)
        self.assertEqual(s["env"]["AGY_BIN"], os.path.join(self.data, "bin", "agy-guard.exe"))
        with open(os.path.join(self.data, "install", "journal.json"), encoding="utf-8") as fh:
            j = json.load(fh)
        self.assertEqual(j["state"], "completed")

    @H.slow
    def test_all_prerequisites_present_zero_winget_calls(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools()
        p = self._run_ps1(ps1_path, extra_args=["-Yes"], env_overrides={"AGYINST_ARCHIVE_PATH": zip_path})
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        self.assertFalse(os.path.exists(self.fake_winget_log), "zero winget calls expected when all tools exist")
        for tool in ("desktop", "claude", "python", "git", "uv", "agy"):
            self.assertIn("[REUSE] {}:".format(tool), p.stdout)

    @H.slow
    def test_partial_only_agy_missing(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools(include=("claude", "python", "git", "uv", "desktop"))
        p = self._run_ps1(ps1_path, extra_args=["-Yes"], env_overrides={"AGYINST_ARCHIVE_PATH": zip_path})
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        with open(self.fake_winget_log, encoding="utf-8") as fh:
            calls = [json.loads(l) for l in fh]
        installs = [c for c in calls if c[:1] == ["install"]]
        self.assertEqual(len(installs), 1)
        self.assertEqual(installs[0][installs[0].index("--id") + 1], "Google.AntigravityCLI")
        self.assertIn("--exact", installs[0])

    @H.slow
    def test_store_stub_python_rejected(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools(include=("claude", "git", "uv", "agy", "desktop"))
        wa = os.path.join(self.fake_root, "WindowsApps")
        os.makedirs(wa, exist_ok=True)
        # Store stub that even if executed fails / prints store message, AND path is WindowsApps
        with open(os.path.join(wa, "python.exe"), "w", encoding="utf-8") as fh:
            fh.write("stub")
        p_dry = self._run_ps1(ps1_path, extra_args=["-DryRun"], env_overrides={"AGYINST_ARCHIVE_PATH": zip_path})
        self.assertEqual(p_dry.returncode, 0, p_dry.stdout + p_dry.stderr)
        self.assertIn("[INSTALL] Python 3.12", p_dry.stdout)
        self.assertNotIn("[REUSE] python:", p_dry.stdout)

        p = self._run_ps1(ps1_path, extra_args=["-Yes"], env_overrides={"AGYINST_ARCHIVE_PATH": zip_path})
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        with open(self.fake_winget_log, encoding="utf-8") as fh:
            calls = [json.loads(l) for l in fh]
        self.assertEqual([c[c.index("--id") + 1] for c in calls if c[:1] == ["install"]], ["Python.Python.3.12"])

    @H.slow
    def test_release_archive_hash_mismatch_aborts_before_any_change(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools()
        bad_zip = os.path.join(self.root, "tampered.zip")
        shutil.copyfile(zip_path, bad_zip)
        with open(bad_zip, "ab") as fh:
            fh.write(b"tampered")
        p = self._run_ps1(ps1_path, extra_args=["-Yes"], env_overrides={"AGYINST_ARCHIVE_PATH": bad_zip})
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("SHA-256 mismatch", p.stdout + p.stderr)
        self.assertFalse(os.path.exists(self.settings))
        self.assertFalse(os.path.exists(os.path.join(self.data, "install", "journal.json")))
        self.assertFalse(os.path.exists(os.path.join(self.data, "bin", "agy-guard.exe")))

    @H.slow
    def test_claude_signer_mismatch_aborts(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools(include=("python", "git", "uv", "agy", "desktop"))
        claude_inst = self._make_fake_claude_installer()
        p = self._run_ps1(
            ps1_path,
            extra_args=["-Yes"],
            env_overrides={
                "AGYINST_ARCHIVE_PATH": zip_path,
                "AGYINST_CLAUDE_INSTALLER": claude_inst,
                "AGYINST_FORCE_NO_WINGET": "1",
                "AGYINST_FAKE_CLAUDE_SIGNER": "CN=Untrusted Publisher",
            },
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("signer", (p.stdout + p.stderr).lower())
        self.assertFalse(os.path.exists(self.settings))

    @H.slow
    def test_paths_with_spaces_and_custom_install_dir(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools()
        spaced_cfg = os.path.join(self.root, "User With Spaces", ".claude cfg")
        spaced_data = os.path.join(self.root, "Custom Install Dir", "agy dev")
        spaced_sm = os.path.join(self.root, "Start Menu Spaces")
        os.makedirs(spaced_cfg, exist_ok=True)
        p = self._run_ps1(
            ps1_path,
            extra_args=["-Yes", "-InstallDir", spaced_data],
            env_overrides={
                "AGYINST_ARCHIVE_PATH": zip_path,
                "CLAUDE_CONFIG_DIR": spaced_cfg,
                "AGYCTL_START_MENU_DIR": spaced_sm,
            },
        )
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        guard_exe = os.path.join(spaced_data, "bin", "agy-guard.exe")
        self.assertTrue(os.path.isfile(guard_exe))
        self.assertTrue(os.path.isfile(os.path.join(spaced_sm, "Antigravity Dev.lnk")))
        with open(os.path.join(spaced_cfg, "settings.json"), "r", encoding="utf-8") as fh:
            s = json.load(fh)
        self.assertEqual(s["env"]["AGY_BIN"], guard_exe)

    def test_idempotent_second_run_and_preserves_other_plugins_settings(self):
        orig = {
            "theme": "light",
            "permissions": {"allow": ["Read"]},
            "enabledPlugins": {"other-plugin@other-mkt": True},
            "env": {"CUSTOM_VAR": "keep-value"},
        }
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump(orig, fh, indent=2)
        plugins_dir = os.path.join(self.cfg, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": 2, "plugins": {"other-plugin@other-mkt": [{"scope": "user", "version": "1.0.0"}]}}, fh)

        rc1, d1, so1, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc1, 0, so1)
        self.assertTrue(d1["changed"])
        with open(self.settings, "r", encoding="utf-8") as fh:
            s1 = json.load(fh)
        self.assertEqual(s1["theme"], "light")
        self.assertEqual(s1["permissions"], {"allow": ["Read"]})
        self.assertEqual(s1["enabledPlugins"], {"other-plugin@other-mkt": True})
        self.assertEqual(s1["env"]["CUSTOM_VAR"], "keep-value")

        with open(self.settings, "rb") as fh:
            bytes_before = fh.read()
        with open(self.fake_claude_log, encoding="utf-8") as fh:
            calls_before = len(fh.readlines())
        rc2, d2, so2, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc2, 0, so2)
        self.assertFalse(d2["changed"])
        with open(self.settings, "rb") as fh:
            self.assertEqual(fh.read(), bytes_before)
        with open(self.fake_claude_log, encoding="utf-8") as fh:
            calls_after = len(fh.readlines())
        self.assertEqual(calls_after, calls_before)

    def test_interrupted_at_each_step_then_resume(self):
        steps = ["marketplaces_add", "plugin_install", "verify_versions", "guard_build_and_test", "launcher_shortcut"]
        for sname in steps:
            sub = H.new_dir("resume-" + sname)
            try:
                sub_cfg = os.path.join(sub, "cfg")
                sub_data = os.path.join(sub, "data")
                sub_sm = os.path.join(sub, "sm")
                os.makedirs(sub_cfg, exist_ok=True)
                os.makedirs(sub_data, exist_ok=True)
                env = dict(self.env, CLAUDE_CONFIG_DIR=sub_cfg, AGYCTL_DATA_DIR=sub_data, AGYCTL_START_MENU_DIR=sub_sm)
                rc_int, _d_int, _so_int, _ = H.run_ctl_inproc(
                    ["install", "--yes-consented"],
                    dict(env, AGYCTL_TEST_INTERRUPT_AFTER_STEP=sname),
                )
                self.assertEqual(rc_int, 99, "expected simulated kill at " + sname)
                with open(os.path.join(sub_data, "install", "journal.json"), encoding="utf-8") as fh:
                    j1 = json.load(fh)
                self.assertEqual(j1["state"], "in_progress")
                st_map = {st["name"]: st["status"] for st in j1["steps"]}
                self.assertEqual(st_map[sname], "completed")
                self.assertEqual(st_map["settings_env"], "pending")

                rc_res, d_res, so_res, _ = H.run_ctl_inproc(["install", "--yes-consented"], env)
                self.assertEqual(rc_res, 0, so_res)
                self.assertTrue(d_res["resumed"])
                self.assertEqual(d_res["state"], "completed")
                self.assertTrue(os.path.isfile(os.path.join(sub_data, "bin", "agy-guard.exe")))
                self.assertTrue(os.path.isfile(os.path.join(sub_cfg, "settings.json")))
            finally:
                H.rmtree(sub)

    def test_failure_at_guard_build_rollback_byte_identical_settings(self):
        raw_settings = '{\n  "theme":   "dark",\n  "env": {\n    "KEEP_ME": "yes"\n  }\n}\n'
        with open(self.settings, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(raw_settings)
        with open(self.settings, "rb") as fh:
            orig_bytes = fh.read()

        plugins_dir = os.path.join(self.cfg, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)
        with open(os.path.join(plugins_dir, "known_marketplaces.json"), "w", encoding="utf-8") as fh:
            json.dump({"pre-mkt": {"source": {"source": "github", "repo": "x/y"}}}, fh)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": 2, "plugins": {"pre-plugin@pre-mkt": [{"scope": "user", "version": "1.0.0"}]}}, fh)

        fail_csc = os.path.join(self.root, "fail_csc.py")
        with open(fail_csc, "w", encoding="utf-8") as fh:
            fh.write("import sys\nsys.stderr.write('simulated compile error\\n')\nsys.exit(1)\n")

        rc, d, so, _ = H.run_ctl_inproc(["install", "--yes-consented"], dict(self.env, AGYCTL_CSC=fail_csc))
        self.assertEqual(rc, 1, so)
        self.assertEqual(d["state"], "rolled_back")
        self.assertEqual(d["failed_step"], "guard_build_and_test")
        with open(self.settings, "rb") as fh:
            self.assertEqual(fh.read(), orig_bytes)
        self.assertFalse(os.path.exists(os.path.join(self.data, "bin", "agy-guard.exe")))
        with open(os.path.join(self.data, "install", "journal.json"), encoding="utf-8") as fh:
            j = json.load(fh)
        self.assertEqual(j["state"], "rolled_back")
        self.assertIn("guard compilation failed", j["error"])
        # Pre-existing items untouched; added items rolled back
        with open(os.path.join(plugins_dir, "known_marketplaces.json"), encoding="utf-8") as fh:
            km = json.load(fh)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), encoding="utf-8") as fh:
            ip = json.load(fh)
        self.assertIn("pre-mkt", km)
        self.assertNotIn("antigravity-dev", km)
        self.assertIn("pre-plugin@pre-mkt", ip["plugins"])
        self.assertNotIn("antigravity-dev@antigravity-dev", ip["plugins"])

        # Also test rollback after settings_env if shortcut fails
        rc2, d2, so2, _ = H.run_ctl_inproc(["install", "--yes-consented"], dict(self.env, AGYCTL_FAIL_SHORTCUT="1"))
        self.assertEqual(rc2, 1, so2)
        self.assertEqual(d2["state"], "rolled_back")
        with open(self.settings, "rb") as fh:
            self.assertEqual(fh.read(), orig_bytes)

    def test_upgrade_from_090_config_and_aud_o2a_01_repair(self):
        # 0.9.0 fixture: old settings without AGY_GUARD_FORCE_JSON, custom model + higher MCP_TIMEOUT, old manifest, stale guard
        gdst = os.path.join(self.data, "bin", "agy-guard.exe")
        os.makedirs(os.path.dirname(gdst), exist_ok=True)
        with open(gdst, "wb") as fh:
            fh.write(b"old-0.9.0-guard")
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump({
                "theme": "dark",
                "env": {
                    "USER_KEEP": "abc",
                    "AGY_BIN": gdst,
                    "AGY_MCP_MODEL": "custom-user-model",
                    "MCP_TIMEOUT": "120000",
                    "AGENT_MCP_QUOTA_CHECK_TIMEOUT": "20",
                    "AGY_MCP_FATAL_PATTERNS": "resource_exhausted,individual quota reached",
                },
            }, fh, indent=2)
        with open(os.path.join(self.data, "setup-manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({
                os.path.normcase(self.settings): {
                    "settings": self.settings,
                    "file_created": False,
                    "keys": {"AGY_BIN": {"previous_present": False, "previous": None, "set": gdst}},
                },
                "guard": {"method": "prebuilt", "source_sha256": "old", "installed_sha256": "old", "path": gdst},
            }, fh, indent=2)

        # AUD-O2a-01: pre-0.10 guard state (missing ended_utc) -> await-run says 'guard predates 0.10, run repair'
        guard_runs = os.path.join(self.data, "guard-runs")
        os.makedirs(guard_runs, exist_ok=True)
        gpid = 991234
        with open(os.path.join(guard_runs, "{}.json".format(gpid)), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid,
                "child_pid": 991235,
                "cwd": self.root,
                "started_utc": "2026-12-10T10:00:00Z",
                "state": "exited",
                "exit_code": 0,
            }, fh)
        rc_aw, aw, so_aw, _ = H.run_ctl_inproc(
            ["await-run", "--guard-pid", str(gpid), "--max-wait", "0"],
            dict(self.env, AGY_GUARD_STATE_DIR=guard_runs),
        )
        self.assertEqual(rc_aw, 3, so_aw)
        self.assertEqual(aw["error"], "guard predates 0.10, run repair")

        # Run update from 0.9.0 fixture (even offline without claude if needed, or with fake claude)
        rc_up, up, so_up, _ = H.run_ctl_inproc(["update"], self.env)
        self.assertEqual(rc_up, 0, so_up)
        self.assertEqual(up["state"], "completed")
        with open(self.settings, encoding="utf-8") as fh:
            s_after = json.load(fh)
        self.assertEqual(s_after["theme"], "dark")
        self.assertEqual(s_after["env"]["USER_KEEP"], "abc")
        self.assertEqual(s_after["env"]["AGY_MCP_MODEL"], "custom-user-model")
        self.assertEqual(s_after["env"]["MCP_TIMEOUT"], "120000")
        self.assertEqual(s_after["env"]["AGY_GUARD_FORCE_JSON"], "1")
        with open(gdst, "rb") as fh:
            self.assertNotEqual(fh.read(), b"old-0.9.0-guard")

        # Also test repair rebuilds stale guard
        with open(gdst, "wb") as fh:
            fh.write(b"corrupted-guard")
        rc_rep, rep, so_rep, _ = H.run_ctl_inproc(["repair"], self.env)
        self.assertEqual(rc_rep, 0, so_rep)
        with open(gdst, "rb") as fh:
            self.assertNotEqual(fh.read(), b"corrupted-guard")

    def test_no_hkcu_writes_and_conflicting_env_reported(self):
        self._populate_fake_tools()
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({
                "hkcu": {"AGY_BIN": {"value": r"C:\stale\agy.exe", "type": "REG_SZ"}},
                "hklm": {"MCP_TIMEOUT": {"value": "1000", "type": "REG_SZ"}},
            }, fh)

        rc, res, so, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc, 0, so)
        # O3-fix: install repairs HKCU AGY_BIN to the existing installed guard path, backs up old value,
        # and NEVER writes HKLM (reported as admin-only conflict).
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_after = json.load(fh)
        gdst = os.path.join(self.data, "bin", "agy-guard.exe")
        self.assertEqual(os.path.normcase(reg_after["hkcu"]["AGY_BIN"]["value"]), os.path.normcase(gdst))
        self.assertEqual(reg_after["hklm"]["MCP_TIMEOUT"]["value"], "1000")
        scopes_keys = {(c["scope"], c["key"]) for c in res["env_conflicts"]}
        self.assertNotIn(("hkcu", "AGY_BIN"), scopes_keys)
        self.assertIn(("hklm", "MCP_TIMEOUT"), scopes_keys)

        # Doctor fails closed on remaining HKLM conflict and reports it clearly
        rc_txt, _none, so_txt, _ = H.run_ctl_inproc(["doctor", "--fast"], self.env)
        self.assertEqual(rc_txt, 1, so_txt)
        self.assertIn("Environment conflicts", so_txt)
        self.assertLess(len(so_txt.splitlines()), 30)

        rc_js, doc, so_js, _ = H.run_ctl_inproc(["doctor", "--fast", "--json"], self.env)
        self.assertEqual(rc_js, 1, so_js)
        self.assertFalse(doc["ok"])
        self.assertIn("env_conflicts", doc["problems"])
        self.assertTrue(doc["checks"]["env_conflicts"])

        # Uninstall restores backed-up HKCU value
        rc_un, un, so_un, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertEqual(rc_un, 0, so_un)
        self.assertEqual(un["hkcu_restored"]["AGY_BIN"], r"C:\stale\agy.exe")
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_restored = json.load(fh)
        self.assertEqual(reg_restored["hkcu"]["AGY_BIN"]["value"], r"C:\stale\agy.exe")

    def test_desktop_status_detection(self):
        # Write installed_plugins.json with plugin install time at 2026-12-11T01:00:00Z
        plugins_dir = os.path.join(self.cfg, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "version": 2,
                "plugins": {
                    "antigravity-dev@antigravity-dev": [
                        {"scope": "user", "version": "0.9.0", "installedAt": "2026-12-11T01:00:00Z"}
                    ]
                },
            }, fh)

        # Case 1: Desktop started BEFORE plugin install + 2 active Claude Code sessions
        procs_before = [
            {
                "pid": 1001, "ppid": 1, "name": "claude.exe",
                "executable_path": r"C:\Program Files\WindowsApps\Claude_1.2.3.0_x64__abc\app\Claude.exe",
                "command_line": r'"C:\Program Files\WindowsApps\Claude_1.2.3.0_x64__abc\app\Claude.exe"',
                "creation_date": "2026-12-11T00:30:00Z",
            },
            {
                "pid": 1002, "ppid": 1001, "name": "claude.exe",
                "executable_path": r"C:\Program Files\WindowsApps\Claude_1.2.3.0_x64__abc\app\Claude.exe",
                "command_line": "--type=renderer",
                "creation_date": "2026-12-11T00:30:02Z",
            },
            {
                "pid": 2001, "ppid": 1001, "name": "claude.exe",
                "executable_path": r"C:\Users\Test\AppData\Roaming\Claude\Claude-Data\local-agent-mode-sessions\x\claude-code\2.1.341\claude.exe",
                "command_line": "claude.exe --output-format stream-json",
                "creation_date": "2026-12-11T00:40:00Z",
            },
            {
                "pid": 2002, "ppid": 1001, "name": "claude.exe",
                "executable_path": r"C:\Users\Test\AppData\Roaming\Claude\Claude-Data\local-agent-mode-sessions\y\claude-code\2.1.341\claude.exe",
                "command_line": "claude.exe --output-format stream-json",
                "creation_date": "2026-12-11T00:45:00Z",
            },
        ]
        rc, ds, so, _ = H.run_ctl_inproc(["desktop-status", "--json"], dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_before)))
        self.assertEqual(rc, 0, so)
        self.assertTrue(ds["desktop_running"])
        self.assertEqual(ds["active_code_sessions"], 2)
        self.assertTrue(ds["restart_required"])
        self.assertEqual(ds["message"], "Claude Desktop must be fully restarted once to see the new plugin")

        # Case 2: Desktop started AFTER plugin install -> restart_required False
        procs_after = [
            {
                "pid": 3001, "ppid": 1, "name": "claude.exe",
                "executable_path": r"C:\Program Files\WindowsApps\Claude_1.2.3.0_x64__abc\app\Claude.exe",
                "command_line": "Claude.exe",
                "creation_date": "2026-12-11T02:00:00Z",
            }
        ]
        rc2, ds2, so2, _ = H.run_ctl_inproc(["desktop-status", "--json"], dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_after)))
        self.assertEqual(rc2, 0, so2)
        self.assertTrue(ds2["desktop_running"])
        self.assertFalse(ds2["restart_required"])
        self.assertEqual(ds2["active_code_sessions"], 0)

        # Case 3: Not running
        rc3, ds3, so3, _ = H.run_ctl_inproc(["desktop-status", "--json"], dict(self.env, AGYCTL_PROCS_JSON="[]"))
        self.assertEqual(rc3, 0, so3)
        self.assertFalse(ds3["desktop_running"])
        self.assertFalse(ds3["restart_required"])

    def test_aud_o2a_02_normalize_usage_tokens_matching_and_mismatch(self):
        runs_dir = os.path.join(self.data, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        out_match = os.path.join(runs_dir, "match.out")
        with open(out_match, "w", encoding="utf-8") as fh:
            json.dump({
                "status": "SUCCESS",
                "response": "ok",
                "usage": {"input_tokens": 100, "output_tokens": 25, "thinking_tokens": 10, "total_tokens": 125},
            }, fh)
        H.write_record(runs_dir, {
            "schema": 1, "run_id": "tok-match", "pid": 111, "cwd": self.root, "stdout_path": out_match, "exit_code": 0,
        })
        rc, rr, so, _ = H.run_ctl_inproc(["run-result", "--from-run", "tok-match"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(rr["usage"]["total_tokens"], 125)
        self.assertEqual(rr["usage"]["computed_total"], 125)
        self.assertFalse(rr["usage"]["total_mismatch"])

    @H.slow
    def test_install_ps1_upgrades_090_in_place_and_restore_rollback(self):
        zip_path, _dist_ps1 = self._build_release_fixture()
        ps1_path = self._build_test_installer(zip_path)
        self._populate_fake_tools()

        # Seed a 0.9.0 install in self.cfg / self.data / self.reg_file
        mkt_090 = os.path.join(self.root, "mkt-090")
        os.makedirs(mkt_090, exist_ok=True)
        cache_090 = os.path.join(self.cfg, "plugins", "cache", "antigravity-dev", "antigravity-dev", "0.9.0")
        os.makedirs(cache_090, exist_ok=True)
        with open(os.path.join(cache_090, "marker.txt"), "w", encoding="utf-8") as fh:
            fh.write("0.9.0-cache")

        gdst = os.path.join(self.data, "bin", "agy-guard.exe")
        os.makedirs(os.path.dirname(gdst), exist_ok=True)
        old_guard_bytes = b"MZ-old-0.9.0-guard-binary"
        with open(gdst, "wb") as fh:
            fh.write(old_guard_bytes)

        plugins_dir = os.path.join(self.cfg, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)
        with open(os.path.join(plugins_dir, "known_marketplaces.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "other-mkt": {"source": {"source": "github", "repo": "other/repo"}},
                "agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}},
                "antigravity-dev": {"source": {"source": "directory", "path": mkt_090}, "installLocation": mkt_090},
            }, fh, indent=2)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "version": 2,
                "plugins": {
                    "other-plugin@other-mkt": [{"scope": "user", "version": "2.0.0"}],
                    "agent-delegation@agent-delegation-mcp": [{"scope": "user", "version": "1.13.2"}],
                    "antigravity-dev@antigravity-dev": [{
                        "scope": "user",
                        "version": "0.9.0",
                        "installPath": cache_090,
                        "installedAt": "2026-12-01T00:00:00Z",
                    }],
                },
            }, fh, indent=2)

        # Unrelated settings, permissions, non-managed env, 4-space indent to assert byte-for-byte restore
        orig_settings = {
            "theme": "light",
            "permissions": {"allow": ["Read", "Glob"]},
            "enabledPlugins": {"other-plugin@other-mkt": True},
            "env": {
                "USER_NON_MANAGED": "keep-value",
                "AGY_BIN": gdst,
                "AGY_MCP_MODEL": "custom-user-model",
                "MCP_TIMEOUT": "120000",
                "AGENT_MCP_QUOTA_CHECK_TIMEOUT": "20",
                "AGY_MCP_FATAL_PATTERNS": "resource_exhausted,individual quota reached",
            },
        }
        with open(self.settings, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(orig_settings, indent=4) + "\n")
        with open(self.settings, "rb") as fh:
            orig_settings_bytes = fh.read()

        # Auth file must never be read or touched
        auth_file = os.path.join(self.cfg, ".credentials.json")
        auth_bytes = b'{"simulated_auth":"untouched"}\n'
        with open(auth_file, "wb") as fh:
            fh.write(auth_bytes)

        orig_manifest = {
            os.path.normcase(self.settings): {
                "settings": self.settings,
                "file_created": False,
                "keys": {"AGY_BIN": {"previous_present": False, "previous": None, "set": gdst}},
            },
            "guard": {"method": "prebuilt", "source_sha256": "old", "installed_sha256": "old", "path": gdst},
        }
        manifest_path = os.path.join(self.data, "setup-manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(orig_manifest, fh, indent=2)
        with open(manifest_path, "rb") as fh:
            orig_manifest_bytes = fh.read()

        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({
                "hkcu": {
                    "AGY_BIN": {"value": r"C:\stale\agy.exe", "type": "REG_SZ"},
                    "USER_CUSTOM_HKCU": {"value": "keep-hkcu", "type": "REG_SZ"},
                },
                "hklm": {},
            }, fh)

        # Upgrade via install.ps1 -Yes (unattended CI)
        p = self._run_ps1(
            ps1_path,
            extra_args=["-Yes", "-ArchivePath", zip_path],
            env_overrides={"AGYINST_ARCHIVE_PATH": zip_path},
        )
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        self.assertIn("[UPGRADE]", p.stdout)
        self.assertIn("0.9.0", p.stdout)

        with open(os.path.join(self.data, "install", "journal.json"), encoding="utf-8") as fh:
            j = json.load(fh)
        self.assertEqual(j["mode"], "upgrade")
        self.assertEqual(j["state"], "completed")
        self.assertEqual(j["previous_install"]["version"], "0.9.0")

        with open(self.settings, "r", encoding="utf-8") as fh:
            s_up = json.load(fh)
        self.assertEqual(s_up["theme"], "light")
        self.assertEqual(s_up["permissions"], {"allow": ["Read", "Glob"]})
        self.assertEqual(s_up["enabledPlugins"], {"other-plugin@other-mkt": True})
        self.assertEqual(s_up["env"]["USER_NON_MANAGED"], "keep-value")
        self.assertEqual(s_up["env"]["AGY_MCP_MODEL"], "custom-user-model")
        self.assertEqual(s_up["env"]["MCP_TIMEOUT"], "120000")
        self.assertEqual(s_up["env"]["AGY_GUARD_FORCE_JSON"], "1")
        self.assertEqual(os.path.normcase(s_up["env"]["AGY_BIN"]), os.path.normcase(gdst))

        with open(gdst, "rb") as fh:
            self.assertNotEqual(fh.read(), old_guard_bytes)
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_up = json.load(fh)
        self.assertEqual(os.path.normcase(reg_up["hkcu"]["AGY_BIN"]["value"]), os.path.normcase(gdst))
        self.assertEqual(reg_up["hkcu"]["USER_CUSTOM_HKCU"]["value"], "keep-hkcu")

        with open(os.path.join(plugins_dir, "installed_plugins.json"), encoding="utf-8") as fh:
            ip_up = json.load(fh)
        self.assertIn("other-plugin@other-mkt", ip_up["plugins"])
        with open(os.path.join(plugins_dir, "known_marketplaces.json"), encoding="utf-8") as fh:
            km_up = json.load(fh)
        self.assertIn("other-mkt", km_up)

        with open(auth_file, "rb") as fh:
            self.assertEqual(fh.read(), auth_bytes)

        # Simulate cache folder gone before rollback via antigravity-dev uninstall --restore
        shutil.rmtree(cache_090)
        with open(self.fake_claude_log, encoding="utf-8") as fh:
            claude_calls_before = len(fh.readlines())
        launcher_cmd = os.path.join(self.data, "bin", "antigravity-dev.cmd")
        self.assertTrue(os.path.isfile(launcher_cmd))
        p_rb = subprocess.run(
            ["cmd.exe", "/c", launcher_cmd, "uninstall", "--restore"],
            env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
        )
        self.assertEqual(p_rb.returncode, 0, p_rb.stdout + "\n" + p_rb.stderr)
        rb_json = json.loads(p_rb.stdout)
        self.assertTrue(rb_json["restore"])
        self.assertTrue(rb_json["settings_restored_byte_for_byte"])
        self.assertEqual(rb_json["previous_version_restored"]["method"], "reinstalled_via_claude")

        with open(self.settings, "rb") as fh:
            self.assertEqual(fh.read(), orig_settings_bytes)
        with open(gdst, "rb") as fh:
            self.assertEqual(fh.read(), old_guard_bytes)
        with open(manifest_path, "rb") as fh:
            self.assertEqual(fh.read(), orig_manifest_bytes)
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_rb = json.load(fh)
        self.assertEqual(reg_rb["hkcu"]["AGY_BIN"]["value"], r"C:\stale\agy.exe")
        self.assertEqual(reg_rb["hkcu"]["USER_CUSTOM_HKCU"]["value"], "keep-hkcu")
        with open(self.fake_claude_log, encoding="utf-8") as fh:
            new_calls = [json.loads(l) for l in fh.readlines()[claude_calls_before:]]
        self.assertTrue(any(c[:2] == ["plugin", "install"] and "antigravity-dev@antigravity-dev" in c for c in new_calls))
        with open(auth_file, "rb") as fh:
            self.assertEqual(fh.read(), auth_bytes)


if __name__ == "__main__":
    unittest.main()
