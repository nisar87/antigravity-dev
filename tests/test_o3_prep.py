"""SIMULATED: O3-prep tests for -ArchivePath, winget-missing fallback, make_release, sandbox kit, and collect_evidence.py."""

import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import helpers as H
import test_o2b_installer as o2b

COLLECT_EVIDENCE = os.path.join(H.REPO_ROOT, "tools", "collect_evidence.py")
MAKE_RELEASE = os.path.join(H.REPO_ROOT, "tools", "make_release.py")
WSB_PATH = os.path.join(H.REPO_ROOT, "tools", "sandbox", "antigravity-dev.wsb")


class SimulatedO3InstallerArchiveTests(unittest.TestCase):
    """SIMULATED: install.ps1 -ArchivePath and winget-missing fallback tests."""

    @classmethod
    def setUpClass(cls):
        o2b.SimulatedO2bInstallerTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        o2b.SimulatedO2bInstallerTests.tearDownClass()

    def setUp(self):
        self.fx = o2b.SimulatedO2bInstallerTests("test_install_ps1_syntax_length_and_safety")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_archive_path_matching_proceeds_to_agyctl_install(self):
        zip_path, _dist_ps1 = self.fx._build_release_fixture()
        ps1_path = self.fx._build_test_installer(zip_path)
        self.fx._populate_fake_tools()

        p = self.fx._run_ps1(ps1_path, extra_args=["-Yes", "-ArchivePath", zip_path])
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.fx.data, "install", "journal.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.fx.data, "bin", "agy-guard.exe")))
        self.assertTrue(os.path.isfile(self.fx.settings))

    def test_archive_path_mismatch_aborts_before_any_change(self):
        zip_path, _dist_ps1 = self.fx._build_release_fixture()
        ps1_path = self.fx._build_test_installer(zip_path)
        self.fx._populate_fake_tools()

        bad_zip = os.path.join(self.fx.root, "tampered-local.zip")
        shutil.copyfile(zip_path, bad_zip)
        with open(bad_zip, "ab") as fh:
            fh.write(b"tampered")

        p = self.fx._run_ps1(ps1_path, extra_args=["-Yes", "-ArchivePath", bad_zip])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("SHA-256 mismatch", p.stdout + p.stderr)
        self.assertFalse(os.path.exists(self.fx.settings))
        self.assertFalse(os.path.exists(os.path.join(self.fx.data, "install", "journal.json")))
        self.assertFalse(os.path.exists(os.path.join(self.fx.data, "bin", "agy-guard.exe")))

    def test_winget_missing_plain_language_fallback(self):
        zip_path, _dist_ps1 = self.fx._build_release_fixture()
        ps1_path = self.fx._build_test_installer(zip_path)
        self.fx._populate_fake_tools(include=("claude", "python"))

        p = self.fx._run_ps1(
            ps1_path,
            extra_args=["-Yes", "-ArchivePath", zip_path],
            env_overrides={"AGYINST_FORCE_NO_WINGET": "1"},
        )
        self.assertNotEqual(p.returncode, 0)
        out = p.stdout + "\n" + p.stderr
        self.assertIn("App Installer", out)
        self.assertIn("Git", out)
        self.assertIn("Antigravity CLI", out)
        self.assertIn("Claude Desktop", out)
        self.assertFalse(os.path.exists(self.fx.settings))


