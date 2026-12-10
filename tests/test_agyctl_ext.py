"""SIMULATED: agyctl milestone-1 commands against throwaway settings/data dirs, mock agy and fake winget.
No real agy dispatch, no real ~/.claude, no winget install."""

import json
import os
import subprocess
import sys
import unittest

import helpers as H

FAKE_WINGET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_winget.py")


class SimulatedSetupTests(unittest.TestCase):
    """SIMULATED: setup / uninstall / ensure / doctor / models / install-deps / login."""

    def setUp(self):
        self.data = H.new_dir("sdata")
        self.settings = os.path.join(self.data, "cfg", "settings.json")
        os.makedirs(os.path.dirname(self.settings))
        self.env = H.ctl_env(self.data, self.settings)

    def tearDown(self):
        H.rmtree(self.data)

    def write_settings(self, obj_or_text):
        with open(self.settings, "w", encoding="utf-8") as fh:
            fh.write(obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text, indent=2))

    def read_settings(self):
        with open(self.settings, encoding="utf-8") as fh:
            return json.load(fh)

    def test_setup_merges_only_managed_keys_and_is_idempotent(self):
        orig = {"theme": "dark", "env": {"OTHER": "1", "MCP_TIMEOUT": "5"}, "enabledPlugins": {"x@y": True}}
        self.write_settings(orig)
        rc, d, so, _ = H.run_ctl(["setup", "--dry-run"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(self.read_settings(), orig, "dry-run must not write")
        rc, d, so, _ = H.run_ctl(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["changed"])
        self.assertTrue(os.path.isfile(d["backup"]))
        s = self.read_settings()
        self.assertEqual(s["theme"], "dark")
        self.assertEqual(s["enabledPlugins"], {"x@y": True})
        self.assertEqual(s["env"]["OTHER"], "1")
        self.assertEqual(s["env"]["MCP_TIMEOUT"], "60000")
        self.assertEqual(s["env"]["AGENT_MCP_QUOTA_CHECK_TIMEOUT"], "20")
        self.assertEqual(s["env"]["AGY_MCP_FATAL_PATTERNS"], "resource_exhausted,individual quota reached")
        self.assertEqual(s["env"]["AGY_MCP_MODEL"], "gemini-4-hydrogen-high")
        self.assertEqual(s["env"]["AGY_BIN"], os.path.join(self.data, "bin", "agy-guard.exe"))
        self.assertTrue(os.path.isfile(s["env"]["AGY_BIN"]))
        self.assertEqual(set(s["env"]) - {"OTHER"}, {"AGY_BIN", "AGY_MCP_MODEL", "AGENT_MCP_QUOTA_CHECK_TIMEOUT",
                                                    "MCP_TIMEOUT", "AGY_MCP_FATAL_PATTERNS"})
        before = open(self.settings, "rb").read()
        rc, d, so, _ = H.run_ctl(["setup"], self.env)
        self.assertEqual(rc, 0)
        self.assertFalse(d["changed"], "second run must change nothing")
        self.assertEqual(open(self.settings, "rb").read(), before)
        rc, d, so, _ = H.run_ctl(["uninstall"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(self.read_settings(), orig)
        self.assertFalse(os.path.exists(os.path.join(self.data, "bin", "agy-guard.exe")))

    def test_uninstall_leaves_user_changed_values(self):
        self.write_settings({"env": {}})
        H.run_ctl(["setup"], self.env)
        s = self.read_settings()
        s["env"]["MCP_TIMEOUT"] = "1234"
        self.write_settings(s)
        rc, d, so, _ = H.run_ctl(["uninstall"], self.env)
        self.assertIn("MCP_TIMEOUT", d["left_unchanged"])
        self.assertEqual(self.read_settings(), {"env": {"MCP_TIMEOUT": "1234"}})

    def test_setup_creates_missing_settings_and_uninstall_removes_it(self):
        rc, d, so, _ = H.run_ctl(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(os.path.isfile(self.settings))
        H.run_ctl(["uninstall"], self.env)
        self.assertFalse(os.path.exists(self.settings))

    def test_setup_aborts_on_invalid_json(self):
        self.write_settings('{"env": {"A": 1},,}')
        before = open(self.settings, "rb").read()
        rc, d, so, _ = H.run_ctl(["setup"], self.env)
        self.assertEqual(rc, 2)
        self.assertFalse(d["written"])
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.data, "setup-manifest.json")))

    def test_settings_path_from_claude_config_dir(self):
        env = dict(self.env)
        env.pop("AGYCTL_SETTINGS")
        env["CLAUDE_CONFIG_DIR"] = os.path.join(self.data, "cfg2")
        rc, d, so, _ = H.run_ctl(["paths"], env)
        self.assertEqual(d["settings"], os.path.join(self.data, "cfg2", "settings.json"))
        rc, d, so, _ = H.run_ctl(["paths", "--settings", "X:\\s.json"], env)
        self.assertEqual(d["settings"], "X:\\s.json")

    def test_data_dir_precedence(self):
        env = dict(self.env)
        env.pop("AGYCTL_DATA_DIR")
        env["CLAUDE_PLUGIN_DATA"] = os.path.join(self.data, "pd")
        rc, d, so, _ = H.run_ctl(["paths"], env)
        self.assertEqual(d["data_dir"], os.path.join(self.data, "pd"))
        rc, d, so, _ = H.run_ctl(["paths", "--data-dir", os.path.join(self.data, "cli")], env)
        self.assertEqual(d["data_dir"], os.path.join(self.data, "cli"))
        env.pop("CLAUDE_PLUGIN_DATA")
        rc, d, so, _ = H.run_ctl(["paths"], env)
        self.assertEqual(d["data_dir"], os.path.join(os.environ["LOCALAPPDATA"], "antigravity-dev"))

    def test_models_tiers_and_xhigh(self):
        rc, d, so, _ = H.run_ctl(["models", "--tier", "simple"], self.env)
        self.assertEqual(d["picked"], "gemini-4-hydrogen-low")
        rc, d, so, _ = H.run_ctl(["models", "--tier", "complex"], self.env)
        self.assertEqual(d["picked"], "gemini-4-hydrogen-high")
        self.assertNotIn("gemini-4-hydrogen-xhigh", d["candidates"])
        rc, d, so, _ = H.run_ctl(["models", "--tier", "complex", "--allow-xhigh"], self.env)
        self.assertIn("gemini-4-hydrogen-xhigh", d["candidates"])
        self.assertEqual(d["picked"], "gemini-4-hydrogen-high")

    def test_quota_record_from_stderr_file(self):
        p = os.path.join(self.data, "err.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write('error: Individual quota reached. Please upgrade your subscription to increase your limits. '
                     'Resets in 2h0m0s.\nAGY_ERROR: {"status":"RESOURCE_EXHAUSTED","error_code":429}\n')
        rc, d, so, _ = H.run_ctl(["quota-record", "--stderr-file", p, "--model", "gemini-4-hydrogen-high"], self.env)
        self.assertEqual(d["event"], "quota_exhausted")
        self.assertEqual(d["reset_in_seconds"], 7200)
        rc, d, so, _ = H.run_ctl(["quota-gate", "--model", "gemini-4-hydrogen-medium"], self.env)
        self.assertEqual(rc, 8)
        rc, d, so, _ = H.run_ctl(["quota-gate", "--pool", "gemini-argon"], self.env)
        self.assertEqual(rc, 0, "other pools are not blocked")

    def test_doctor_and_ensure_actions(self):
        rc, d, so, _ = H.run_ctl(["doctor", "--fast"], self.env)
        self.assertIn("setup_needed", d["problems"])
        rc, d, so, _ = H.run_ctl(["ensure"], self.env)
        self.assertEqual(d["actions"], ["restart_claude"], so)
        self.assertTrue(d["details"]["setup"]["changed"])
        guard = os.path.join(self.data, "bin", "agy-guard.exe")
        env = dict(self.env, AGY_BIN=guard)
        rc, d, so, _ = H.run_ctl(["ensure"], env)
        self.assertEqual(d["actions"], ["none"], so)
        env_missing = dict(env, AGYCTL_UV="", AGYCTL_AGY="")
        rc, d, so, _ = H.run_ctl(["ensure"], env_missing)
        self.assertIn("consent_install_deps", d["actions"])
        self.assertEqual(sorted(d["details"]["missing"]), ["agy", "uv"])
        failing = os.path.join(self.data, "agy_fail.py")
        with open(failing, "w") as fh:
            fh.write("import sys\nsys.stderr.write('error: not signed in\\n')\nsys.exit(1)\n")
        rc, d, so, _ = H.run_ctl(["ensure"], dict(env, AGYCTL_AGY=failing))
        self.assertIn("agy_login", d["actions"], so)

    def test_install_deps_plan_and_publisher_check(self):
        log = os.path.join(self.data, "winget.log")
        env = dict(self.env, AGYCTL_WINGET=FAKE_WINGET, FAKE_WINGET_LOG=log, AGYCTL_UV="", AGYCTL_GIT="")
        rc, d, so, _ = H.run_ctl(["install-deps"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual([i["status"] for i in d["plan"]], ["planned", "planned"])
        calls = [json.loads(l) for l in open(log, encoding="utf-8")]
        self.assertTrue(all(c[0] == "show" for c in calls), "plan-only must not install")
        rc, d, so, _ = H.run_ctl(["install-deps", "--yes"], env)
        self.assertEqual(rc, 0, so)
        calls = [json.loads(l) for l in open(log, encoding="utf-8")]
        installs = [c for c in calls if c[0] == "install"]
        self.assertEqual([c[c.index("--id") + 1] for c in installs], ["astral-sh.uv", "Git.Git"])
        self.assertIn("--exact", installs[0])
        rc, d, so, _ = H.run_ctl(["install-deps", "--yes"], dict(env, FAKE_WINGET_PUBLISHER="Evil Corp"))
        self.assertEqual(rc, 1)
        self.assertTrue(all(i["status"] == "refused_publisher_mismatch" for i in d["plan"]))

    def test_login_dry_run(self):
        rc, d, so, _ = H.run_ctl(["login", "--dry-run"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["command"][-1].endswith("mock_agy.py"))


class SimulatedProjectTests(unittest.TestCase):
    """SIMULATED: detect / init-project / state / verify / brief / summary / tamper / hook / security-check."""

    def setUp(self):
        self.data = H.new_dir("pdata")
        self.env = H.ctl_env(self.data)
        self.proj = H.make_project(with_config=True)

    def tearDown(self):
        H.rmtree(self.data)
        H.rmtree(self.proj)

    def test_detect_python_and_node(self):
        rc, d, so, _ = H.run_ctl(["detect", self.proj], self.env)
        self.assertEqual(d["stacks"][0]["stack"], "python")
        self.assertEqual(d["test_command"], "python -m unittest discover -v")
        self.assertTrue(d["git"]["is_repo"])
        with open(os.path.join(self.proj, "package.json"), "w") as fh:
            json.dump({"scripts": {"test": "jest", "build": "tsc"}}, fh)
        rc, d, so, _ = H.run_ctl(["detect", self.proj], self.env)
        self.assertEqual(d["stacks"][0]["test"], "npm test")
        self.assertEqual(d["stacks"][0]["build"], "npm run build")

    def test_detect_refuses_dangerous_git_config(self):
        H.git(self.proj, "config", "core.fsmonitor", "calc.exe")
        rc, d, so, _ = H.run_ctl(["detect", self.proj], self.env)
        self.assertTrue(d["git"]["git_commands_skipped"])
        self.assertTrue(d["git"]["config_problems"])

    def test_init_never_overwrites_and_never_touches_config(self):
        h0 = {f: open(os.path.join(self.proj, f), "rb").read() for f in ("CLAUDE.md", ".claude/settings.json")}
        rc, d, so, _ = H.run_ctl(["init-project", self.proj], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(sorted(d["created"]), ["AUDIT-LOG.md", "DECISIONS.md", "HISTORY.md", "TRACKER.md",
                                                "state.json"])
        hist = os.path.join(self.proj, ".agent-runs", "antigravity-dev", "HISTORY.md")
        with open(hist, "a") as fh:
            fh.write("user note\n")
        rc, d, so, _ = H.run_ctl(["init-project", self.proj], self.env)
        self.assertEqual(d["created"], [])
        self.assertIn("user note", open(hist).read())
        for f, b in h0.items():
            self.assertEqual(open(os.path.join(self.proj, f), "rb").read(), b)

    def test_verified_only_via_verify(self):
        H.run_ctl(["init-project", self.proj], self.env)
        H.run_ctl(["state", self.proj, "--req", "R1", "--text", "x"], self.env)
        rc, d, so, _ = H.run_ctl(["state", self.proj, "--req", "R1", "--req-status", "VERIFIED"], self.env)
        self.assertEqual(rc, 7)
        rc, d, so, _ = H.run_ctl(["verify", self.proj, "--req", "R1", "--evidence", "short"], self.env)
        self.assertEqual(rc, 7)
        rc, d, so, _ = H.run_ctl(["verify", self.proj, "--req", "R1", "--evidence", "observed test exit 0"], self.env)
        self.assertEqual(rc, 0)
        rc, d, so, _ = H.run_ctl(["finding", self.proj, "--id", "F1", "--req", "R1", "--text", "regressed"], self.env)
        rc, d, so, _ = H.run_ctl(["state", self.proj], self.env)
        self.assertEqual(d["requirements"]["R1"], "OPEN", "a new finding revokes VERIFIED")

    def test_brief_is_compact_and_incremental(self):
        H.run_ctl(["init-project", self.proj], self.env)
        for i in range(1, 6):
            H.run_ctl(["state", self.proj, "--req", "R{}".format(i), "--text", "requirement {} ".format(i) * 5],
                      self.env)
        H.run_ctl(["verify", self.proj, "--req", "R1", "--evidence", "observed by supervisor"], self.env)
        H.run_ctl(["finding", self.proj, "--id", "F1", "--req", "R2", "--text", "edge case fails"], self.env)
        H.run_ctl(["log", self.proj, "--kind", "audit", "--text", "Iteration 1 audit: R2 edge case fails"], self.env)
        rc, d, so, _ = H.run_ctl(["brief", self.proj, "--iteration", "2", "--req", "R2"], self.env)
        self.assertEqual(rc, 0, so)
        b = d["brief"]
        self.assertIn("R2", b)
        self.assertIn("F1", b)
        self.assertNotIn("requirement 3", b)
        self.assertIn("iteration2-report.md", b)
        self.assertIn("Never modify CLAUDE.md", b)
        self.assertTrue(os.path.isfile(d["brief_path"]))
        self.assertLess(d["chars"], 2000)

    def test_tamper_detected_by_summary(self):
        H.run_ctl(["init-project", self.proj], self.env)
        H.run_ctl(["state", self.proj, "--req", "R1", "--text", "x"], self.env)
        rc, _, text, _ = H.run_ctl(["summary", self.proj], self.env)
        self.assertIn("State integrity: OK", text)
        sp = os.path.join(self.proj, ".agent-runs", "antigravity-dev", "state.json")
        st = json.load(open(sp))
        st["requirements"]["R1"]["status"] = "VERIFIED"
        with open(sp, "w") as fh:
            json.dump(st, fh)
        rc, _, text, _ = H.run_ctl(["summary", self.proj], self.env)
        self.assertIn("TAMPERED", text)
        rc, d, so, _ = H.run_ctl(["audit-pack", self.proj, "--since", "HEAD"], self.env)
        self.assertIn("STATE_TAMPERED", d["alerts"])

    def test_protected_file_change_alert(self):
        H.run_ctl(["init-project", self.proj], self.env)
        with open(os.path.join(self.proj, "CLAUDE.md"), "a") as fh:
            fh.write("developer was here\n")
        rc, d, so, _ = H.run_ctl(["audit-pack", self.proj, "--since", "HEAD"], self.env)
        self.assertIn("PROTECTED_FILE_CHANGED", d["alerts"])

    def test_summary_under_60_lines(self):
        H.run_ctl(["init-project", self.proj], self.env)
        for i in range(80):
            H.run_ctl(["state", self.proj, "--req", "R{:02d}".format(i), "--text", "req"], self.env)
        rc, _, text, _ = H.run_ctl(["summary", self.proj], self.env)
        self.assertLess(len(text.splitlines()), 60)

    def test_test_command_timeout(self):
        H.run_ctl(["init-project", self.proj], self.env)
        rc, d, so, _ = H.run_ctl(["test", self.proj, "--cmd", "python -c \"import time; time.sleep(30)\"",
                                  "--timeout", "2"], self.env)
        self.assertEqual(rc, 1)
        self.assertTrue(d["timed_out"])
        self.assertEqual(d["exit_code"], 124)

    def hook(self, cwd, env=None):
        return subprocess.run([sys.executable, "-B", H.AGYCTL, "hook-session-start"],
                              input=json.dumps({"cwd": cwd, "source": "startup"}), capture_output=True, text=True,
                              env=env or self.env, timeout=60)

    def test_hook_silent_outside_and_summary_inside(self):
        r = self.hook(self.proj)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        H.run_ctl(["init-project", self.proj], self.env)
        r = self.hook(os.path.join(self.proj, ".claude"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("/antigravity-dev:antigravity-dev", r.stdout)
        self.assertLessEqual(len(r.stdout.splitlines()), 26)

    def test_hook_command_survives_missing_python(self):
        hooks = json.load(open(os.path.join(H.PLUGIN_ROOT, "hooks", "hooks.json")))
        cmd = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        cmd = cmd.replace("${CLAUDE_PLUGIN_ROOT}", H.PLUGIN_ROOT.replace("\\", "/"))
        env = dict(os.environ, PATH=r"C:\Windows\System32")
        bash = r"C:\Program Files\Git\bin\bash.exe"
        shells = [["cmd.exe", "/d", "/c", cmd]]
        if os.path.isfile(bash):
            shells.append([bash, "-c", cmd])
        for argv in shells:
            r = subprocess.run(argv, capture_output=True, text=True, env=env, input="{}", timeout=60)
            self.assertEqual(r.returncode, 0, (argv[0], r.stderr))
            self.assertEqual(r.stdout.strip(), "", argv[0])

    def test_security_check_fail_safe(self):
        rc, d, so, _ = H.run_ctl(["security-check", self.proj], self.env)
        self.assertEqual(rc, 9)
        self.assertEqual(d["mode"], "supervised")
        H.run_ctl(["setup"], self.env)
        guard = os.path.join(self.data, "bin", "agy-guard.exe")
        rc, d, so, _ = H.run_ctl(["security-check", self.proj], dict(self.env, AGY_BIN=guard))
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["enforced"]["env_scrub"])
        self.assertTrue(d["enforced"]["guard_is_plugin_copy"])
        self.assertIn("filesystem_isolation", d["not_enforced"])
        rc, d, so, _ = H.run_ctl(["security-check", self.proj], dict(self.env, AGY_BIN=guard,
                                                                     AGY_GUARD_ENV_MODE="inherit"))
        self.assertEqual(rc, 9)


if __name__ == "__main__":
    unittest.main()
