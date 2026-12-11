"""SIMULATED: CI workflow invariants, privacy_scan, shims, and registry-safety guards."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import helpers as H

CI_DIR = os.path.join(H.REPO_ROOT, "tests", "ci")
WORKFLOW_PATH = os.path.join(H.REPO_ROOT, ".github", "workflows", "rc-verification.yml")


class SimulatedCIHarnessTests(unittest.TestCase):
    """SIMULATED: validate CI workflow hardening, privacy scanner, shims, and HKCU safety guard."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ci-harness-test-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_rc_verification_workflow_hardening_and_jobs(self):
        self.assertTrue(os.path.isfile(WORKFLOW_PATH))
        txt = open(WORKFLOW_PATH, "r", encoding="utf-8").read()
        self.assertIn("ci/**", txt)
        self.assertIn("workflow_dispatch", txt)
        self.assertIn("permissions:\n  contents: read", txt.replace("\r\n", "\n"))
        self.assertNotIn("secrets.", txt)
        self.assertIn("[windows-2022, windows-2025]", txt)

        uses_lines = re.findall(r"uses:\s*([^\s#]+)", txt)
        self.assertGreaterEqual(len(uses_lines), 14)
        for ref in uses_lines:
            self.assertRegex(
                ref,
                r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}$",
                f"Action must be pinned to 40-char SHA: {ref}",
            )

        for job_id in ("privacy-scan", "regression", "guard", "fresh-install", "upgrade", "recovery", "dashboard"):
            self.assertRegex(txt, rf"(?m)^  {re.escape(job_id)}:\s*$")
            self.assertIn(f"ci-evidence/{job_id}", txt)
        self.assertIn("fetch-depth: 0", txt)

    def test_privacy_scan_detects_tokens_emails_and_home_paths(self):
        if CI_DIR not in sys.path:
            sys.path.insert(0, CI_DIR)
        import privacy_scan  # noqa: E402

        clean_dir = os.path.join(self.tmp, "clean")
        os.makedirs(clean_dir, exist_ok=True)
        with open(os.path.join(clean_dir, "ok.txt"), "w", encoding="utf-8") as fh:
            fh.write("hello <home> <user>\n")
        res_clean = privacy_scan.scan_tree(clean_dir)
        self.assertTrue(res_clean["ok"], res_clean)

        dirty_dir = os.path.join(self.tmp, "dirty")
        os.makedirs(dirty_dir, exist_ok=True)
        with open(os.path.join(dirty_dir, "bad.txt"), "w", encoding="utf-8") as fh:
            fh.write("tok=" + "sk-" + "ant-fake1234567890\n")
            fh.write("mail=alice.person" + "@contoso-corp.com\n")
            fh.write("path=C:\\" + "Users\\RealPerson\\secret\n")
        res_dirty = privacy_scan.scan_tree(dirty_dir)
        self.assertFalse(res_dirty["ok"])
        kinds = {h["kind"] for h in res_dirty["hits"]}
        self.assertIn("anthropic_key", kinds)
        self.assertIn("windows_user_path", kinds)
        self.assertTrue(any(k.startswith("email:") for k in kinds))

    def test_ci_shims_record_and_emulate_cli(self):
        shims = os.path.join(CI_DIR, "shims")
        logs = os.path.join(self.tmp, "logs")
        state = os.path.join(self.tmp, "state")
        cfg = os.path.join(self.tmp, "cfg")
        mkt = os.path.join(self.tmp, "mkt")
        os.makedirs(os.path.join(mkt, ".claude-plugin"), exist_ok=True)
        with open(os.path.join(mkt, ".claude-plugin", "marketplace.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "antigravity-dev"}, fh)
        os.makedirs(os.path.join(mkt, "plugins", "antigravity-dev", ".claude-plugin"), exist_ok=True)
        with open(os.path.join(mkt, "plugins", "antigravity-dev", ".claude-plugin", "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "antigravity-dev", "version": "0.9.0"}, fh)

        env = H.clean_env({
            "PATH": shims + os.pathsep + os.environ.get("PATH", ""),
            "AGY_CI_PYTHON": sys.executable,
            "AGY_CI_SHIM_LOG_DIR": logs,
            "AGY_CI_SHIM_STATE_DIR": state,
            "CLAUDE_CONFIG_DIR": cfg,
        })

        p_u = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "agy.cmd"), "usage", "--json"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(p_u.returncode, 0, p_u.stderr)
        self.assertEqual(json.loads(p_u.stdout)["status"], "SUCCESS")

        p_m = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "agy.cmd"), "models"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(p_m.returncode, 0, p_m.stderr)
        self.assertIn("gemini-4-hydrogen-medium", p_m.stdout)

        p_w1 = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "winget.cmd"), "list", "--id", "Anthropic.Claude"], env=env, capture_output=True, text=True, check=False)
        self.assertNotEqual(p_w1.returncode, 0)
        p_w2 = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "winget.cmd"), "install", "--id", "Anthropic.Claude", "--version", "18.57950.2"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(p_w2.returncode, 0)
        p_w3 = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "winget.cmd"), "list", "--id", "Anthropic.Claude"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(p_w3.returncode, 0)

        p_c1 = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "claude.cmd"), "plugin", "marketplace", "add", mkt], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(p_c1.returncode, 0, p_c1.stderr)
        p_c2 = subprocess.run(["cmd.exe", "/c", os.path.join(shims, "claude.cmd"), "plugin", "install", "antigravity-dev@antigravity-dev", "--scope", "user", "-y"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(p_c2.returncode, 0, p_c2.stderr)
        self.assertTrue(os.path.isdir(os.path.join(cfg, "plugins", "cache", "antigravity-dev", "antigravity-dev", "0.9.0")))

    def test_job_upgrade_refuses_real_registry_outside_ci(self):
        env = H.clean_env()
        env.pop("CI", None)
        env.pop("GITHUB_ACTIONS", None)
        p = subprocess.run(
            [sys.executable, "-B", os.path.join(CI_DIR, "job_upgrade.py")],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn("CI=true and GITHUB_ACTIONS=true", p.stdout)


if __name__ == "__main__":
    unittest.main()
