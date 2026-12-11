"""SIMULATED: O2c tests for AUD-O2b-01..06, launcher, Desktop restart consent, SKILL UX, and docs."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
import zipfile

import helpers as H

INSTALL_PS1 = os.path.join(H.REPO_ROOT, "install.ps1")
TESTHOOKS_PS1 = os.path.join(H.REPO_ROOT, "install.testhooks.ps1")
MAKE_RELEASE = os.path.join(H.REPO_ROOT, "tools", "make_release.py")
LAUNCHER_PY = os.path.join(H.REPO_ROOT, "tools", "launcher.py")


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FAKE_CLAUDE_O2C_PY = r'''import json, os, sys

cfg = os.environ["CLAUDE_CONFIG_DIR"]
log_path = os.environ.get("FAKE_CLAUDE_LOG")
args = sys.argv[1:]
if log_path:
    entry = {"args": args, "cwd": os.getcwd()}
    if "--settings" in args:
        idx = args.index("--settings")
        if idx + 1 < len(args) and os.path.isfile(args[idx + 1]):
            with open(args[idx + 1], "r", encoding="utf-8") as fh:
                entry["settings_file"] = json.load(fh)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")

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
    km = load_json(km_path, {})
    km.pop(args[3], None)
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
    ip = load_json(ip_path, {"version": 2, "plugins": {}})
    ip.setdefault("plugins", {}).pop(args[2], None)
    save_json(ip_path, ip)
    sys.exit(0)

sys.exit(0)
'''


class SimulatedO2cOnboardingTests(unittest.TestCase):
    """SIMULATED: O2c installer fixes, deterministic release, Desktop, launcher, restart consent, and UX."""

    @classmethod
    def setUpClass(cls):
        cls._shared_root = None
        cls._shared_zip = None
        cls._shared_dist_ps1 = None
        cls._shared_sums = None
        cls._shared_test_ps1 = None

    @classmethod
    def _ensure_shared_dist(cls):
        if cls._shared_zip is not None:
            return
        cls._shared_root = H.new_dir("o2c-shared")
        dist_dir = os.path.join(cls._shared_root, "dist")
        p = subprocess.run(
            [sys.executable, "-B", MAKE_RELEASE, "--tag", "v0.10.0", "--output-dir", dist_dir],
            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
        )
        assert p.returncode == 0, p.stdout + p.stderr
        cls._shared_zip = os.path.join(dist_dir, "antigravity-dev-v0.10.0.zip")
        cls._shared_dist_ps1 = os.path.join(dist_dir, "install.ps1")
        cls._shared_sums = os.path.join(dist_dir, "SHA256SUMS")
        mr = _load_module("make_release_o2c", MAKE_RELEASE)
        tdir = os.path.join(cls._shared_root, "test-inst")
        os.makedirs(tdir, exist_ok=True)
        cls._shared_test_ps1 = os.path.join(tdir, "install.ps1")
        sha_hex = mr.sha256_file(cls._shared_zip)
        mr.stamp_installer(INSTALL_PS1, cls._shared_test_ps1, sha_hex, tag="v0.10.0", strip_test_hooks=False)
        shutil.copyfile(TESTHOOKS_PS1, os.path.join(tdir, "install.testhooks.ps1"))

    @classmethod
    def tearDownClass(cls):
        if cls._shared_root:
            H.rmtree(cls._shared_root)

    def setUp(self):
        self.root = H.new_dir("o2c")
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
            fh.write(FAKE_CLAUDE_O2C_PY)
        self.fake_claude_log = os.path.join(self.root, "claude_calls.jsonl")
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
        })
        self.env.pop("AGYCTL_SETTINGS", None)

    def tearDown(self):
        H.rmtree(self.root)

    def _build_dist(self, out_dir=None, tag="v0.10.0"):
        if out_dir is None and tag == "v0.10.0":
            self._ensure_shared_dist()
            return self._shared_zip, self._shared_dist_ps1, self._shared_sums
        out_dir = out_dir or os.path.join(self.root, "dist")
        p = subprocess.run(
            [sys.executable, "-B", MAKE_RELEASE, "--tag", tag, "--output-dir", out_dir],
            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return (
            os.path.join(out_dir, "antigravity-dev-{}.zip".format(tag)),
            os.path.join(out_dir, "install.ps1"),
            os.path.join(out_dir, "SHA256SUMS"),
        )

    def _build_test_inst(self, zip_path, tag="v0.10.0"):
        if zip_path == self._shared_zip and tag == "v0.10.0":
            return self._shared_test_ps1
        mr = _load_module("make_release_o2c", MAKE_RELEASE)
        tdir = os.path.join(self.root, "test-inst")
        os.makedirs(tdir, exist_ok=True)
        ps1_path = os.path.join(tdir, "install.ps1")
        mr.stamp_installer(INSTALL_PS1, ps1_path, mr.sha256_file(zip_path), tag=tag, strip_test_hooks=False)
        shutil.copyfile(TESTHOOKS_PS1, os.path.join(tdir, "install.testhooks.ps1"))
        return ps1_path

    def _write_fake_tools(self, include=("claude", "python", "git", "uv", "agy", "desktop")):
        if "claude" in include:
            with open(os.path.join(self.fake_bin, "claude.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write('@echo off\r\n"{}" -B "{}" %*\r\n'.format(sys.executable, self.fake_claude_py))
        if "python" in include:
            with open(os.path.join(self.fake_bin, "python.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write('@echo off\r\n"{}" %*\r\n'.format(sys.executable))
        if "git" in include:
            with open(os.path.join(self.fake_bin, "git.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write("@echo off\r\necho git version 2.56.1.windows.1\r\n")
        if "uv" in include:
            with open(os.path.join(self.fake_bin, "uv.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write("@echo off\r\necho uv 0.13.14\r\n")
        if "agy" in include:
            with open(os.path.join(self.fake_bin, "agy.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write('@echo off\r\n"{}" -B "{}" %*\r\n'.format(sys.executable, H.MOCK))
        if "desktop" in include:
            os.makedirs(os.path.join(self.fake_root, "WindowsApps", "Claude_18.57950.2.0_x64__fake"), exist_ok=True)

    @H.slow
    def test_aud_o2b_01_safe_under_iex_and_file_invocation(self):
        zip_path, dist_ps1, _sums = self._build_dist()
        test_ps1 = self._build_test_inst(zip_path)
        self._write_fake_tools()

        # 1. Under simulated irm|iex, failure (user cancels or OS unsupported) must NOT close the PowerShell process
        env_iex = dict(self.env)
        env_iex.pop("AGYINST_TEST", None)
        ps_cmd_cancel = (
            "$ErrorActionPreference='Continue'; "
            "Invoke-Expression (Get-Content -Raw $env:TEST_PS1_PATH); "
            "Write-Output ('SURVIVED_IEX:' + $LASTEXITCODE)"
        )
        p_cancel = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd_cancel],
            env=dict(env_iex, TEST_PS1_PATH=dist_ps1),
            input="n\n",
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_cancel.returncode, 0, p_cancel.stdout + p_cancel.stderr)
        self.assertIn("SURVIVED_IEX:1", p_cancel.stdout)
        self.assertIn("cancelled by user", p_cancel.stdout)

        # 2. DryRun via Invoke-Expression returns 0 and survives
        ps_cmd_dry = (
            "$code = Get-Content -Raw $env:TEST_PS1_PATH; "
            "& ([ScriptBlock]::Create($code)) -DryRun; "
            "Write-Output ('SURVIVED_DRY:' + $LASTEXITCODE)"
        )
        p_dry = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd_dry],
            env=dict(env_iex, TEST_PS1_PATH=dist_ps1),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_dry.returncode, 0, p_dry.stdout + p_dry.stderr)
        self.assertIn("SURVIVED_DRY:0", p_dry.stdout)

        # 3. File invocation on failure returns rc=1 clearly
        p_file_fail = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", test_ps1, "-Yes"],
            env=dict(self.env, AGYINST_TEST="1", AGYINST_FAKE_OS_FAIL="1"),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_file_fail.returncode, 1)
        self.assertIn("Unsupported platform", p_file_fail.stdout + p_file_fail.stderr)

    @H.slow
    def test_aud_o2b_02_no_agyinst_in_released_script_and_testhooks_gated(self):
        _zip_path, dist_ps1, _sums = self._build_dist()
        with open(dist_ps1, "r", encoding="utf-8") as fh:
            dist_text = fh.read()
        matches = re.findall(r"AGYINST_[A-Za-z0-9_]*", dist_text, re.I)
        self.assertEqual(matches, [], "Released dist/install.ps1 must contain zero AGYINST_ references: {}".format(matches))
        self.assertNotIn("testhooks", dist_text.lower())

        # Syntax check on dist/install.ps1
        p_syn = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "[ScriptBlock]::Create((Get-Content -Raw $env:P)) | Out-Null"],
            env=dict(self.env, P=dist_ps1),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_syn.returncode, 0, p_syn.stderr)

        # Even with AGYINST_FAKE_OS_FAIL=1 set, dist/install.ps1 ignores test hooks completely
        env_no_test = dict(self.env, AGYINST_FAKE_OS_FAIL="1")
        env_no_test.pop("AGYINST_TEST", None)
        p_dist = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", dist_ps1, "-DryRun"],
            env=env_no_test, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_dist.returncode, 0, p_dist.stdout + p_dist.stderr)
        self.assertNotIn("Unsupported platform", p_dist.stdout + p_dist.stderr)

        # Repo install.ps1 with install.testhooks.ps1 present right beside it does NOT load hooks when AGYINST_TEST is unset
        p_repo = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", INSTALL_PS1, "-DryRun"],
            env=env_no_test, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_repo.returncode, 0, p_repo.stdout + p_repo.stderr)
        self.assertNotIn("Unsupported platform", p_repo.stdout + p_repo.stderr)

    def test_aud_o2b_03_deterministic_release_archive_and_sha256sums(self):
        d1 = os.path.join(self.root, "dist1")
        d2 = os.path.join(self.root, "dist2")
        z1, p1, s1 = self._build_dist(d1, tag="v0.10.0")
        time.sleep(1.1)
        z2, p2, s2 = self._build_dist(d2, tag="v0.10.0")

        with open(z1, "rb") as f1, open(z2, "rb") as f2:
            self.assertEqual(f1.read(), f2.read(), "make_release.py must produce byte-identical archives")
        with open(p1, "rb") as f1, open(p2, "rb") as f2:
            self.assertEqual(f1.read(), f2.read())
        with open(s1, "r", encoding="utf-8") as f1, open(s2, "r", encoding="utf-8") as f2:
            sums1 = f1.read()
            self.assertEqual(sums1, f2.read())

        mr = _load_module("make_release_chk", MAKE_RELEASE)
        zhash = mr.sha256_file(z1)
        self.assertIn("{}  antigravity-dev-v0.10.0.zip".format(zhash), sums1)
        with open(p1, "r", encoding="utf-8") as fh:
            ps1_text = fh.read()
        self.assertIn(zhash, ps1_text)
        self.assertIn("releases/download/$PluginTag/antigravity-dev-$PluginTag.zip", ps1_text)
        with zipfile.ZipFile(z1, "r") as zf:
            infos = zf.infolist()
            names = [i.filename for i in infos]
            self.assertEqual(names, sorted(names))
            for i in infos:
                self.assertEqual(i.date_time, (2020, 1, 1, 0, 0, 0))

    @H.slow
    def test_aud_o2b_04_claude_vendor_fallback_only_without_winget_and_signer_verified(self):
        zip_path, _dist_ps1, _sums = self._build_dist()
        test_ps1 = self._build_test_inst(zip_path)
        self._write_fake_tools(include=("python", "git", "uv", "agy", "desktop"))

        inst = os.path.join(self.root, "fake-claude-install.ps1")
        claude_cmd = os.path.join(self.fake_bin, "claude.cmd").replace("'", "''")
        py_exe = sys.executable.replace("'", "''")
        claude_py = self.fake_claude_py.replace("'", "''")
        with open(inst, "w", encoding="utf-8") as fh:
            fh.write(
                "$bin = Split-Path '{0}' -Parent\n"
                "New-Item -ItemType Directory -Path $bin -Force | Out-Null\n"
                "$body = \"@echo off`r`n`\"{1}`\" -B `\"{2}`\" %*`r`n\"\n"
                "[IO.File]::WriteAllText('{0}', $body)\n".format(claude_cmd, py_exe, claude_py)
            )

        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", test_ps1, "-Yes"],
            env=dict(
                self.env,
                AGYINST_TEST="1",
                AGYINST_ARCHIVE_PATH=zip_path,
                AGYINST_FORCE_NO_WINGET="1",
                AGYINST_CLAUDE_INSTALLER=inst,
                AGYINST_FAKE_CLAUDE_SIGNER="CN=Anthropic, PBC",
            ),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("winget fallback", p.stdout)
        self.assertTrue(os.path.isfile(self.settings))

    @H.slow
    def test_aud_o2b_05_06_desktop_detection_and_single_pins_table(self):
        with open(INSTALL_PS1, "r", encoding="utf-8") as fh:
            ps1_text = fh.read()
        for pkg_id, ver in (
            ("Python.Python.3.12", "3.12.10"),
            ("Git.Git", "2.56.1"),
            ("astral-sh.uv", "0.13.14"),
            ("Google.AntigravityCLI", "1.5.27"),
            ("Anthropic.ClaudeCode", "2.1.332"),
            ("Anthropic.Claude", "18.57950.2"),
        ):
            self.assertIn(pkg_id, ps1_text)
            self.assertIn(ver, ps1_text)

        zip_path, _dist_ps1, _sums = self._build_dist()
        test_ps1 = self._build_test_inst(zip_path)
        self._write_fake_tools(include=("claude", "python", "git", "uv", "agy"))
        # Detect Desktop via %LOCALAPPDATA%\AnthropicClaude equivalent in fake_root
        os.makedirs(os.path.join(self.fake_root, "AnthropicClaude"), exist_ok=True)
        p_dry = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", test_ps1, "-DryRun"],
            env=dict(self.env, AGYINST_TEST="1"),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_dry.returncode, 0, p_dry.stdout + p_dry.stderr)
        self.assertIn("[REUSE] desktop:", p_dry.stdout)

        # Missing Desktop appears in single consent
        shutil.rmtree(os.path.join(self.fake_root, "AnthropicClaude"))
        p_miss = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", test_ps1, "-DryRun"],
            env=dict(self.env, AGYINST_TEST="1"),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        self.assertEqual(p_miss.returncode, 0, p_miss.stdout + p_miss.stderr)
        self.assertIn("[INSTALL] Claude Desktop | source: winget id Anthropic.Claude --version 18.57950.2 --exact", p_miss.stdout)

    def test_launcher_install_rollback_and_uninstall(self):
        # 1. Install succeeds and creates antigravity-dev.cmd, launcher.py, agyctl.py, and Start-menu shortcut
        rc, d, so, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc, 0, so)
        lcmd = os.path.join(self.data, "bin", "antigravity-dev.cmd")
        lpy = os.path.join(self.data, "bin", "launcher.py")
        lac = os.path.join(self.data, "bin", "agyctl.py")
        lnk = os.path.join(self.start_menu, "Antigravity Dev.lnk")
        self.assertTrue(os.path.isfile(lcmd))
        self.assertTrue(os.path.isfile(lpy))
        self.assertTrue(os.path.isfile(lac))
        self.assertTrue(os.path.isfile(lnk))

        # 2. Uninstall removes all launcher artifacts + shortcut
        rc_u, du, sou, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertEqual(rc_u, 0, sou)
        self.assertFalse(os.path.exists(lcmd))
        self.assertFalse(os.path.exists(lpy))
        self.assertFalse(os.path.exists(lac))
        self.assertFalse(os.path.exists(lnk))

        # 3. Rollback on failure after launcher_shortcut cleans up launcher artifacts + shortcut
        rc_rb, drb, sorb, _ = H.run_ctl_inproc(["install", "--yes-consented"], dict(self.env, AGYCTL_FAIL_SHORTCUT="1"))
        self.assertEqual(rc_rb, 1, sorb)
        self.assertEqual(drb["state"], "rolled_back")
        self.assertFalse(os.path.exists(lcmd))
        self.assertFalse(os.path.exists(lpy))
        self.assertFalse(os.path.exists(lnk))

    def test_launcher_modes_desktop_clipboard_terminal_and_repair(self):
        self._write_fake_tools()
        rc, _d, so, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc, 0, so)

        launcher = _load_module("launcher_o2c", LAUNCHER_PY)
        proj = H.make_project()
        with open(os.path.join(proj, "REQUIREMENTS.md"), "w", encoding="utf-8") as fh:
            fh.write("# Requirements\nR1: calc\n")

        # Test cwd / folder mode -> Desktop AppUserModelID + clipboard + 3 steps + auto-detected @REQUIREMENTS.md
        old_env = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(self.env)
            os.environ["AGYCTL_DATA_DIR"] = self.data
            os.environ["AGYCTL_PROCS_JSON"] = "[]"
            os.environ["AGYCTL_BIN"] = H.AGYCTL

            clips = []
            launched = []
            lines = []
            rc1 = launcher.run_launcher(
                [proj],
                cwd=self.root,
                output_fn=lines.append,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                app_id_fn=lambda: "Claude_fake123!Claude",
                launch_fn=lambda aid: (launched.append(aid), (True, ""))[1],
            )
            self.assertEqual(rc1, 0, "\n".join(lines))
            self.assertEqual(launched, ["Claude_fake123!Claude"])
            expected_cmd = '/antigravity-dev:antigravity-dev "{}" @REQUIREMENTS.md'.format(proj)
            self.assertEqual(clips, [expected_cmd])
            joined = "\n".join(lines)
            self.assertIn("New session", joined)
            self.assertIn("Choose folder", joined)
            self.assertIn("Paste", joined)

            # Test docs/requirements-v2.md auto-detection + --req inline override
            proj2 = H.make_project()
            os.makedirs(os.path.join(proj2, "docs"), exist_ok=True)
            with open(os.path.join(proj2, "docs", "requirements-v2.md"), "w", encoding="utf-8") as fh:
                fh.write("# R1\n")
            clips.clear()
            rc2 = launcher.run_launcher(
                [], cwd=proj2, output_fn=lambda _s: None,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                app_id_fn=lambda: "Claude_fake123!Claude",
                launch_fn=lambda _a: (True, ""),
            )
            self.assertEqual(rc2, 0)
            self.assertEqual(clips[0], '/antigravity-dev:antigravity-dev "{}" @docs/requirements-v2.md'.format(proj2))

            # Test --req <file> and --req "<text>"
            req_file = os.path.join(self.root, "custom_req.md")
            with open(req_file, "w", encoding="utf-8") as fh:
                fh.write("Custom\n")
            clips.clear()
            rc3 = launcher.run_launcher(
                [proj2, "--req", req_file], cwd=self.root, output_fn=lambda _s: None,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                app_id_fn=lambda: "Claude_fake123!Claude",
                launch_fn=lambda _a: (True, ""),
            )
            self.assertEqual(rc3, 0)
            self.assertEqual(clips[0], '/antigravity-dev:antigravity-dev "{}" @{}'.format(proj2, req_file))

            git_calls = []

            def fake_git_runner(cmd, run_cwd=None):
                git_calls.append((cmd, run_cwd))
                if "init" in cmd and run_cwd:
                    os.makedirs(os.path.join(run_cwd, ".git"), exist_ok=True)
                if "clone" in cmd:
                    dest = cmd[-1]
                    os.makedirs(os.path.join(dest, ".git"), exist_ok=True)
                return subprocess.CompletedProcess(cmd, 0, "", "")

            # Test `new <name>` creates empty dir + git init
            clips.clear()
            rc4 = launcher.run_launcher(
                ["new", "fresh-app", "--req", "Build a timer"],
                cwd=self.root, output_fn=lambda _s: None,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                app_id_fn=lambda: "Claude_fake123!Claude",
                launch_fn=lambda _a: (True, ""),
                git_runner=fake_git_runner,
            )
            self.assertEqual(rc4, 0)
            new_proj = os.path.join(self.root, "fresh-app")
            self.assertTrue(os.path.isdir(os.path.join(new_proj, ".git")))
            self.assertEqual(clips[0], '/antigravity-dev:antigravity-dev "{}" Build a timer'.format(new_proj))

            # Test GitHub URL clone into remembered projects_dir (asks once, saves config.json, reuses on 2nd call)
            pdir = os.path.join(self.root, "my-projects")

            prompts = []
            def fake_in(p):
                prompts.append(p)
                return pdir

            clips.clear()
            rc5 = launcher.run_launcher(
                ["https://github.com/example/demo-repo"],
                cwd=self.root, input_fn=fake_in, output_fn=lambda _s: None,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                app_id_fn=lambda: "Claude_fake123!Claude",
                launch_fn=lambda _a: (True, ""),
                git_runner=fake_git_runner,
            )
            self.assertEqual(rc5, 0)
            self.assertEqual(len(prompts), 1)
            with open(os.path.join(self.data, "config.json"), encoding="utf-8") as fh:
                cfg_saved = json.load(fh)
            self.assertEqual(cfg_saved["projects_dir"], os.path.abspath(pdir))
            self.assertTrue(any("clone" in c[0] for c in git_calls))

            # Second run with another URL does NOT ask again
            prompts.clear()
            rc6 = launcher.run_launcher(
                ["https://github.com/example/second-repo.git"],
                cwd=self.root, input_fn=fake_in, output_fn=lambda _s: None,
                clipboard_fn=lambda _t: (True, ""),
                app_id_fn=lambda: "Claude_fake123!Claude",
                launch_fn=lambda _a: (True, ""),
                git_runner=fake_git_runner,
            )
            self.assertEqual(rc6, 0)
            self.assertEqual(prompts, [])

            # Test --terminal mode invokes claude with --settings <file> and start text
            term_calls = []
            rc7 = launcher.run_launcher(
                [proj, "--terminal", "--req", "Add tests"],
                cwd=self.root, output_fn=lambda _s: None,
                claude_runner=lambda cmd, rcwd: (term_calls.append((cmd, rcwd)), 0)[1],
            )
            self.assertEqual(rc7, 0)
            self.assertEqual(len(term_calls), 1)
            tcmd, tcwd = term_calls[0]
            self.assertEqual(tcwd, proj)
            self.assertIn("--settings", tcmd)
            s_idx = tcmd.index("--settings")
            sess_file = tcmd[s_idx + 1]
            self.assertTrue(os.path.isfile(sess_file))
            with open(sess_file, encoding="utf-8") as fh:
                sess_json = json.load(fh)
            self.assertEqual(sess_json["env"]["AGY_BIN"], os.path.join(self.data, "bin", "agy-guard.exe"))
            self.assertEqual(tcmd[-1], '/antigravity-dev:antigravity-dev "{}" Add tests'.format(proj))

            # Test antigravity-dev.cmd shim delegates `doctor --fast --json` cleanly
            lcmd = os.path.join(self.data, "bin", "antigravity-dev.cmd")
            p_shim = subprocess.run(
                ["cmd.exe", "/c", lcmd, "doctor", "--fast", "--json"],
                env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
            )
            self.assertEqual(p_shim.returncode, 0, p_shim.stdout + p_shim.stderr)
            doc_shim = json.loads(p_shim.stdout)
            self.assertTrue(doc_shim["ok"])
            # Test readiness check failure offers repair in plain words and repairs guard
            gdst = os.path.join(self.data, "bin", "agy-guard.exe")
            os.unlink(gdst)
            rep_lines = []
            rc8 = launcher.run_launcher(
                [proj, "--dry-run"],
                cwd=self.root,
                input_fn=lambda _p: "y",
                output_fn=rep_lines.append,
            )
            self.assertEqual(rc8, 0, "\n".join(rep_lines))
            self.assertTrue(os.path.isfile(gdst))
            self.assertIn("Setup repaired.", "\n".join(rep_lines))
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_desktop_restart_consent_flows(self):
        agyctl = _load_module("agyctl_o2c", H.AGYCTL)
        plugins_dir = os.path.join(self.cfg, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)
        with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "version": 2,
                "plugins": {"antigravity-dev@antigravity-dev": [{"scope": "user", "version": "0.10.0", "installedAt": "2026-12-11T01:00:00Z"}]},
            }, fh)

        stale_desktop_procs = [
            {
                "pid": 1001, "ppid": 1, "name": "Claude.exe",
                "executable_path": r"C:\Program Files\WindowsApps\Claude_18.57950.2.0_x64__fake\app\Claude.exe",
                "command_line": "Claude.exe",
                "creation_date": "2026-12-11T00:30:00Z",
            }
        ]
        fresh_desktop_procs = [
            {
                "pid": 3001, "ppid": 1, "name": "Claude.exe",
                "executable_path": r"C:\Program Files\WindowsApps\Claude_18.57950.2.0_x64__fake\app\Claude.exe",
                "command_line": "Claude.exe",
                "creation_date": "2026-12-11T02:00:00Z",
            }
        ]

        import argparse
        args_ns = argparse.Namespace(data_dir=self.data, settings=self.settings)

        old_env = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(self.env)
            os.environ["AGYCTL_DESKTOP_RELAUNCH_WAIT_SECONDS"] = "0"

            # 1. Blocked when agy-guard is active -> never closes or relaunches
            active_guard_procs = stale_desktop_procs + [
                {"pid": 5555, "ppid": 1, "name": "agy-guard.exe", "executable_path": "agy-guard.exe", "command_line": "agy-guard.exe", "creation_date": "2026-12-11T01:10:00Z"}
            ]
            out_lines = []
            closed = []
            launched = []
            res1, rc1 = agyctl.desktop_restart_flow(
                args_ns,
                procs_fn=lambda: active_guard_procs,
                app_id_fn=lambda: "Claude_fake!Claude",
                close_fn=lambda pids: (closed.append(pids), (True, ""))[1],
                launch_fn=lambda aid: (launched.append(aid), (True, ""))[1],
                input_fn=lambda _p: "y",
                output_fn=out_lines.append,
            )
            self.assertEqual(rc1, 3)
            self.assertEqual(res1["action"], "blocked_active_run")
            self.assertEqual(closed, [])
            self.assertEqual(launched, [])

            # 2. Blocked when a real project supervisor lock is held by a live session
            lock_proj = H.make_project()
            try:
                lock_dir = os.path.join(lock_proj, ".agent-runs", "antigravity-dev")
                os.makedirs(lock_dir, exist_ok=True)
                with open(os.path.join(lock_dir, "supervisor.lock"), "w", encoding="utf-8") as fh:
                    json.dump({
                        "schema": 1,
                        "project": lock_proj,
                        "owner": {
                            "pid": 1001,
                            "name": "Claude.exe",
                            "creation_date": "2026-12-11T00:30:00Z",
                            "creation_ts": agyctl.parse_iso_utc("2026-12-11T00:30:00Z"),
                            "kind": "claude_ancestor",
                        },
                        "acquired_utc": "2026-12-11T00:35:00Z",
                        "heartbeat_utc": "2026-12-11T00:35:00Z",
                    }, fh)
                with open(os.path.join(self.data, "projects.json"), "w", encoding="utf-8") as fh:
                    json.dump({"schema": 1, "projects": [{"path": lock_proj, "last_used_utc": "2026-12-11T00:35:00Z"}]}, fh)
                res2, rc2 = agyctl.desktop_restart_flow(
                    args_ns, procs_fn=lambda: stale_desktop_procs,
                    close_fn=lambda pids: (closed.append(pids), (True, ""))[1],
                    launch_fn=lambda aid: (launched.append(aid), (True, ""))[1],
                    input_fn=lambda _p: "y", output_fn=lambda _s: None,
                )
                self.assertEqual(rc2, 3)
                self.assertEqual(res2["action"], "blocked_active_run")
                self.assertTrue(any("live supervisor lock" in r for r in res2["reasons"]))
            finally:
                os.unlink(os.path.join(lock_dir, "supervisor.lock"))
                with open(os.path.join(self.data, "projects.json"), "w", encoding="utf-8") as fh:
                    json.dump({"schema": 1, "projects": []}, fh)
                H.rmtree(lock_proj)

            # 3. Declined (y/N -> n) -> never closes or relaunches
            prompts = []
            res3, rc3 = agyctl.desktop_restart_flow(
                args_ns, procs_fn=lambda: stale_desktop_procs,
                close_fn=lambda pids: (closed.append(pids), (True, ""))[1],
                launch_fn=lambda aid: (launched.append(aid), (True, ""))[1],
                input_fn=lambda p: (prompts.append(p), "n")[1],
                output_fn=lambda _s: None,
            )
            self.assertEqual(rc3, 0)
            self.assertEqual(res3["action"], "declined")
            self.assertIn("reopened from the sidebar", prompts[0])
            self.assertEqual(closed, [])

            # 4. Consent yes -> CloseMainWindow -> closed -> relaunches via AppUserModelID -> re-checked
            state_seq = [stale_desktop_procs, stale_desktop_procs, [], fresh_desktop_procs]
            idx = {"i": 0}
            def seq_procs():
                cur = state_seq[min(idx["i"], len(state_seq) - 1)]
                idx["i"] += 1
                return cur

            res4, rc4 = agyctl.desktop_restart_flow(
                args_ns,
                procs_fn=seq_procs,
                app_id_fn=lambda: "Claude_fake!Claude",
                close_fn=lambda pids: (closed.append(pids), (True, ""))[1],
                launch_fn=lambda aid: (launched.append(aid), (True, ""))[1],
                input_fn=lambda _p: "y",
                output_fn=lambda _s: None,
                wait_seconds=1.0,
                poll_seconds=0.01,
            )
            self.assertEqual(rc4, 0)
            self.assertEqual(res4["action"], "restarted")
            self.assertEqual(closed, [[1001]])
            self.assertEqual(launched, ["Claude_fake!Claude"])
            self.assertFalse(res4["desktop_status"]["restart_required"])

            # 5. Still running after wait timeout -> never kills; asks user to quit from tray icon + press Enter
            tray_lines = []
            tray_state = {"after_enter": False, "after_launch": False}

            def tray_procs():
                if tray_state["after_launch"]:
                    return fresh_desktop_procs
                if tray_state["after_enter"]:
                    return []
                return stale_desktop_procs

            def tray_input(prompt_text=""):
                if prompt_text:
                    return "y"
                tray_state["after_enter"] = True
                return ""

            def tray_launch(aid):
                launched.append(aid)
                tray_state["after_launch"] = True
                return True, ""

            launched.clear()
            res5, rc5 = agyctl.desktop_restart_flow(
                args_ns,
                procs_fn=tray_procs,
                app_id_fn=lambda: "Claude_fake!Claude",
                close_fn=lambda _p: (True, ""),
                launch_fn=tray_launch,
                input_fn=tray_input,
                output_fn=tray_lines.append,
                wait_seconds=0.02,
                poll_seconds=0.01,
            )
            self.assertEqual(rc5, 0)
            self.assertEqual(res5["action"], "restarted")
            self.assertIn("tray icon", "\n".join(tray_lines).lower())
            self.assertEqual(launched, ["Claude_fake!Claude"])
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_skill_ux_and_onboarding_docs(self):
        with open(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "SKILL.md"), encoding="utf-8") as fh:
            skill = fh.read()
        self.assertIn("plain language", skill)
        self.assertIn("ask consent ONCE", skill)
        self.assertIn("scope", skill)
        self.assertIn("iteration budget", skill)

        with open(os.path.join(H.REPO_ROOT, "docs", "onboarding", "0.10", "DECISIONS.md"), encoding="utf-8") as fh:
            dec = fh.read()
        self.assertIn("O2b audit (supervisor, 2026-12-11): NOT VERIFIED.", dec)
        self.assertIn("AUD-O2b-06", dec)

        with open(os.path.join(H.REPO_ROOT, "docs", "onboarding", "0.10", "DESKTOP.md"), encoding="utf-8") as fh:
            desk = fh.read()
        self.assertIn("HKCU\\Software\\Classes\\claude", desk)
        self.assertIn("AppUserModelID", desk)

        with open(os.path.join(H.REPO_ROOT, "docs", "onboarding", "0.10", "INSTALLER.md"), encoding="utf-8") as fh:
            inst_doc = fh.read()
        self.assertIn("16 steps", inst_doc)
        self.assertIn("irm", inst_doc)

        with open(os.path.join(H.REPO_ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        self.assertIn("irm ", readme)
        self.assertIn("| iex", readme)

    def test_dashboard_launcher_optional_shortcut_and_user_guide(self):
        # 1. Without --dashboard-shortcut consent, Antigravity Dev Dashboard.lnk is NOT created
        rc1, d1, so1, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc1, 0, so1)
        dash_lnk = os.path.join(self.start_menu, "Antigravity Dev Dashboard.lnk")
        self.assertFalse(os.path.exists(dash_lnk), "Dashboard shortcut must require consent")

        # 2. Repair with --dashboard-shortcut creates Antigravity Dev Dashboard.lnk via WScript.Shell (no admin)
        rc2, d2, so2, _ = H.run_ctl_inproc(["repair", "--yes", "--dashboard-shortcut"], self.env)
        self.assertEqual(rc2, 0, so2)
        self.assertTrue(os.path.isfile(dash_lnk), "Dashboard shortcut must be created when consented")

        # Verify shortcut targets antigravity-dev.cmd with 'dashboard' arguments
        ps_check = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$s = $ws.CreateShortcut($env:AGY_CHK_LNK); "
            "Write-Output ($s.TargetPath + '|' + $s.Arguments)"
        )
        cp = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_check],
            env=dict(self.env, AGY_CHK_LNK=dash_lnk),
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("antigravity-dev.cmd|dashboard", cp.stdout.strip())

        # 3. Uninstall removes Antigravity Dev Dashboard.lnk cleanly
        rc_u, du, sou, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertEqual(rc_u, 0, sou)
        self.assertEqual(du.get("dashboard_shortcut_removed"), dash_lnk)
        self.assertFalse(os.path.exists(dash_lnk))

        # 4. antigravity-dev dashboard in tools/launcher.py delegates to agyctl.py dashboard
        launcher = _load_module("launcher_dash", LAUNCHER_PY)
        ctl_calls = []
        old_env = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(self.env)
            os.environ["AGYCTL_DATA_DIR"] = self.data
            os.environ["AGYCTL_BIN"] = H.AGYCTL
            rc_l = launcher.run_launcher(
                ["dashboard", "--no-browser", "--port", "0"],
                cwd=self.root,
                ctl_runner=lambda cmd: (ctl_calls.append(cmd), 0)[1],
            )
            self.assertEqual(rc_l, 0)
            self.assertEqual(len(ctl_calls), 1)
            self.assertIn("dashboard", ctl_calls[0])
            self.assertIn("--no-browser", ctl_calls[0])
            self.assertIn("--data-dir", ctl_calls[0])
            self.assertIn(self.data, ctl_calls[0])
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        # 5. docs/dashboard/USER-GUIDE.md documents how to open, views, quality labels, privacy, limits
        ug_path = os.path.join(H.REPO_ROOT, "docs", "dashboard", "USER-GUIDE.md")
        self.assertTrue(os.path.isfile(ug_path))
        with open(ug_path, "r", encoding="utf-8") as fh:
            ug = fh.read()
        for needle in (
            "agyctl dashboard",
            "antigravity-dev dashboard",
            "Models",
            "Efficiency",
            "Quality",
            "measured",
            "unavailable",
            "127.0.0.1",
            "VERIFIED by Claude",
        ):
            self.assertIn(needle, ug)

    def test_repair_yes_tty_outputs_single_json_and_skips_shortcut(self):
        # First install with consent
        rc_i, _di, soi, _ = H.run_ctl_inproc(["install", "--yes-consented"], self.env)
        self.assertEqual(rc_i, 0, soi)
        dash_lnk = os.path.join(self.start_menu, "Antigravity Dev Dashboard.lnk")
        self.assertFalse(os.path.exists(dash_lnk))

        # Simulate interactive TTY stdin during `repair --yes` (including stale Desktop proc)
        script = (
            "import io, json, os, sys\n"
            f"sys.path.insert(0, os.path.dirname({H.AGYCTL!r}))\n"
            "import agyctl\n"
            "class FakeTTY(io.StringIO):\n"
            "    def isatty(self): return True\n"
            "sys.stdin = FakeTTY('y\\ny\\n')\n"
            "sys.exit(agyctl.main(['repair', '--yes']))\n"
        )
        tty_env = dict(self.env, AGYCTL_PROCS_JSON=json.dumps([
            {"pid": 1001, "ppid": 1, "name": "Claude.exe", "executable_path": "Claude.exe",
             "command_line": "Claude.exe", "creation_date": "2020-01-01T00:00:00Z"}
        ]))
        cp = subprocess.run(
            [sys.executable, "-B", "-c", script],
            env=tty_env, capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        rep = json.loads(cp.stdout)
        self.assertTrue(rep.get("ok"), rep)
        self.assertFalse(os.path.exists(dash_lnk), "plain repair --yes must never create dashboard shortcut")

        # Interactive `repair` (no --yes) on a TTY must send human prompts to stderr, never stdout
        script_int = (
            "import io, json, os, sys\n"
            f"sys.path.insert(0, os.path.dirname({H.AGYCTL!r}))\n"
            "import agyctl\n"
            "class FakeTTY(io.StringIO):\n"
            "    def isatty(self): return True\n"
            "sys.stdin = FakeTTY('n\\nn\\n')\n"
            "sys.exit(agyctl.main(['repair']))\n"
        )
        cp_int = subprocess.run(
            [sys.executable, "-B", "-c", script_int],
            env=self.env, capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(cp_int.returncode, 0, cp_int.stdout + cp_int.stderr)
        rep_int = json.loads(cp_int.stdout)
        self.assertTrue(rep_int.get("ok"), rep_int)
        self.assertIn("Antigravity Dev Dashboard", cp_int.stderr)
        self.assertFalse(os.path.exists(dash_lnk))


if __name__ == "__main__":
    unittest.main()