class SimulatedO3PrepToolsTests(unittest.TestCase):
    """SIMULATED: make_release.py tag build, sandbox .wsb validation, and collect_evidence.py."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="o3prep-test-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_make_release_tag_rc1_outputs_and_strips_hooks(self):
        out_dir = os.path.join(self.tmp, "dist")
        p = subprocess.run(
            [sys.executable, "-B", MAKE_RELEASE, "--tag", "v0.10.0-rc1", "--output-dir", out_dir],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        zip_path = os.path.join(out_dir, "antigravity-dev-v0.10.0-rc1.zip")
        ps1_path = os.path.join(out_dir, "install.ps1")
        sums_path = os.path.join(out_dir, "SHA256SUMS")
        self.assertTrue(os.path.isfile(zip_path))
        self.assertTrue(os.path.isfile(ps1_path))
        self.assertTrue(os.path.isfile(sums_path))

        with open(ps1_path, "r", encoding="utf-8") as fh:
            ps1_text = fh.read()
        self.assertNotIn("AGYINST_", ps1_text)
        self.assertIn("[string]$ArchivePath = \"\"", ps1_text)

        zip_sha = hashlib.sha256(open(zip_path, "rb").read()).hexdigest()
        ps1_sha = hashlib.sha256(open(ps1_path, "rb").read()).hexdigest()
        self.assertIn(zip_sha, ps1_text)
        with open(sums_path, "r", encoding="utf-8") as fh:
            sums_text = fh.read()
        self.assertIn(f"{zip_sha}  antigravity-dev-v0.10.0-rc1.zip", sums_text)
        self.assertIn(f"{ps1_sha}  install.ps1", sums_text)

    def test_make_release_excludes_dev_artifacts_and_uses_allowlist(self):
        out_dir = os.path.join(self.tmp, "dist-allow")
        p = subprocess.run(
            [sys.executable, "-B", MAKE_RELEASE, "--tag", "v0.11.0-rc1", "--output-dir", out_dir],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        zip_path = os.path.join(out_dir, "antigravity-dev-v0.11.0-rc1.zip")
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
        prefix = "antigravity-dev-0.11.0-rc1/"
        rels = [n[len(prefix):] if n.startswith(prefix) else n for n in names]
        for bad_prefix in (".agent-runs/", "sandbox-evidence/", "dist/", "docs/evidence/real/", "tests/"):
            self.assertFalse(
                any(r.startswith(bad_prefix) for r in rels),
                f"Archive must not contain {bad_prefix} entries",
            )
        self.assertFalse(any(r.endswith("-report.md") and ".agent-runs" in r for r in rels))
        for expected in (
            "install.ps1",
            "README.md",
            "LICENSE",
            "CHANGELOG.md",
            ".claude-plugin/marketplace.json",
            "plugins/antigravity-dev/tools/agyctl.py",
            "tools/launcher.py",
            "docs/USER-GUIDE.md",
        ):
            self.assertIn(expected, rels, f"Archive missing expected entry: {expected}")

    def test_sandbox_wsb_structure_and_no_autoinstall(self):
        self.assertTrue(os.path.isfile(WSB_PATH))
        tree = ET.parse(WSB_PATH)
        root = tree.getroot()
        self.assertEqual(root.findtext("Networking"), "Enable")
        folders = root.findall("./MappedFolders/MappedFolder")
        by_target = {f.findtext("SandboxFolder"): f for f in folders}
        self.assertIn(r"C:\agd", by_target)
        self.assertEqual(by_target[r"C:\agd"].findtext("ReadOnly"), "true")
        self.assertIn(r"C:\evidence", by_target)
        self.assertEqual(by_target[r"C:\evidence"].findtext("ReadOnly"), "false")
        logon_cmd = root.findtext("./LogonCommand/Command") or ""
        self.assertIn("-ArchivePath", logon_cmd)
        self.assertNotIn("-Yes", logon_cmd)

    def test_collect_evidence_redacts_and_filters_secrets(self):
        home = os.path.abspath(os.path.expanduser("~"))
        user = os.environ.get("USERNAME") or getpass.getuser()
        data_dir = os.path.join(self.tmp, "data")
        claude_dir = os.path.join(self.tmp, "claude")
        out_dir = os.path.join(self.tmp, "evidence-out")
        os.makedirs(os.path.join(data_dir, "install"), exist_ok=True)
        os.makedirs(os.path.join(data_dir, "guard-runs"), exist_ok=True)
        os.makedirs(os.path.join(claude_dir, "plugins"), exist_ok=True)

        with open(os.path.join(data_dir, "install", "journal.json"), "w", encoding="utf-8") as fh:
            json.dump({"state": "completed", "path": os.path.join(home, ".antigravity-dev")}, fh)
        with open(os.path.join(data_dir, "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"last_project": os.path.join(home, "proj"), "owner": user}, fh)
        with open(os.path.join(data_dir, "guard-runs", "run1.json"), "w", encoding="utf-8") as fh:
            json.dump({"state": "exited", "exit_code": 0, "cwd": os.path.join(home, "demo")}, fh)

        with open(os.path.join(claude_dir, "plugins", "installed_plugins.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "version": 2,
                "plugins": {
                    "antigravity-dev@antigravity-dev": [{"installPath": os.path.join(home, ".claude", "x")}],
                    "agent-delegation@agent-delegation-mcp": [{"version": "1.13.2"}],
                    "unrelated-secret@other": [{"token": "sk-" + "ant-shouldnotappear123"}],
                },
            }, fh)
        with open(os.path.join(claude_dir, "plugins", "known_marketplaces.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "antigravity-dev": {"installLocation": os.path.join(home, "mkt")},
                "agent-delegation-mcp": {"source": {"source": "github"}},
                "private-mkt": {"source": {"token": "ghp" + "_secret1234567890abcd"}},
            }, fh)
        with open(os.path.join(claude_dir, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "apiKeyHelper": "echo " + "sk-" + "ant-verysecret12345",
                "permissions": {"allow": ["Bash(*)"]},
                "env": {
                    "AGY_BIN": os.path.join(home, ".antigravity-dev", "bin", "agy-guard.exe"),
                    "MCP_TIMEOUT": "60000",
                    "OTHER_SECRET_KEY": "sk-" + "ant-verysecret12345",
                },
            }, fh)

        env = H.clean_env({
            "AGYCTL_DATA_DIR": data_dir,
            "CLAUDE_CONFIG_DIR": claude_dir,
        })
        p = subprocess.run(
            [sys.executable, "-B", COLLECT_EVIDENCE, "--out", out_dir, "--name", "S1", "--data-dir", data_dir, "--claude-config-dir", claude_dir],
            cwd=H.REPO_ROOT, env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)

        kv = dict(line.split("=", 1) for line in p.stdout.strip().splitlines() if "=" in line)
        bundle_dir = kv["bundle_dir"]
        zip_path = kv["zip"]
        sums_path = kv["sha256sums"]
        self.assertTrue(os.path.isdir(bundle_dir))
        self.assertTrue(os.path.isfile(zip_path))
        self.assertTrue(os.path.isfile(sums_path))

        # Verify outer SHA256SUMS
        zip_sha = hashlib.sha256(open(zip_path, "rb").read()).hexdigest()
        with open(sums_path, "r", encoding="utf-8") as fh:
            self.assertIn(zip_sha, fh.read())

        # Verify zip contents and inner SHA256SUMS
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
        self.assertTrue(any(n.endswith("/SHA256SUMS") for n in names))
        self.assertTrue(any(n.endswith("/manual-interaction-log.md") for n in names))

        # Verify filtered settings and plugins
        sm = json.load(open(os.path.join(bundle_dir, "settings_managed.json"), encoding="utf-8"))
        self.assertEqual(sorted(sm["env"].keys()), ["AGY_BIN", "MCP_TIMEOUT"])
        self.assertNotIn("apiKeyHelper", sm)
        self.assertNotIn("permissions", sm)

        ip = json.load(open(os.path.join(bundle_dir, "installed_plugins.json"), encoding="utf-8"))
        self.assertNotIn("unrelated-secret@other", ip["plugins"])
        self.assertIn("antigravity-dev@antigravity-dev", ip["plugins"])

        km = json.load(open(os.path.join(bundle_dir, "known_marketplaces.json"), encoding="utf-8"))
        self.assertNotIn("private-mkt", km)
        self.assertIn("antigravity-dev", km)

        # Verify redaction across all JSON files in bundle_dir
        for root, _dirs, files in os.walk(bundle_dir):
            for fname in files:
                if fname.endswith(".json"):
                    txt = open(os.path.join(root, fname), encoding="utf-8").read()
                    self.assertNotIn(home, txt, f"Unredacted home in {fname}")
                    if len(user) >= 2:
                        self.assertNotIn(user, txt, f"Unredacted user in {fname}")
                    self.assertNotIn("sk-" + "ant-", txt, f"Secret leaked in {fname}")
                    self.assertNotIn("ghp" + "_", txt, f"Token leaked in {fname}")

    def test_make_wsb_resolves_paths_creates_evidence_and_is_gitignored(self):
        fake_repo = os.path.join(self.tmp, "repo")
        os.makedirs(fake_repo, exist_ok=True)
        out_wsb = os.path.join(fake_repo, "antigravity-dev.wsb")
        make_wsb = os.path.join(H.REPO_ROOT, "tools", "sandbox", "make_wsb.py")
        p = subprocess.run(
            [sys.executable, "-B", make_wsb, "--repo-root", fake_repo, "--output", out_wsb],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.isfile(out_wsb))
        self.assertTrue(os.path.isdir(os.path.join(fake_repo, "sandbox-evidence")))
        tree = ET.parse(out_wsb)
        folders = {f.findtext("SandboxFolder"): f.findtext("HostFolder") for f in tree.findall("./MappedFolders/MappedFolder")}
        self.assertEqual(folders[r"C:\agd"], os.path.join(fake_repo, "dist"))
        self.assertEqual(folders[r"C:\evidence"], os.path.join(fake_repo, "sandbox-evidence"))
        # Tracked template keeps placeholder
        with open(WSB_PATH, "r", encoding="utf-8") as fh:
            self.assertIn(r"C:\path\to\antigravity-dev-plugin", fh.read())
        # Generated root antigravity-dev.wsb is gitignored
        gi = subprocess.run(
            ["git", "check-ignore", "-q", "antigravity-dev.wsb"],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(gi.returncode, 0)

    def test_launcher_where_delegates_to_agyctl(self):
        import importlib.util
        launcher_path = os.path.join(H.REPO_ROOT, "tools", "launcher.py")
        spec = importlib.util.spec_from_file_location("launcher_where_test", launcher_path)
        launcher_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher_mod)

        data_dir = os.path.join(self.tmp, "data-where")
        os.makedirs(data_dir, exist_ok=True)
        ctl_calls = []
        old_env = os.environ.copy()
        try:
            os.environ["AGYCTL_TEST"] = "1"
            os.environ["AGYCTL_BIN"] = H.AGYCTL
            os.environ["AGYCTL_DATA_DIR"] = data_dir
            rc = launcher_mod.run_launcher(
                ["where"],
                cwd=H.REPO_ROOT,
                ctl_runner=lambda cmd: (ctl_calls.append(cmd), 0)[1],
            )
            self.assertEqual(rc, 0)
            self.assertEqual(len(ctl_calls), 1)
            self.assertIn("where", ctl_calls[0])
            self.assertIn("--data-dir", ctl_calls[0])
            self.assertIn(data_dir, ctl_calls[0])
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_documented_install_commands_bypass_execution_policy(self):
        doc_paths = [
            "README.md",
            "docs/onboarding/0.10/INSTALLER.md",
            "docs/onboarding/0.10/O3-CHECKLIST.md",
            "docs/onboarding/0.10/O3-TEST-PLAN.md",
            "tools/sandbox/README.md",
            "tools/sandbox/antigravity-dev.wsb",
        ]
        bypass_rx = re.compile(
            r"powershell(?:\.exe)?\s+-NoProfile\s+-ExecutionPolicy\s+Bypass\s+-File\s+\S*install\.ps1",
            re.I,
        )
        amp_rx = re.compile(r"(?:^|\s|`|')&\s+\S*install\.ps1", re.I)
        bare_dot_rx = re.compile(r"`\.\\install\.ps1`")
        for rel in doc_paths:
            full = os.path.join(H.REPO_ROOT, rel)
            with open(full, "r", encoding="utf-8") as fh:
                txt = fh.read()
            self.assertRegex(txt, bypass_rx, f"Missing process-scoped Bypass -File command in {rel}")
            self.assertIsNone(amp_rx.search(txt), f"Blocked '& ...install.ps1' form found in {rel}")
            self.assertIsNone(bare_dot_rx.search(txt), f"Blocked bare '.\\install.ps1' form found in {rel}")

        for rel in ("README.md", "docs/onboarding/0.10/INSTALLER.md"):
            with open(os.path.join(H.REPO_ROOT, rel), "r", encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn(
                "irm https://github.com/nisar87/antigravity-dev/releases/latest/download/install.ps1 | iex",
                txt,
            )

        # Verify make_wsb LogonCommand emits the Bypass -File form and NOT '& ...install.ps1'
        fake_repo = os.path.join(self.tmp, "repo-wsb-cmd")
        os.makedirs(fake_repo, exist_ok=True)
        out_wsb = os.path.join(fake_repo, "antigravity-dev.wsb")
        make_wsb = os.path.join(H.REPO_ROOT, "tools", "sandbox", "make_wsb.py")
        pw = subprocess.run(
            [sys.executable, "-B", make_wsb, "--repo-root", fake_repo, "--output", out_wsb],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(pw.returncode, 0, pw.stdout + pw.stderr)
        logon_cmd = ET.parse(out_wsb).getroot().findtext("./LogonCommand/Command") or ""
        self.assertRegex(logon_cmd, bypass_rx)
        self.assertNotIn("& C:\\agd\\install.ps1", logon_cmd)

        # Verify default Restricted execution policy blocks '& install.ps1' while documented Bypass -File works
        inst_path = os.path.join(H.REPO_ROOT, "install.ps1")
        p_restricted = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Restricted", "-Command", f"& '{inst_path}' -DryRun"],
            cwd=H.REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(p_restricted.returncode, 0, "Expected Restricted policy to block '& install.ps1'")

        p_bypass = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", inst_path, "-DryRun"],
            cwd=H.REPO_ROOT, env=H.clean_env(), capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_bypass.returncode, 0, p_bypass.stdout + p_bypass.stderr)
        self.assertIn("Dry-run complete", p_bypass.stdout)
