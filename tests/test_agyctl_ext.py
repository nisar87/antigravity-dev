"""SIMULATED: agyctl milestone-1 commands against throwaway settings/data dirs, mock agy and fake winget.
No real agy dispatch, no real ~/.claude, no winget install."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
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
        self.env["AGYCTL_FAKE_REG_JSON"] = json.dumps({"hkcu": {}, "hklm": {}})
        self.env["AGYCTL_PROCS_JSON"] = "[]"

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
        rc, d, so, _ = H.run_ctl_inproc(["setup", "--dry-run"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(self.read_settings(), orig, "dry-run must not write")
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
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
        self.assertEqual(s["env"]["AGY_GUARD_FORCE_JSON"], "1")
        self.assertEqual(s["env"]["AGY_MCP_MODEL"], "gemini-4-hydrogen-medium")
        self.assertEqual(s["env"]["AGY_BIN"], os.path.join(self.data, "bin", "agy-guard.exe"))
        self.assertTrue(os.path.isfile(s["env"]["AGY_BIN"]))
        self.assertEqual(set(s["env"]) - {"OTHER"}, {"AGY_BIN", "AGY_MCP_MODEL", "AGENT_MCP_QUOTA_CHECK_TIMEOUT",
                                                    "MCP_TIMEOUT", "AGY_MCP_FATAL_PATTERNS", "AGY_GUARD_FORCE_JSON"})
        before = open(self.settings, "rb").read()
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0)
        self.assertFalse(d["changed"], "second run must change nothing")
        self.assertEqual(open(self.settings, "rb").read(), before)
        rc, d, so, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(self.read_settings(), orig)
        self.assertFalse(os.path.exists(os.path.join(self.data, "bin", "agy-guard.exe")))

    def test_uninstall_leaves_user_changed_values(self):
        self.write_settings({"env": {}})
        H.run_ctl_inproc(["setup"], self.env)
        s = self.read_settings()
        s["env"]["MCP_TIMEOUT"] = "1234"
        self.write_settings(s)
        rc, d, so, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertIn("MCP_TIMEOUT", d["left_unchanged"])
        self.assertEqual(self.read_settings(), {"env": {"MCP_TIMEOUT": "1234"}})

    def test_setup_creates_missing_settings_and_uninstall_removes_it(self):
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(os.path.isfile(self.settings))
        H.run_ctl_inproc(["uninstall"], self.env)
        self.assertFalse(os.path.exists(self.settings))

    def test_setup_aborts_on_invalid_json(self):
        self.write_settings('{"env": {"A": 1},,}')
        before = open(self.settings, "rb").read()
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 2)
        self.assertFalse(d["written"])
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.data, "setup-manifest.json")))

    def test_settings_path_from_claude_config_dir(self):
        env = dict(self.env)
        env.pop("AGYCTL_SETTINGS")
        env["CLAUDE_CONFIG_DIR"] = os.path.join(self.data, "cfg2")
        rc, d, so, _ = H.run_ctl_inproc(["paths"], env)
        self.assertEqual(d["settings"], os.path.join(self.data, "cfg2", "settings.json"))
        rc, d, so, _ = H.run_ctl_inproc(["paths", "--settings", "X:\\s.json"], env)
        self.assertEqual(d["settings"], "X:\\s.json")

    def test_setup_builds_guard_from_source_with_csc(self):
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d.get("guard_method"), "compiled_from_source", d)
        with open(os.path.join(self.data, "setup-manifest.json"), encoding="utf-8") as fh:
            man = json.load(fh)
        self.assertEqual(man["guard"]["method"], "compiled_from_source")
        self.assertTrue(man["guard"]["installed_sha256"])
        self.assertTrue(man["guard"]["source_sha256"])
        rc2, d2, so2, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc2, 0, so2)
        self.assertFalse(d2["changed"])

    def test_setup_fallback_hash_checked_when_csc_missing_or_fails(self):
        rc, d, so, _ = H.run_ctl_inproc(["setup"], dict(self.env, AGYCTL_CSC=""))
        self.assertEqual(rc, 0, so)
        self.assertEqual(d.get("guard_method"), "prebuilt_fallback", d)
        with open(os.path.join(self.data, "setup-manifest.json"), encoding="utf-8") as fh:
            man = json.load(fh)
        self.assertEqual(man["guard"]["method"], "prebuilt_fallback")
        gdst = os.path.join(self.data, "bin", "agy-guard.exe")
        with open(gdst, "rb") as f1, open(H.GUARD, "rb") as f2:
            self.assertEqual(
                hashlib.sha256(f1.read()).hexdigest(),
                hashlib.sha256(f2.read()).hexdigest(),
            )
        # Also verify failing csc falls back to hash-checked prebuilt copy
        data2 = H.new_dir("data2")
        settings2 = os.path.join(data2, "settings.json")
        fail_csc = os.path.join(self.data, "fail_csc.py")
        with open(fail_csc, "w", encoding="utf-8") as fh:
            fh.write("import sys\nsys.stderr.write('csc failed\\n')\nsys.exit(1)\n")
        env2 = H.ctl_env(data2, settings2, {"AGYCTL_CSC": fail_csc})
        rc2, d2, so2, _ = H.run_ctl_inproc(["setup"], env2)
        self.assertEqual(rc2, 0, so2)
        self.assertEqual(d2.get("guard_method"), "prebuilt_fallback", d2)

    def test_setup_refuses_prebuilt_hash_mismatch(self):
        fake_plugin = os.path.join(H.new_dir("bad-plugin"), "antigravity-dev")
        shutil.copytree(H.PLUGIN_ROOT, fake_plugin)
        with open(os.path.join(fake_plugin, "tools", "agy-guard.exe"), "wb") as fh:
            fh.write(b"not-a-valid-guard")
        fake_ctl = os.path.join(fake_plugin, "tools", "agyctl.py")
        data2 = H.new_dir("bad-data")
        settings2 = os.path.join(data2, "settings.json")
        env2 = H.ctl_env(data2, settings2, {"AGYCTL_CSC": ""})
        p = subprocess.run([sys.executable, fake_ctl, "setup"], capture_output=True, text=True, env=env2)
        self.assertEqual(p.returncode, 1, p.stdout)
        d = json.loads(p.stdout)
        self.assertFalse(d["ok"])
        self.assertIn("SHA-256 mismatch", d["error"])
        self.assertFalse(os.path.exists(os.path.join(data2, "bin", "agy-guard.exe")))
        self.assertFalse(os.path.exists(settings2))

    def test_data_dir_precedence(self):
        env = dict(self.env)
        env.pop("AGYCTL_DATA_DIR")
        env["CLAUDE_PLUGIN_DATA"] = os.path.join(self.data, "pd")
        rc, d, so, _ = H.run_ctl_inproc(["paths"], env)
        self.assertEqual(d["data_dir"], os.path.join(self.data, "pd"))
        rc, d, so, _ = H.run_ctl_inproc(["paths", "--data-dir", os.path.join(self.data, "cli")], env)
        self.assertEqual(d["data_dir"], os.path.join(self.data, "cli"))
        env.pop("CLAUDE_PLUGIN_DATA")
        rc, d, so, _ = H.run_ctl_inproc(["paths"], env)
        self.assertEqual(
            d["data_dir"],
            os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".antigravity-dev"),
        )

    def test_models_tiers_and_xhigh(self):
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "simple"], self.env)
        self.assertEqual(d["picked"], "gemini-4-hydrogen-low")
        # Default ladder includes claude-opus-5-5-high and gemini-4-carbon-high (not hydrogen-high) and excludes xhigh
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "complex"], self.env)
        self.assertEqual(d["picked"], "claude-opus-5-5-high")
        self.assertIn("gemini-4-carbon-high", d["candidates"])
        self.assertNotIn("gemini-4-hydrogen-high", d["candidates"])
        self.assertNotIn("gemini-4-hydrogen-xhigh", d["candidates"])
        # Adding hydrogen-high to extra_allowed_models makes it eligible and preferred by hydrogen ordering
        rc_c, _, so_c, _ = H.run_ctl_inproc(["config", "set", "extra_allowed_models", "gemini-4-hydrogen-high"], self.env)
        self.assertEqual(rc_c, 0, so_c)
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "complex"], self.env)
        self.assertEqual(d["picked"], "gemini-4-hydrogen-high")
        # xhigh requires allow_xhigh and membership in the shared allowed set
        rc_ax, _, so_ax, _ = H.run_ctl_inproc(["config", "set", "allow_xhigh", "true"], self.env)
        self.assertEqual(rc_ax, 0, so_ax)
        rc_ex, _, so_ex, _ = H.run_ctl_inproc(
            ["config", "set", "extra_allowed_models", '["gemini-4-hydrogen-high","gemini-4-hydrogen-xhigh"]'],
            self.env,
        )
        self.assertEqual(rc_ex, 0, so_ex)
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "complex", "--allow-xhigh"], self.env)
        self.assertIn("gemini-4-hydrogen-xhigh", d["candidates"])
        self.assertEqual(d["picked"], "gemini-4-hydrogen-high")

    def test_d5_rank_models_shared_allowed_set_and_pools(self):
        # 1. No silent Gemini-only filter: blocking Gemini Models falls back to eligible Claude models in ladder
        qp = os.path.join(self.data, "quota.json")
        with open(qp, "w", encoding="utf-8") as fh:
            json.dump({
                "pools": {
                    "Gemini Models": {
                        "blocked": True,
                        "reset_utc": "2099-01-01T00:00:00Z",
                    }
                },
                "history": [],
            }, fh)
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "complex"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["picked"], "claude-opus-5-5-high")

        # 2. AGYCTL_ALLOW_POOLS restricts pools explicitly
        rc, d, so, _ = H.run_ctl_inproc(
            ["models", "--tier", "complex"], dict(self.env, AGYCTL_ALLOW_POOLS="Gemini Models")
        )
        self.assertEqual(rc, 6, so)
        self.assertIsNone(d["picked"])
        os.unlink(qp)

        rc, d, so, _ = H.run_ctl_inproc(
            ["models", "--tier", "complex"], dict(self.env, AGYCTL_ALLOW_POOLS="Claude and GPT models")
        )
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["picked"], "claude-opus-5-5-high")
        self.assertTrue(all(m.startswith("claude-") for m in d["candidates"]))

        # 3. AGY_MCP_MODEL makes hydrogen-high eligible and hydrogen preference puts it first
        rc, d, so, _ = H.run_ctl_inproc(
            ["models", "--tier", "complex"], dict(self.env, AGY_MCP_MODEL="gemini-4-hydrogen-high")
        )
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["picked"], "gemini-4-hydrogen-high")
        self.assertIn("gemini-4-carbon-high", d["candidates"])
        self.assertIn("claude-opus-5-5-high", d["candidates"])

        # 4. Explicit allowed_models restricts rank_models even when AGY_MCP_MODEL is set
        rc_al, _, so_al, _ = H.run_ctl_inproc(
            ["config", "set", "allowed_models", '["gemini-4-carbon-high"]'], self.env
        )
        self.assertEqual(rc_al, 0, so_al)
        rc, d, so, _ = H.run_ctl_inproc(
            ["models", "--tier", "complex"], dict(self.env, AGY_MCP_MODEL="gemini-4-hydrogen-high")
        )
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["candidates"], ["gemini-4-carbon-high"])

        # 5. Direct rank_models unit test: hydrogen preference + shared allowed set + AGYCTL_ALLOW_POOLS
        ids = ["claude-opus-5-5-high", "gemini-4-carbon-high", "gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh"]
        ranked = H.agyctl.rank_models(
            ids, "complex", False, set(),
            allowed_models=["claude-opus-5-5-high", "gemini-4-carbon-high", "gemini-4-hydrogen-high"],
        )
        self.assertEqual(ranked, ["gemini-4-hydrogen-high", "claude-opus-5-5-high", "gemini-4-carbon-high"])

    def test_quota_record_from_stderr_file(self):
        p = os.path.join(self.data, "err.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write('error: Individual quota reached. Please upgrade your subscription to increase your limits. '
                     'Resets in 2h0m0s.\nAGY_ERROR: {"status":"RESOURCE_EXHAUSTED","error_code":429}\n')
        rc, d, so, _ = H.run_ctl_inproc(["quota-record", "--stderr-file", p, "--model", "gemini-4-hydrogen-high"], self.env)
        self.assertEqual(d["event"], "quota_exhausted")
        self.assertEqual(d["pool"], "Gemini Models")
        self.assertEqual(d["reset_in_seconds"], 7200)
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], self.env)
        self.assertEqual(rc, 8)
        self.assertEqual(d["reason"], "limit_hit")
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--pool", "Claude and GPT models"], self.env)
        self.assertEqual(rc, 0, "other pools are not blocked")

    def test_doctor_and_ensure_actions(self):
        H.write_installed_plugins(os.path.dirname(self.settings))
        rc, d, so, _ = H.run_ctl_inproc(["doctor", "--fast", "--json"], self.env)
        self.assertIn("setup_needed", d["problems"])
        rc, d, so, _ = H.run_ctl_inproc(["ensure"], self.env)
        self.assertIn("consent_setup", d["actions"], so)
        self.assertNotIn("restart_claude", d["actions"], so)
        self.assertIn("consent_add_dependency_marketplace", d["actions"], so)
        self.assertFalse(os.path.isfile(self.settings), "ensure must not write settings.json without consent")
        self.assertIn("AGY_BIN", d["details"]["consent_setup"]["env_changes"])
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        # AUD-O1-01: settings.json env > process env; when no session_start_utc > setup_utc
        # and no stale MCP server, ensure does not loop on restart_claude just because os.environ lacks AGY_BIN.
        s = self.read_settings()
        s["extraKnownMarketplaces"] = {"agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}}}
        self.write_settings(s)
        env = dict(self.env, AGYCTL_PROCS_JSON="[]")
        rc, d, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(d["actions"], ["none"], so)
        env_missing = dict(env, AGYCTL_UV="", AGYCTL_AGY="")
        rc, d, so, _ = H.run_ctl_inproc(["ensure"], env_missing)
        self.assertIn("consent_install_deps", d["actions"])
        self.assertEqual(sorted(d["details"]["missing"]), ["agy", "uv"])
        failing = os.path.join(self.data, "agy_fail.py")
        with open(failing, "w") as fh:
            fh.write("import sys\nsys.stderr.write('error: not signed in\\n')\nsys.exit(1)\n")
        rc, d, so, _ = H.run_ctl_inproc(["ensure"], dict(env, AGYCTL_AGY=failing))
        self.assertIn("agy_login", d["actions"], so)

    def test_install_deps_plan_and_publisher_check(self):
        log = os.path.join(self.data, "winget.log")
        env = dict(self.env, AGYCTL_WINGET=FAKE_WINGET, FAKE_WINGET_LOG=log, AGYCTL_UV="", AGYCTL_GIT="")
        rc, d, so, _ = H.run_ctl_inproc(["install-deps"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual([i["status"] for i in d["plan"]], ["planned", "planned"])
        calls = [json.loads(l) for l in open(log, encoding="utf-8")]
        self.assertTrue(all(c[0] == "show" for c in calls), "plan-only must not install")
        rc, d, so, _ = H.run_ctl_inproc(["install-deps", "--yes"], env)
        self.assertEqual(rc, 0, so)
        calls = [json.loads(l) for l in open(log, encoding="utf-8")]
        installs = [c for c in calls if c[0] == "install"]
        self.assertEqual([c[c.index("--id") + 1] for c in installs], ["astral-sh.uv", "Git.Git"])
        self.assertIn("--exact", installs[0])
        rc, d, so, _ = H.run_ctl_inproc(["install-deps", "--yes"], dict(env, FAKE_WINGET_PUBLISHER="Evil Corp"))
        self.assertEqual(rc, 1)
        self.assertTrue(all(i["status"] == "refused_publisher_mismatch" for i in d["plan"]))

    def test_login_dry_run(self):
        rc, d, so, se = H.run_ctl_inproc(["login", "--dry-run"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["command"][-1].endswith("mock_agy.py"))
        expected_steps = (
            "A new window opens running agy. Sign in with your Google account in the browser it opens, "
            "close the window, then type: continue"
        )
        self.assertEqual(d["steps"], expected_steps)
        self.assertIn(expected_steps, se)

    def test_uninstall_searches_candidate_data_dirs(self):
        self.write_settings({"env": {"OTHER": "1"}})
        rc, d, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        other_data = H.new_dir("other-data")
        try:
            env2 = dict(self.env)
            env2.pop("AGYCTL_DATA_DIR", None)
            env2["CLAUDE_PLUGIN_DATA"] = self.data
            rc, d, so, _ = H.run_ctl_inproc(["uninstall", "--data-dir", other_data], env2)
            self.assertEqual(rc, 0, so)
            self.assertEqual(os.path.normcase(d["manifest_data_dir"]), os.path.normcase(self.data))
            self.assertEqual(self.read_settings(), {"env": {"OTHER": "1"}})
        finally:
            H.rmtree(other_data)

    def test_invalid_model_available_full_names_and_default_fallback(self):
        p = os.path.join(self.data, "bad_model.stderr")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(
                'invalid model selection (--model "gemini-4-doesnotexist-low")\n'
                "Available models:\n"
                "  Gemini 4 Hydrogen (Low)\n"
                "  Gemini 4 Hydrogen (Medium)\n"
                "  Orchestrator\n"
            )
        failing = os.path.join(self.data, "agy_no_models.py")
        with open(failing, "w", encoding="utf-8") as fh:
            fh.write("import sys\nsys.exit(1)\n")
        env = dict(self.env, AGYCTL_AGY=failing)
        rc, d, so, _ = H.run_ctl_inproc(["quota-record", "--stderr-file", p, "--model", "gemini-4-doesnotexist-low"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["event"], "invalid_model")
        self.assertEqual(d["available"], ["Gemini 4 Hydrogen (Low)", "Gemini 4 Hydrogen (Medium)", "Orchestrator"])
        self.assertEqual(d["next_model"], "gemini-4-hydrogen-medium")

    def test_known_tool_locations_resolve_without_path(self):
        fake_home = H.new_dir("fake-home")
        try:
            uv_bin = os.path.join(fake_home, ".local", "bin", "uv.exe")
            os.makedirs(os.path.dirname(uv_bin), exist_ok=True)
            with open(uv_bin, "wb") as fh:
                fh.write(b"stub")
            env = dict(self.env, USERPROFILE=fake_home, PATH="", AGYCTL_NO_REGISTRY_PATH="1")
            env.pop("AGYCTL_UV", None)
            rc, d, so, _ = H.run_ctl_inproc(["doctor", "--fast", "--json"], env)
            self.assertEqual(os.path.normcase(d["checks"]["uv"]["found"]), os.path.normcase(uv_bin))
        finally:
            H.rmtree(fake_home)


class SimulatedProjectTests(unittest.TestCase):
    """SIMULATED: detect / init-project / state / verify / brief / summary / tamper / hook / security-check."""

    def setUp(self):
        self.data = H.new_dir("pdata")
        self.env = H.ctl_env(self.data)
        self.env["AGYCTL_PROCS_JSON"] = "[]"
        self.env["AGYCTL_CSC"] = ""
        self.proj = H.make_project(with_config=True)

    def tearDown(self):
        H.rmtree(self.data)
        H.rmtree(self.proj)

    def test_detect_python_and_node(self):
        rc, d, so, _ = H.run_ctl_inproc(["detect", self.proj], self.env)
        self.assertEqual(d["stacks"][0]["stack"], "python")
        self.assertEqual(d["test_command"], "python -m unittest discover -v")
        self.assertTrue(d["git"]["is_repo"])
        with open(os.path.join(self.proj, "package.json"), "w") as fh:
            json.dump({"scripts": {"test": "jest", "build": "tsc"}}, fh)
        rc, d, so, _ = H.run_ctl_inproc(["detect", self.proj], self.env)
        self.assertEqual(d["stacks"][0]["test"], "npm test")
        self.assertEqual(d["stacks"][0]["build"], "npm run build")

    def test_detect_refuses_dangerous_git_config(self):
        H.git(self.proj, "config", "core.fsmonitor", "calc.exe")
        rc, d, so, _ = H.run_ctl_inproc(["detect", self.proj], self.env)
        self.assertTrue(d["git"]["git_commands_skipped"])
        self.assertTrue(d["git"]["config_problems"])

    def test_init_never_overwrites_and_never_touches_config(self):
        h0 = {f: open(os.path.join(self.proj, f), "rb").read() for f in ("CLAUDE.md", ".claude/settings.json")}
        rc, d, so, _ = H.run_ctl_inproc(["init-project", self.proj], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(sorted(d["created"]), ["AUDIT-LOG.md", "DECISIONS.md", "HISTORY.md", "TRACKER.md",
                                                "state.json"])
        hist = os.path.join(self.proj, ".agent-runs", "antigravity-dev", "HISTORY.md")
        with open(hist, "a") as fh:
            fh.write("user note\n")
        rc, d, so, _ = H.run_ctl_inproc(["init-project", self.proj], self.env)
        self.assertEqual(d["created"], [])
        self.assertIn("user note", open(hist).read())
        for f, b in h0.items():
            self.assertEqual(open(os.path.join(self.proj, f), "rb").read(), b)

    def test_verified_only_via_verify(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        H.run_ctl_inproc(["state", self.proj, "--req", "R1", "--text", "x"], self.env)
        rc, d, so, _ = H.run_ctl_inproc(["state", self.proj, "--req", "R1", "--req-status", "VERIFIED"], self.env)
        self.assertEqual(rc, 7)
        rc, d, so, _ = H.run_ctl_inproc(["verify", self.proj, "--req", "R1", "--evidence", "short"], self.env)
        self.assertEqual(rc, 7)
        rc, d, so, _ = H.run_ctl_inproc(["verify", self.proj, "--req", "R1", "--evidence", "observed test exit 0"], self.env)
        self.assertEqual(rc, 0)
        rc, d, so, _ = H.run_ctl_inproc(["finding", self.proj, "--id", "F1", "--req", "R1", "--text", "regressed"], self.env)
        rc, d, so, _ = H.run_ctl_inproc(["state", self.proj], self.env)
        self.assertEqual(d["requirements"]["R1"], "OPEN", "a new finding revokes VERIFIED")

    def test_brief_is_compact_and_incremental(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        for i in range(1, 6):
            H.run_ctl_inproc(["state", self.proj, "--req", "R{}".format(i), "--text", "requirement {} ".format(i) * 5],
                      self.env)
        H.run_ctl_inproc(["verify", self.proj, "--req", "R1", "--evidence", "observed by supervisor"], self.env)
        H.run_ctl_inproc(["finding", self.proj, "--id", "F1", "--req", "R2", "--text", "edge case fails"], self.env)
        H.run_ctl_inproc(["log", self.proj, "--kind", "audit", "--text", "Iteration 1 audit: R2 edge case fails"], self.env)
        rc, d, so, _ = H.run_ctl_inproc(["brief", self.proj, "--iteration", "2", "--req", "R2"], self.env)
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
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        H.run_ctl_inproc(["state", self.proj, "--req", "R1", "--text", "x"], self.env)
        rc, _, text, _ = H.run_ctl_inproc(["summary", self.proj], self.env)
        self.assertIn("State integrity: OK", text)
        sp = os.path.join(self.proj, ".agent-runs", "antigravity-dev", "state.json")
        st = json.load(open(sp))
        st["requirements"]["R1"]["status"] = "VERIFIED"
        with open(sp, "w") as fh:
            json.dump(st, fh)
        rc, _, text, _ = H.run_ctl_inproc(["summary", self.proj], self.env)
        self.assertIn("TAMPERED", text)
        self.assertIn("Next: TAMPERED:", text)
        rc, d, so, _ = H.run_ctl_inproc(["audit-pack", self.proj, "--since", "HEAD"], self.env)
        self.assertIn("STATE_TAMPERED", d["alerts"])

    def test_stop_messages_next_step(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        # Exit 5: loop_detected
        H.run_ctl_inproc(["finding", self.proj, "--id", "F1", "--text", "bug", "--req", "R1"], self.env)
        for _ in range(3):
            H.run_ctl_inproc(["finding", self.proj, "--id", "F1", "--close"], self.env)
            rc, d, so, se = H.run_ctl_inproc(["finding", self.proj, "--id", "F1", "--reopen"], self.env)
        self.assertEqual(rc, 5, so)
        self.assertTrue(d.get("next_step"))
        self.assertIn("Next step:", se)
        # Exit 9: security-check
        rc, d, so, se = H.run_ctl_inproc(["security-check", self.proj], dict(self.env, AGY_BIN=""))
        self.assertEqual(rc, 9, so)
        self.assertTrue(d.get("next_step"))
        self.assertIn("Next step:", se)
        # Exit 8: quota-gate
        qfile = os.path.join(self.data, "quota.json")
        with open(qfile, "w", encoding="utf-8") as fh:
            json.dump({"pools": {"Gemini Models": {"blocked": True, "reset_utc": "2099-01-01T00:00:00Z"}}, "history": []}, fh)
        rc, d, so, se = H.run_ctl_inproc(["quota-gate", "--pool", "Gemini Models"], self.env)
        self.assertEqual(rc, 8, so)
        self.assertTrue(d.get("next_step"))
        self.assertIn("Next step:", se)

    def test_protected_file_change_alert(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        with open(os.path.join(self.proj, "CLAUDE.md"), "a") as fh:
            fh.write("developer was here\n")
        rc, d, so, _ = H.run_ctl_inproc(["audit-pack", self.proj, "--since", "HEAD"], self.env)
        self.assertIn("PROTECTED_FILE_CHANGED", d["alerts"])

    def test_summary_under_60_lines(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        for i in range(80):
            H.run_ctl_inproc(["state", self.proj, "--req", "R{:02d}".format(i), "--text", "req"], self.env)
        rc, _, text, _ = H.run_ctl_inproc(["summary", self.proj], self.env)
        self.assertLess(len(text.splitlines()), 60)

    def test_test_command_timeout(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        rc, d, so, _ = H.run_ctl_inproc(["test", self.proj, "--cmd", "python -c \"import time; time.sleep(10)\"",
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
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        r = self.hook(os.path.join(self.proj, ".claude"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("/antigravity-dev:antigravity-dev", r.stdout)
        self.assertLessEqual(len(r.stdout.splitlines()), 26)

    def test_hook_command_survives_missing_python(self):
        hooks = json.load(open(os.path.join(H.PLUGIN_ROOT, "hooks", "hooks.json")))
        cmd = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        cmd = cmd.replace("${CLAUDE_PLUGIN_ROOT}", H.PLUGIN_ROOT.replace("\\", "/"))
        env = H.clean_env({"PATH": r"C:\Windows\System32"})
        bash = r"C:\Program Files\Git\bin\bash.exe"
        shells = [["cmd.exe", "/d", "/c", cmd]]
        if os.path.isfile(bash):
            shells.append([bash, "-c", cmd])
        for argv in shells:
            r = subprocess.run(argv, capture_output=True, text=True, env=env, input="{}", timeout=60)
            self.assertEqual(r.returncode, 0, (argv[0], r.stderr))
            self.assertEqual(r.stdout.strip(), "", argv[0])

    def test_security_check_fail_safe(self):
        rc, d, so, _ = H.run_ctl_inproc(["security-check", self.proj], self.env)
        self.assertEqual(rc, 9)
        self.assertEqual(d["mode"], "supervised")
        H.run_ctl_inproc(["setup"], self.env)
        guard = os.path.join(self.data, "bin", "agy-guard.exe")
        rc, d, so, _ = H.run_ctl_inproc(["security-check", self.proj], dict(self.env, AGY_BIN=guard))
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["enforced"]["env_scrub"])
        self.assertTrue(d["enforced"]["guard_is_plugin_copy"])
        self.assertIn("filesystem_isolation", d["not_enforced"])
        rc, d, so, _ = H.run_ctl_inproc(["security-check", self.proj], dict(self.env, AGY_BIN=guard,
                                                                     AGY_GUARD_ENV_MODE="inherit"))
        self.assertEqual(rc, 9)


class SimulatedQuotaAndModelTests(unittest.TestCase):
    """SIMULATED: two-pool usage, config, quota-gate, models --select, usage-snapshot, outcome, marketplace."""

    def setUp(self):
        self.data = H.new_dir("qdata")
        self.proj = H.make_project(with_config=False)
        self.settings = os.path.join(self.data, "cfg", "settings.json")
        os.makedirs(os.path.dirname(self.settings))
        self.env = H.ctl_env(self.data, self.settings)
        self.env["AGYCTL_FAKE_REG_JSON"] = json.dumps({"hkcu": {}, "hklm": {}})
        self.env["AGYCTL_PROCS_JSON"] = "[]"

    def tearDown(self):
        H.rmtree(self.data)
        H.rmtree(self.proj)

    def _scn_env(self, scenario):
        H.set_scenario(self.proj, scenario)
        return dict(self.env, MOCK_AGY_SCENARIO=os.path.join(self.proj, ".mock-agy", "scenario.json"))

    def test_config_get_set(self):
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "reserve.Gemini Models"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["value"], 0.15)
        rc, d, so, _ = H.run_ctl_inproc(["config", "set", "reserve.Gemini Models", "0.25"], self.env)
        self.assertEqual(rc, 0, so)
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "reserve.Gemini Models"], self.env)
        self.assertEqual(d["value"], 0.25)
        rc, d, so, _ = H.run_ctl_inproc(["config", "set", "allow_xhigh", "true"], self.env)
        self.assertEqual(rc, 0, so)
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "allow_xhigh"], self.env)
        self.assertTrue(d["value"])

    def test_d4_extra_allowed_models_and_config_validation(self):
        # Default: extra_allowed_models empty; effective_allowed_models excludes hydrogen-high and xhigh
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "extra_allowed_models"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["value"], [])
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "effective_allowed_models"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertNotIn("gemini-4-hydrogen-high", d["value"])
        self.assertFalse(any(m.endswith("-xhigh") for m in d["value"]))

        # Unknown model id refused against `agy models`
        rc, d, so, _ = H.run_ctl_inproc(["config", "set", "extra_allowed_models", "unknown-fake-model"], self.env)
        self.assertEqual(rc, 2, so)
        self.assertIn("unknown-fake-model", d.get("refused", {}))

        # xhigh refused when allow_xhigh=false
        rc, d, so, _ = H.run_ctl_inproc(["config", "set", "extra_allowed_models", "gemini-4-hydrogen-xhigh"], self.env)
        self.assertEqual(rc, 2, so)
        self.assertIn("gemini-4-hydrogen-xhigh", d.get("refused", {}))

        # invalid-models.json refused
        inv_path = os.path.join(self.data, "invalid-models.json")
        with open(inv_path, "w", encoding="utf-8") as fh:
            json.dump(["gemini-4-hydrogen-high"], fh)
        try:
            rc, d, so, _ = H.run_ctl_inproc(["config", "set", "extra_allowed_models", "gemini-4-hydrogen-high"], self.env)
            self.assertEqual(rc, 2, so)
            self.assertIn("gemini-4-hydrogen-high", d.get("refused", {}))
        finally:
            os.unlink(inv_path)

        # Offline validation: unavailable agy models refused unless --offline-ok
        offline_env = dict(self.env, AGYCTL_AGY=os.path.join(self.data, "missing-agy.exe"))
        rc, d, so, _ = H.run_ctl_inproc(["config", "set", "extra_allowed_models", "gemini-4-hydrogen-high"], offline_env)
        self.assertEqual(rc, 2, so)
        self.assertIn("--offline-ok", d.get("error", ""))
        rc, d, so, _ = H.run_ctl_inproc(
            ["config", "set", "extra_allowed_models", "gemini-4-hydrogen-high", "--offline-ok"], offline_env
        )
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["value"], ["gemini-4-hydrogen-high"])

        # Valid online set & get
        rc, d, so, _ = H.run_ctl_inproc(["config", "set", "extra_allowed_models", "gemini-4-hydrogen-high"], self.env)
        self.assertEqual(rc, 0, so)
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "extra_allowed_models"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["value"], ["gemini-4-hydrogen-high"])
        rc, d, so, _ = H.run_ctl_inproc(["config", "get", "effective_allowed_models"], self.env)
        self.assertIn("gemini-4-hydrogen-high", d["value"])

        # Explicit allowed_models restriction wins over ladder, AGY_MCP_MODEL, and extra_allowed_models
        rc, d, so, _ = H.run_ctl_inproc(
            ["config", "set", "allowed_models", '["gemini-4-hydrogen-low"]'],
            dict(self.env, AGY_MCP_MODEL="gemini-4-hydrogen-high"),
        )
        self.assertEqual(rc, 0, so)
        rc, d, so, _ = H.run_ctl_inproc(
            ["config", "get", "effective_allowed_models"],
            dict(self.env, AGY_MCP_MODEL="gemini-4-hydrogen-high"),
        )
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["value"], ["gemini-4-hydrogen-low"])

    def test_quota_gate_unknown_below_reserve_and_limit_hit(self):
        # 1. Unknown: malformed output -> block
        env = self._scn_env({"usage": "malformed"})
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 8, so)
        self.assertTrue(d["blocked"])
        self.assertEqual(d["reason"], "quota_unknown")

        # 2. Unknown: missing 5h bucket -> block
        env = self._scn_env({"usage": {"groups": {"Gemini Models": {"weekly": 0.9, "omit_5h": True}}}})
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 8, so)
        self.assertEqual(d["reason"], "quota_unknown")

        # 3. Unknown: error exit -> block
        env = self._scn_env({"usage": {"error": "usage failed", "exit": 2}})
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 8, so)
        self.assertEqual(d["reason"], "quota_unknown")

        # 3b. Unknown: timeout -> block
        env_to = dict(self._scn_env({"usage": {"timeout": 3}}), AGYCTL_USAGE_TIMEOUT="0.5")
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env_to)
        self.assertEqual(rc, 8, so)
        self.assertEqual(d["reason"], "quota_unknown")

        # 4. Below reserve (<= 0.15) -> block with resume_after_utc
        env = self._scn_env({"usage": {"groups": {
            "Gemini Models": {"weekly": 0.8, "5h": 0.15, "5h_reset": "2026-12-10T10:00:00Z"},
            "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
        }}})
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 8, so)
        self.assertEqual(d["reason"], "below_reserve")
        self.assertEqual(d["resume_after_utc"], "2026-12-10T10:00:00Z")

        # 5. Limit hit via per-model 429 -> block until reset then unblock
        env = self._scn_env({
            "usage": {"groups": {"Gemini Models": {"weekly": 0.9, "5h": 0.9}}},
            "model_429": ["gemini-4-hydrogen-medium"],
        })
        p = subprocess.run([sys.executable, H.MOCK, "--model", "gemini-4-hydrogen-medium", "--print", "hi"],
                           cwd=self.proj, capture_output=True, text=True)
        self.assertEqual(p.returncode, 3)
        errp = os.path.join(self.data, "err429.txt")
        with open(errp, "w", encoding="utf-8") as fh:
            fh.write(p.stderr)
        rc, d, so, _ = H.run_ctl_inproc(["quota-record", "--stderr-file", errp, "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["pool"], "Gemini Models")
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 8, so)
        self.assertEqual(d["reason"], "limit_hit")
        qp = os.path.join(self.data, "quota.json")
        with open(qp, encoding="utf-8") as fh:
            q = json.load(fh)
        q["pools"]["Gemini Models"]["reset_utc"] = "2000-01-01T00:00:00Z"
        with open(qp, "w", encoding="utf-8") as fh:
            json.dump(q, fh)
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
        self.assertEqual(rc, 0, so)

    def test_quota_gate_usage_retry(self):
        fake_agy = os.path.join(self.data, "fake_usage_agy.py")
        state_file = os.path.join(self.data, "fake_usage_state.json")
        with open(fake_agy, "w", encoding="utf-8") as fh:
            fh.write(
                "import json, os, sys\n"
                "state_path = os.environ['FAKE_USAGE_STATE']\n"
                "with open(state_path, encoding='utf-8') as f:\n"
                "    st = json.load(f)\n"
                "args = sys.argv[1:]\n"
                "if args[:1] == ['models']:\n"
                "    print('gemini-4-hydrogen-medium  Gemini 4 Hydrogen (Medium)')\n"
                "    sys.exit(0)\n"
                "if args[:2] == ['usage', '--json']:\n"
                "    idx = st['count']\n"
                "    st['count'] += 1\n"
                "    with open(state_path, 'w', encoding='utf-8') as f:\n"
                "        json.dump(st, f)\n"
                "    seq = st['responses']\n"
                "    resp = seq[idx] if idx < len(seq) else seq[-1]\n"
                "    if resp.get('stderr'):\n"
                "        sys.stderr.write(resp['stderr'])\n"
                "    if resp.get('stdout') is not None:\n"
                "        sys.stdout.write(resp['stdout'])\n"
                "    sys.exit(resp.get('exit', 0))\n"
                "sys.exit(1)\n"
            )

        def _valid_usage(frac):
            return json.dumps({
                "command": {
                    "data": {
                        "groups": [{
                            "name": "Gemini Models",
                            "description": "Models within this group: Gemini 4 Hydrogen",
                            "buckets": [
                                {"window": "weekly", "remaining_fraction": frac, "reset_time": "2026-12-17T00:00:00Z"},
                                {"window": "5h", "remaining_fraction": frac, "reset_time": "2026-12-11T10:00:00Z"},
                            ],
                        }]
                    }
                }
            })

        def _run_with(responses, delays="0,0"):
            with open(state_file, "w", encoding="utf-8") as fh:
                json.dump({"count": 0, "responses": responses}, fh)
            env = dict(
                self.env,
                AGYCTL_AGY=fake_agy,
                FAKE_USAGE_STATE=state_file,
                AGYCTL_USAGE_RETRY_DELAYS=delays,
            )
            t0 = time.monotonic()
            rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-medium"], env)
            elapsed = time.monotonic() - t0
            with open(state_file, encoding="utf-8") as fh:
                count = json.load(fh)["count"]
            return rc, d, so, count, elapsed

        # (a) fails once then succeeds -> gate passes, attempts=2
        rc, d, so, count, _ = _run_with([
            {"exit": 2, "stderr": "transient error"},
            {"exit": 0, "stdout": _valid_usage(0.9)},
        ])
        self.assertEqual(rc, 0, so)
        self.assertFalse(d["blocked"])
        self.assertEqual(d["attempts"], 2)
        self.assertEqual(count, 2)

        # (b) fails 3 times -> status unknown, quota-gate exit 8, exactly 3 attempts
        with open(state_file, "w", encoding="utf-8") as fh:
            json.dump({"count": 0, "responses": [{"exit": 2, "stderr": "down"}]}, fh)
        env_b = dict(self.env, AGYCTL_AGY=fake_agy, FAKE_USAGE_STATE=state_file, AGYCTL_USAGE_RETRY_DELAYS="0,0")
        rc_u, du, sou, _ = H.run_ctl_inproc(["usage"], env_b)
        self.assertEqual(rc_u, 0, sou)
        self.assertEqual(du["status"], "unknown")
        self.assertEqual(du["attempts"], 3)
        self.assertEqual(len(du["errors"]), 3)

        rc, d, so, count, _ = _run_with([{"exit": 2, "stderr": "down"}])
        self.assertEqual(rc, 8, so)
        self.assertTrue(d["blocked"])
        self.assertEqual(d["reason"], "quota_unknown")
        self.assertEqual(d["attempts"], 3)
        self.assertEqual(count, 3)

        # (c) known usage below reserve -> exit 8 with 1 attempt and no delay
        rc, d, so, count, elapsed = _run_with(
            [{"exit": 0, "stdout": _valid_usage(0.10)}],
            delays="5,15",
        )
        self.assertEqual(rc, 8, so)
        self.assertTrue(d["blocked"])
        self.assertEqual(d["reason"], "below_reserve")
        self.assertEqual(d["attempts"], 1)
        self.assertEqual(count, 1)
        self.assertLess(elapsed, 2.0)

        # (d) malformed JSON then valid -> passes
        rc, d, so, count, _ = _run_with([
            {"exit": 0, "stdout": "{not valid json"},
            {"exit": 0, "stdout": _valid_usage(0.85)},
        ])
        self.assertEqual(rc, 0, so)
        self.assertFalse(d["blocked"])
        self.assertEqual(d["attempts"], 2)
        self.assertEqual(count, 2)

    def test_quota_record_overage_treated_as_limit(self):
        errp = os.path.join(self.data, "overage.txt")
        with open(errp, "w", encoding="utf-8") as fh:
            fh.write("Please enable overage or upgrade your subscription to continue.\n")
        rc, d, so, _ = H.run_ctl_inproc(["quota-record", "--stderr-file", errp, "--model", "claude-sonnet-5-5-medium"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["event"], "quota_exhausted")
        self.assertEqual(d["pool"], "Claude and GPT models")
        self.assertIn("billing_note", d)

    def test_models_select_pool_switch_and_all_blocked(self):
        env = self._scn_env({"usage": {"groups": {
            "Gemini Models": {"weekly": 0.10, "5h": 0.90, "weekly_reset": "2026-12-17T00:00:00Z"},
            "Claude and GPT models": {"weekly": 0.90, "5h": 0.90},
        }}})
        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "feature", "--complexity", "normal"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["model"], "claude-sonnet-5-5-medium")
        self.assertEqual(d["pool"], "Claude and GPT models")

        # Both pools blocked -> exit 8 with earliest resume time
        env = self._scn_env({"usage": {"groups": {
            "Gemini Models": {"weekly": 0.10, "5h": 0.90, "weekly_reset": "2026-12-17T00:00:00Z"},
            "Claude and GPT models": {"weekly": 0.90, "5h": 0.05, "5h_reset": "2026-12-10T09:00:00Z"},
        }}})
        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "feature", "--complexity", "normal"], env)
        self.assertEqual(rc, 8, so)
        self.assertEqual(d["resume_after_utc"], "2026-12-10T09:00:00Z")

    def test_models_select_escalation_and_bounds(self):
        env = self._scn_env({})
        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "fix", "--complexity", "simple"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["model"], "gemini-4-hydrogen-low")

        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "fix", "--complexity", "normal"], env)
        self.assertEqual(d["model"], "gemini-4-hydrogen-medium")

        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "fix", "--complexity", "normal", "--failures", "1"], env)
        self.assertEqual(d["model"], "gemini-4-carbon-medium")
        self.assertFalse(any(m.endswith("-high") for m in d["candidates"]))
        self.assertFalse(any(m.endswith("-xhigh") for m in d["candidates"]))

        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "fix", "--complexity", "normal", "--failures", "2"], env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(any(m.endswith("-high") for m in d["candidates"]))
        self.assertFalse(any(m.endswith("-xhigh") for m in d["candidates"]))

        rc, d, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "arch", "--complexity", "complex"], env)
        self.assertEqual(d["model"], "gemini-4-carbon-medium")
        self.assertTrue(any(m.endswith("-high") for m in d["candidates"]))
        self.assertFalse(any(m.endswith("-xhigh") for m in d["candidates"]))

    def test_outcome_deltas_and_learning(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        for it in (1, 2, 3):
            env_b = self._scn_env({"usage": {"groups": {
                "Gemini Models": {"weekly": 0.90, "5h": 0.90},
                "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
            }}})
            rc, d, so, _ = H.run_ctl_inproc(["usage-snapshot", self.proj, "--iteration", str(it), "--label", "before"], env_b)
            self.assertEqual(rc, 0, so)
            env_a = self._scn_env({"usage": {"groups": {
                "Gemini Models": {"weekly": 0.88, "5h": 0.85},
                "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
            }}})
            rc, d, so, _ = H.run_ctl_inproc(["usage-snapshot", self.proj, "--iteration", str(it), "--label", "after"], env_a)
            self.assertEqual(rc, 0, so)
            rc, d, so, _ = H.run_ctl_inproc(["outcome", self.proj, "--iteration", str(it),
                                      "--model", "gemini-4-hydrogen-low", "--category", "bugfix", "--result", "pass"], env_a)
            self.assertEqual(rc, 0, so)
            self.assertEqual(d["deltas"]["Gemini Models"]["5h"], 0.05)
            self.assertEqual(d["deltas"]["Gemini Models"]["weekly"], 0.02)
            if it < 3:
                rc, s, _, _ = H.run_ctl_inproc(["models", "--select", "--category", "bugfix", "--complexity", "normal"], env_a)
                self.assertEqual(s["model"], "gemini-4-hydrogen-medium", "must not lower before 3 clean passes")

        # After 3 clean passes, normal starts at gemini-4-hydrogen-low
        env_ok = self._scn_env({})
        rc, s, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "bugfix", "--complexity", "normal"], env_ok)
        self.assertEqual(rc, 0, so)
        self.assertEqual(s["model"], "gemini-4-hydrogen-low")
        # Failure escalation still applies on top of learned start
        rc, s, so, _ = H.run_ctl_inproc(["models", "--select", "--category", "bugfix", "--complexity", "normal", "--failures", "1"], env_ok)
        self.assertEqual(s["model"], "gemini-4-hydrogen-medium")

    def test_d2_golden_models_select_matrix(self):
        # Golden matrix: simple/normal/complex x failures 0..3 x quota states (normal, gemini below reserve, unknown)
        expected = {
            "normal": {
                "simple": ["gemini-4-hydrogen-low", "gemini-4-hydrogen-medium", "gemini-4-carbon-medium", "gemini-4-neon-medium"],
                "normal": ["gemini-4-hydrogen-medium", "gemini-4-carbon-medium", "gemini-4-neon-medium", "claude-sonnet-5-5-medium"],
                "complex": ["gemini-4-carbon-medium", "gemini-4-neon-medium", "claude-sonnet-5-5-medium", "gemini-4-carbon-high"],
            },
            "gemini_below_reserve": {
                "simple": ["claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium"],
                "normal": ["claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium"],
                "complex": ["claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-medium", "claude-opus-5-5-medium"],
            },
        }
        def _scn_file(name, scenario):
            p = os.path.join(self.data, f"scn_{name}.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(scenario, fh)
            return dict(self.env, MOCK_AGY_SCENARIO=p)

        scn_normal = _scn_file("normal", {"usage": {"groups": {
            "Gemini Models": {"weekly": 0.90, "5h": 0.90},
            "Claude and GPT models": {"weekly": 0.90, "5h": 0.90},
        }}})
        scn_low_gem = _scn_file("low_gem", {"usage": {"groups": {
            "Gemini Models": {"weekly": 0.90, "5h": 0.10, "5h_reset": "2026-12-12T10:00:00Z"},
            "Claude and GPT models": {"weekly": 0.90, "5h": 0.90},
        }}})
        scn_unknown = _scn_file("unknown", {"usage": "malformed"})

        for qlabel, qenv, exp_map in (
            ("normal", scn_normal, expected["normal"]),
            ("gemini_below_reserve", scn_low_gem, expected["gemini_below_reserve"]),
        ):
            for comp in ("simple", "normal", "complex"):
                for fail in range(4):
                    rc, d, so, _ = H.run_ctl_inproc(
                        ["models", "--select", "--category", "feature", "--complexity", comp, "--failures", str(fail)],
                        qenv,
                    )
                    self.assertEqual(rc, 0, (qlabel, comp, fail, so))
                    self.assertEqual(d["model"], exp_map[comp][fail], (qlabel, comp, fail, d))

        for comp in ("simple", "normal", "complex"):
            for fail in range(4):
                rc, d, so, _ = H.run_ctl_inproc(
                    ["models", "--select", "--category", "feature", "--complexity", comp, "--failures", str(fail)],
                    scn_unknown,
                )
                self.assertEqual(rc, 8, (comp, fail, so))
                self.assertTrue(d["blocked"])
                self.assertEqual(d["reason"], "all_candidates_blocked")

    def test_d2_decision_record_persistence_cap_and_link(self):
        # Include an xhigh model and a missing model in a custom ladder + mark one invalid + hit limit on Gemini
        ladder = [
            "gemini-4-hydrogen-low",
            "gemini-4-hydrogen-medium",
            "missing-model-1",
            "gemini-4-carbon-medium",
            "gemini-4-neon-xhigh",
            "claude-sonnet-5-5-medium",
            "gemini-4-carbon-high",
            "claude-opus-5-5-medium",
        ]
        rc_c, _, so_c, _ = H.run_ctl_inproc(["config", "set", "ladder", json.dumps(ladder)], self.env)
        self.assertEqual(rc_c, 0, so_c)
        with open(os.path.join(self.data, "invalid-models.json"), "w", encoding="utf-8") as fh:
            json.dump(["gemini-4-carbon-medium"], fh)
        with open(os.path.join(self.data, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump({"pools": {"Gemini Models": {"blocked": True, "reset_utc": "2099-01-01T00:00:00Z"}}, "history": []}, fh)

        env = self._scn_env({"usage": {"groups": {
            "Gemini Models": {"weekly": 0.90, "5h": 0.90},
            "Claude and GPT models": {"weekly": 0.85, "5h": 0.80},
        }}})
        rc, d, so, _ = H.run_ctl_inproc(
            ["models", "--select", "--category", "bugfix", "--complexity", "normal", "--failures", "0"], env
        )
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["model"], "claude-sonnet-5-5-medium")
        dec = d["decision"]
        self.assertEqual(d["decision_id"], dec["decision_id"])
        expected_pv = "ladder-v1:" + hashlib.sha256(json.dumps(ladder, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
        self.assertEqual(d["policy_version"], expected_pv)
        self.assertEqual(dec["policy_version"], expected_pv)
        self.assertEqual(dec["complexity"], "normal")
        self.assertEqual(dec["failures"], 0)
        self.assertEqual(dec["category"], "bugfix")
        self.assertEqual(dec["start_index"], 1)
        self.assertIn("Gemini Models", dec["quota_snapshot"])
        self.assertIn("Claude and GPT models", dec["quota_snapshot"])
        self.assertTrue(dec["quota_snapshot"]["Gemini Models"]["limit_hit"])

        by_model = {c["model"]: c for c in dec["candidates"]}
        self.assertEqual(len(dec["candidates"]), len(ladder))
        self.assertEqual((by_model["gemini-4-hydrogen-low"]["status"], by_model["gemini-4-hydrogen-low"]["reason"]), ("filtered", "before_start_index"))
        self.assertEqual((by_model["gemini-4-hydrogen-medium"]["status"], by_model["gemini-4-hydrogen-medium"]["reason"]), ("rejected", "limit_hit"))
        self.assertEqual((by_model["missing-model-1"]["status"], by_model["missing-model-1"]["reason"]), ("filtered", "not_in_agy_models"))
        self.assertEqual((by_model["gemini-4-carbon-medium"]["status"], by_model["gemini-4-carbon-medium"]["reason"]), ("filtered", "invalid_model"))
        self.assertEqual((by_model["gemini-4-neon-xhigh"]["status"], by_model["gemini-4-neon-xhigh"]["reason"]), ("filtered", "filtered_xhigh"))
        self.assertEqual((by_model["gemini-4-carbon-high"]["status"], by_model["gemini-4-carbon-high"]["reason"]), ("filtered", "filtered_high_tier"))
        self.assertEqual(by_model["claude-sonnet-5-5-medium"]["status"], "selected")
        self.assertEqual(by_model["claude-opus-5-5-medium"]["status"], "not_reached")

        # Persisted in model-decisions.jsonl
        jpath = os.path.join(self.data, "model-decisions.jsonl")
        self.assertTrue(os.path.isfile(jpath))
        with open(jpath, encoding="utf-8") as fh:
            lines = [json.loads(ln) for ln in fh if ln.strip()]
        self.assertEqual(lines[-1]["decision_id"], d["decision_id"])

        # record-dispatch --decision-id links decision, absent -> manual
        H.run_ctl_inproc(["init-project", self.proj], env)
        H.run_ctl_inproc(["lock", "acquire", self.proj], env)
        rc1, rd1, so1, _ = H.run_ctl_inproc(
            ["record-dispatch", self.proj, "--iteration", "1", "--run-id", "r-dec-1",
             "--model", d["model"], "--reason", d["reason"], "--decision-id", d["decision_id"]],
            env,
        )
        self.assertEqual(rc1, 0, so1)
        self.assertEqual(rd1["dispatch"]["decision_id"], d["decision_id"])
        self.assertEqual(rd1["dispatch"]["selection_mode"], "select")

        rc2, rd2, so2, _ = H.run_ctl_inproc(
            ["record-dispatch", self.proj, "--iteration", "2", "--run-id", "r-man-2",
             "--model", "gemini-4-hydrogen-medium", "--reason", "manual pick"],
            env,
        )
        self.assertEqual(rc2, 0, so2)
        self.assertIsNone(rd2["dispatch"]["decision_id"])
        self.assertEqual(rd2["dispatch"]["selection_mode"], "manual")

        # Size cap helper test: keep file bounded under max_bytes
        cap_path = os.path.join(self.data, "capped.jsonl")
        for idx in range(10):
            H.agyctl.append_jsonl_capped(cap_path, {"idx": idx, "pad": "x" * 120}, max_bytes=450)
        self.assertLessEqual(os.path.getsize(cap_path), 450)
        with open(cap_path, encoding="utf-8") as fh:
            kept = [json.loads(ln)["idx"] for ln in fh if ln.strip()]
        self.assertEqual(kept[-1], 9)
        self.assertLess(len(kept), 10)

    def test_ensure_marketplace_and_add_dependency(self):
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump({"env": {}}, fh)
        rc, d, so, _ = H.run_ctl_inproc(["ensure"], self.env)
        self.assertIn("consent_add_dependency_marketplace", d["actions"], so)

        fake_claude = os.path.join(self.data, "fake_claude.py")
        claude_log = os.path.join(self.data, "claude.log")
        with open(fake_claude, "w", encoding="utf-8") as fh:
            fh.write("import json, os, sys\n"
                     "with open(os.environ['FAKE_CLAUDE_LOG'], 'a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                     "print('added')\n")
        env = dict(self.env, AGYCTL_CLAUDE=fake_claude, FAKE_CLAUDE_LOG=claude_log)
        rc, d, so, _ = H.run_ctl_inproc(["add-dependency-marketplace"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["status"], "planned")
        self.assertFalse(os.path.exists(claude_log))

        rc, d, so, _ = H.run_ctl_inproc(["add-dependency-marketplace", "--yes"], env)
        self.assertEqual(rc, 0, so)
        with open(claude_log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh]
        self.assertEqual(calls, [["plugin", "marketplace", "add", "artcar12/agent-delegation-mcp"]])

    def test_masked_failure_lint_refuses_each_pattern_and_allows_with_flag(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        bad_cmds = [
            "python -m unittest | tail -n 5",
            "python -m unittest | head -n 5",
            "python -m unittest | grep OK",
            "python -m unittest | findstr OK",
            "python -m unittest | Select-Object -Last 5",
            "python -m unittest || true",
            "python -m unittest; exit 0",
        ]
        for cmd in bad_cmds:
            rc, d, so, _ = H.run_ctl_inproc(["test", self.proj, "--cmd", cmd], self.env)
            self.assertEqual(rc, 9, (cmd, so))
            self.assertFalse(d["ok"])
            self.assertIn("fix", d)
        rc, d, so, _ = H.run_ctl_inproc(["test", self.proj, "--cmd", "python -c \"print('ok')\" | findstr ok", "--allow-pipe"],
                                 self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["ok"])

    def test_compaction_capsule_pre_compact_and_session_start(self):
        # Outside a workflow project -> silent, exit 0
        outside = H.new_dir("outside-compact")
        try:
            p_out = subprocess.run([sys.executable, "-B", H.AGYCTL, "hook-pre-compact"], cwd=outside,
                                   env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(p_out.returncode, 0)
            self.assertEqual(p_out.stdout.strip(), "")
        finally:
            H.rmtree(outside)

        # Inside a workflow project -> <= 20 lines with required fields
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        H.run_ctl_inproc(["state", self.proj, "--iteration", "3", "--req", "R1", "--text", "Add feature"], self.env)
        H.run_ctl_inproc(["finding", self.proj, "--id", "F1", "--req", "R1", "--text", "Missing edge case"], self.env)
        p_in = subprocess.run([sys.executable, "-B", H.AGYCTL, "hook-pre-compact"], cwd=self.proj,
                              env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(p_in.returncode, 0)
        lines = [l for l in p_in.stdout.splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 20, lines)
        joined = p_in.stdout
        self.assertIn("Iteration: 3", joined)
        self.assertIn("Last verified commit:", joined)
        self.assertIn("Quota blocks:", joined)
        self.assertIn("F1", joined)
        self.assertIn("R1 [OPEN]", joined)
        self.assertIn("Next:", joined)

        # SessionStart with source=compact prints the same capsule
        p_ss = subprocess.run([sys.executable, "-B", H.AGYCTL, "hook-session-start"], cwd=self.proj,
                              env=self.env, capture_output=True, text=True,
                              input=json.dumps({"cwd": self.proj, "source": "compact"}))
        self.assertEqual(p_ss.returncode, 0)
        self.assertEqual(p_ss.stdout, p_in.stdout)

        # Malformed stdin exits 0
        p_bad = subprocess.run([sys.executable, "-B", H.AGYCTL, "hook-pre-compact"], cwd=self.proj,
                               env=self.env, capture_output=True, text=True, input="{bad json")
        self.assertEqual(p_bad.returncode, 0)

        # hooks.json has PreCompact and SessionStart compact matcher
        with open(os.path.join(H.PLUGIN_ROOT, "hooks", "hooks.json"), encoding="utf-8") as fh:
            hooks = json.load(fh)
        self.assertIn("PreCompact", hooks["hooks"])
        self.assertIn("hook-pre-compact", hooks["hooks"]["PreCompact"][0]["hooks"][0]["command"])
        ss_matchers = {m["matcher"]: m["hooks"][0]["command"] for m in hooks["hooks"]["SessionStart"]}
        self.assertIn("compact", ss_matchers)
        self.assertIn("hook-pre-compact", ss_matchers["compact"])

    def test_preflight_injectable_procs_json(self):
        empty_p = os.path.join(self.data, "procs-empty.json")
        with open(empty_p, "w", encoding="utf-8") as fh:
            json.dump([], fh)
        rc, d, so, _ = H.run_ctl_inproc(["preflight"], dict(self.env, AGYCTL_PROCS_JSON=empty_p))
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["ok"])

        busy_p = os.path.join(self.data, "procs-busy.json")
        with open(busy_p, "w", encoding="utf-8") as fh:
            json.dump([{"pid": 99999, "ppid": 1, "name": "agy.exe",
                        "command_line": "agy.exe --dangerously-skip-permissions --print hi"}], fh)
        rc, d, so, _ = H.run_ctl_inproc(["preflight"], dict(self.env, AGYCTL_PROCS_JSON=busy_p))
        self.assertEqual(rc, 3, so)
        self.assertFalse(d["ok"])
        self.assertEqual(len(d["plugin_agy"]), 1)

    @H.slow
    def test_guard_force_json_and_run_result_tokens_and_outcomes(self):
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        H.run_ctl_inproc(["state", self.proj, "--iteration", "1", "--req", "R1", "--text", "Do X"], self.env)
        H.set_scenario(self.proj, {"runs": [
            [{"stdout": "done 1", "usage": {"input_tokens": 200, "output_tokens": 50, "thinking_tokens": 10, "total_tokens": 250}}],
            [{"denied_actions": [{"tool": "Bash", "reason": "needs approval"}], "exit": 0}],
            [{"quota_429": True}],
        ]})

        # Run 1: guard with AGY_GUARD_FORCE_JSON=1 appends --output-format json
        p1, rec1 = H.start_dispatch(self.proj, self.data, "run-json-ok",
                                    extra_env={"AGY_GUARD_FORCE_JSON": "1"})
        rc1 = p1.wait(timeout=120)
        H.finish_record(self.data, rec1, rc1)
        self.assertEqual(rc1, 0)
        rc, rr1, so, _ = H.run_ctl_inproc(["run-result", "--from-run", "run-json-ok", "--project-dir", self.proj,
                                    "--iteration", "1", "--category", "bugfix"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(rr1["outcome"], "pass")
        self.assertEqual(rr1["usage"]["total_tokens"], 250)
        self.assertTrue(rr1["counts_against_model_learning"])
        log = H.read_mock_log(self.proj)
        self.assertEqual(log[0]["output_format"], "json")

        # Verify state.json + model-stats.json recorded tokens
        with open(os.path.join(self.proj, ".agent-runs", "antigravity-dev", "state.json"), encoding="utf-8") as fh:
            st = json.load(fh)
        self.assertEqual(st["tokens_by_iteration"]["1"]["total_tokens"], 250)
        with open(os.path.join(self.data, "model-stats.json"), encoding="utf-8") as fh:
            ms = json.load(fh)
        ent = ms["by_model_category"]["gemini-4-hydrogen-high::bugfix"]
        self.assertEqual(ent["tokens"]["total_tokens"], 250)

        # Run 2: denied_actions -> needs_permission, does not count against model learning
        p2, rec2 = H.start_dispatch(self.proj, self.data, "run-json-perm",
                                    extra_env={"AGY_GUARD_FORCE_JSON": "1"})
        rc2 = p2.wait(timeout=120)
        H.finish_record(self.data, rec2, rc2)
        rc, rr2, so, _ = H.run_ctl_inproc(["run-result", "--from-run", "run-json-perm"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(rr2["outcome"], "needs_permission")
        self.assertFalse(rr2["counts_against_model_learning"])
        rc, out2, so, _ = H.run_ctl_inproc(["outcome", self.proj, "--iteration", "1", "--model", "gemini-4-hydrogen-high",
                                     "--category", "bugfix", "--result", "needs_permission"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertFalse(out2["counts_against_model_learning"])
        self.assertEqual(out2["stats"]["fails"], 0)
        self.assertEqual(out2["stats"]["runs"], 0)

        # Run 3: exit 3 + AGY_ERROR RESOURCE_EXHAUSTED -> quota, does not count against model learning
        p3, rec3 = H.start_dispatch(self.proj, self.data, "run-json-quota",
                                    extra_env={"AGY_GUARD_FORCE_JSON": "1"})
        rc3 = p3.wait(timeout=120)
        H.finish_record(self.data, rec3, rc3)
        self.assertEqual(rc3, 3)
        rc, rr3, so, _ = H.run_ctl_inproc(["run-result", "--from-run", "run-json-quota"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(rr3["outcome"], "quota")
        self.assertFalse(rr3["counts_against_model_learning"])
        rc, out3, so, _ = H.run_ctl_inproc(["outcome", self.proj, "--iteration", "1", "--model", "gemini-4-hydrogen-high",
                                     "--category", "bugfix", "--result", "quota"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertFalse(out3["counts_against_model_learning"])
        self.assertEqual(out3["stats"]["fails"], 0)
        self.assertEqual(out3["stats"]["runs"], 0)


@H.slow
class RealAgyReadOnlyTests(unittest.TestCase):
    """REAL: read-only agyctl usage and models --select against the real agy CLI (no dispatch)."""

    def setUp(self):
        self.data = H.new_dir("realdata")
        self.env = H.ctl_env(self.data)
        self.env.pop("AGYCTL_AGY", None)

    def tearDown(self):
        H.rmtree(self.data)

    def test_real_agy_usage_and_select(self):
        if not shutil.which("agy"):
            self.skipTest("agy not found on PATH (real-environment test)")
        rc, u, so, se = H.run_ctl(["usage", "--json"], self.env, timeout=180)
        self.assertEqual(rc, 0, (so, se))
        self.assertEqual(u["status"], "known", u)
        self.assertIn("Gemini Models", u["pools"])
        self.assertIn("Claude and GPT models", u["pools"])
        rc, d, so, se = H.run_ctl(["models", "--select", "--category", "feature", "--complexity", "normal"],
                                  self.env, timeout=180)
        self.assertEqual(rc, 0, (so, se))
        self.assertEqual(d["model"], "gemini-4-hydrogen-medium")

    def test_real_probe_json_parsed_by_run_result(self):
        probe_path = os.path.join(H.REPO_ROOT, "docs", "evidence", "agy-json-probe.json")
        self.assertTrue(os.path.isfile(probe_path), "missing real probe evidence: " + probe_path)
        runs_dir = os.path.join(self.data, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "real-json-probe",
            "cli": "agy",
            "pid": 0,
            "cwd": self.data,
            "model": "gemini-4-hydrogen-low",
            "stdout_path": probe_path,
            "stderr_path": os.path.join(runs_dir, "real-json-probe.err"),
            "state": "finished",
            "exit_code": 0,
        })
        rc, rr, so, se = H.run_ctl(["run-result", "--from-run", "real-json-probe"], self.env)
        self.assertEqual(rc, 0, (so, se))
        self.assertTrue(rr["ok"])
        self.assertEqual(rr["status"], "SUCCESS")
        self.assertEqual(rr["response"].strip(), "OK")
        self.assertEqual(rr["outcome"], "pass")
        self.assertGreater(rr["usage"]["total_tokens"], 0)
        self.assertGreater(rr["duration_seconds"], 0)


class SimulatedIteration18Tests(unittest.TestCase):
    """SIMULATED: P-1 OS env overrides, P-2 pending requirements, P-4 stale PID preflight."""

    def setUp(self):
        self.data = H.new_dir("it18data")
        self.cfg = H.new_dir("it18cfg")
        self.settings = os.path.join(self.cfg, "settings.json")
        self.reg_file = os.path.join(self.data, "fake-reg.json")
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump({"extraKnownMarketplaces": {"agent-delegation-mcp": {}}}, fh)
        self.env = H.ctl_env(self.data, settings=self.settings)
        self.env["AGYCTL_FAKE_REG_JSON"] = self.reg_file
        self.env["AGYCTL_PROCS_JSON"] = "[]"
        self.env["AGYCTL_CSC"] = ""
        self.env.pop("AGY_BIN", None)

    def tearDown(self):
        H.rmtree(self.data)
        H.rmtree(self.cfg)

    def test_p1_hkcu_override_set_user_env_and_uninstall_restore(self):
        rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, (so, se))
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({
                "hkcu": {
                    "AGY_BIN": {"value": r"C:\Users\Test\old\agy.exe", "type": "REG_EXPAND_SZ"},
                    "MCP_TIMEOUT": {"value": "120000", "type": "REG_SZ"},
                },
                "hklm": {},
            }, fh)
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertIn("consent_update_user_env", ens["actions"])
        self.assertNotIn("restart_claude", ens["actions"])
        keys = [item["key"] for item in ens["details"]["consent_update_user_env"]]
        self.assertEqual(keys, ["AGY_BIN"])

        # Plan-only without --yes
        rc, plan, so, _ = H.run_ctl_inproc(["set-user-env"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertFalse(plan["yes"])
        self.assertEqual(plan["status"], "planned")
        self.assertIn("AGY_BIN", plan["changes"])

        # Apply with --yes, preserving REG_EXPAND_SZ
        rc, applied, so, _ = H.run_ctl_inproc(["set-user-env", "--yes"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(applied["yes"])
        self.assertEqual(applied["status"], "applied")
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_after = json.load(fh)
        self.assertEqual(reg_after["hkcu"]["AGY_BIN"]["type"], "REG_EXPAND_SZ")
        self.assertIn("agy-guard.exe", reg_after["hkcu"]["AGY_BIN"]["value"])

        # Uninstall restores exact previous value and type
        rc, un, so, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertIn("AGY_BIN", un["hkcu_restored"])
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_restored = json.load(fh)
        self.assertEqual(reg_restored["hkcu"]["AGY_BIN"]["value"], r"C:\Users\Test\old\agy.exe")
        self.assertEqual(reg_restored["hkcu"]["AGY_BIN"]["type"], "REG_EXPAND_SZ")

    def test_p1_hklm_blocked_parent_override_and_loop_breaker(self):
        rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, (so, se))

        # HKLM override -> blocked_machine_env
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {"AGY_BIN": r"C:\Program Files\agy\agy.exe"}}, fh)
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertIn("blocked_machine_env", ens["actions"])
        self.assertIn("administrator", ens["details"]["blocked_machine_env_note"].lower())

        # AUD-O1-01 withdrawn: differing OS/process env MUST fail closed with env_override_parent
        # even when settings.json holds the correct AGY_BIN.
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)
        env_parent = dict(self.env, AGY_BIN=r"C:\other\agy.exe", AGYCTL_PROCS_JSON="[]")
        rc, ens2, so, _ = H.run_ctl_inproc(["ensure"], env_parent)
        self.assertEqual(rc, 0, so)
        self.assertIn("env_override_parent", ens2["actions"])
        self.assertNotIn("restart_claude", ens2["actions"])
        self.assertNotIn("restart_loop", ens2["actions"])
        self.assertEqual(ens2["details"]["effective_env"]["AGY_BIN"]["source"], "settings_json")

        # When settings.json lacks AGY_BIN (unset) and process env has a wrong value -> env_override_parent
        with open(self.settings, encoding="utf-8") as fh:
            s_missing = json.load(fh)
        s_missing["env"].pop("AGY_BIN", None)
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump(s_missing, fh, indent=2)
        rc, ens_proc, so, _ = H.run_ctl_inproc(["ensure", "--no-setup"], env_parent)
        self.assertEqual(rc, 0, so)
        self.assertIn("env_override_parent", ens_proc["actions"])
        self.assertEqual(ens_proc["details"]["effective_env"]["AGY_BIN"]["source"], "process_env")

    def test_p2_pending_requirements_save_read_clear(self):
        proj = H.new_dir("it18proj")
        try:
            rc, saved, so, _ = H.run_ctl_inproc(
                ["pending-req", proj, "--requirements", "R1 add, R2 mul", "--budget", "4"], self.env
            )
            self.assertEqual(rc, 0, so)
            self.assertTrue(saved["saved"])
            rc, got, so, _ = H.run_ctl_inproc(["pending-req", proj], self.env)
            self.assertEqual(rc, 0, so)
            self.assertTrue(got["found"])
            self.assertEqual(got["entry"]["requirements"], "R1 add, R2 mul")
            self.assertEqual(got["entry"]["budget"], 4)
            rc, clr, so, _ = H.run_ctl_inproc(["pending-req", proj, "--clear"], self.env)
            self.assertEqual(rc, 0, so)
            self.assertTrue(clr["cleared"])
            rc, got2, so, _ = H.run_ctl_inproc(["pending-req", proj], self.env)
            self.assertEqual(rc, 0, so)
            self.assertFalse(got2["found"])
        finally:
            H.rmtree(proj)

    def test_p4_preflight_stale_pid_reused(self):
        runs_dir = os.path.join(self.data, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        env = dict(self.env)
        env["AGY_GUARD_STATE_DIR"] = runs_dir
        # Record 1: PID reused by powershell.exe -> stale
        H.write_record(runs_dir, {
            "schema": 1, "run_id": "rec-ps", "pid": 9991,
            "started_at": "2026-12-10T10:00:00Z", "state": "running",
        })
        # Record 2: PID reused by newer agy.exe (> +5s) -> stale
        H.write_record(runs_dir, {
            "schema": 1, "run_id": "rec-newer", "pid": 9992,
            "started_at": "2026-12-10T10:00:00Z", "state": "running",
        })
        env["AGYCTL_PROCS_JSON"] = json.dumps([
            {"pid": 9991, "ppid": 1, "name": "powershell.exe", "command_line": "pwsh",
             "creation_date": "2026-12-10T10:00:01Z"},
            {"pid": 9992, "ppid": 1, "name": "agy.exe", "command_line": "agy.exe",
             "creation_date": "2026-12-10T10:00:10Z"},
        ])
        rc, pf, so, _ = H.run_ctl_inproc(["preflight"], env)
        self.assertEqual(rc, 0, so)
        self.assertTrue(pf["ok"])
        self.assertEqual(pf["live_run_records"], [])
        reasons = {r["run_id"]: r["reason"] for r in pf["stale_run_records"]}
        self.assertEqual(reasons["rec-ps"], "pid_reused_wrong_image")
        self.assertEqual(reasons["rec-newer"], "pid_reused_newer_creation_time")
        with open(os.path.join(runs_dir, "rec-ps.json"), encoding="utf-8") as fh:
            self.assertTrue(json.load(fh)["stale"])

        # Record 3: live agy-guard.exe within +5s -> preflight exit 3
        H.write_record(runs_dir, {
            "schema": 1, "run_id": "rec-live", "pid": 9993,
            "started_at": "2026-12-10T10:00:00Z", "state": "running",
        })
        env["AGYCTL_PROCS_JSON"] = json.dumps([
            {"pid": 9993, "ppid": 1, "name": "agy-guard.exe", "command_line": "agy-guard.exe",
             "creation_date": "2026-12-10T10:00:02Z"},
        ])
        rc, pf2, so, _ = H.run_ctl_inproc(["preflight"], env)
        self.assertEqual(rc, 3, so)
        self.assertFalse(pf2["ok"])
        self.assertEqual([r["run_id"] for r in pf2["live_run_records"]], ["rec-live"])


class SimulatedIteration21Tests(unittest.TestCase):
    """SIMULATED: RC-D1 (a, b, c) guard-bypass prevention and RC-D3 skill CTL syntax validation."""

    def setUp(self):
        self.data = H.new_dir("it21data")
        self.settings = os.path.join(self.data, "cfg", "settings.json")
        H.write_installed_plugins(os.path.dirname(self.settings))
        self.env = H.ctl_env(self.data, self.settings, {
            "AGYCTL_FAKE_REG_JSON": os.path.join(self.data, "fake-reg.json"),
            "AGYCTL_PROCS_JSON": "[]",
        })
        with open(self.env["AGYCTL_FAKE_REG_JSON"], "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)

    def tearDown(self):
        H.rmtree(self.data)

    def _run_hook(self, payload, env=None):
        return subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-session-start"],
            input=json.dumps(payload),
            env=env or self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )

    def test_rc_d1a_restart_after_setup_and_session_start_hook(self):
        import time
        non_wf = H.new_dir("nonwf")
        try:
            # 1. SessionStart (startup) outside workflow project: prints nothing, records session_start_utc
            p1 = self._run_hook({"source": "startup", "cwd": non_wf})
            self.assertEqual(p1.returncode, 0)
            self.assertEqual(p1.stdout.strip(), "")
            timing_path = os.path.join(self.data, "session-timing.json")
            self.assertTrue(os.path.isfile(timing_path))
            with open(timing_path, encoding="utf-8") as fh:
                t1 = json.load(fh)
            self.assertTrue(t1.get("session_start_utc"))

            # 2. Setup runs in the same session -> setup_utc > session_start_utc
            time.sleep(0.02)
            rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
            self.assertEqual(rc, 0, (so, se))
            with open(self.settings, "r", encoding="utf-8") as fh:
                s = json.load(fh)
            s["extraKnownMarketplaces"] = {
                "agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}}
            }
            with open(self.settings, "w", encoding="utf-8") as fh:
                json.dump(s, fh)

            # Even if Bash env already has AGY_BIN=agy-guard.exe, ensure MUST return restart_claude
            guard_env = dict(self.env, AGY_BIN=os.path.join(self.data, "bin", "agy-guard.exe"), AGYCTL_PROCS_JSON="[]")
            rc, ens1, so, _ = H.run_ctl_inproc(["ensure"], guard_env)
            self.assertEqual(rc, 0, so)
            self.assertIn("restart_claude", ens1["actions"], so)

            # 3. Compact hook does NOT clear the restart requirement
            p_cmp = self._run_hook({"source": "compact", "cwd": non_wf})
            self.assertEqual(p_cmp.returncode, 0)
            self.assertEqual(p_cmp.stdout.strip(), "")

            # 4. Real SessionStart (startup) after restart -> session_start_utc >= setup_utc -> ensure none
            time.sleep(0.02)
            p2 = self._run_hook({"source": "startup", "cwd": non_wf})
            self.assertEqual(p2.returncode, 0)
            self.assertEqual(p2.stdout.strip(), "")
            rc, ens2, so, _ = H.run_ctl_inproc(["ensure"], guard_env)
            self.assertEqual(rc, 0, so)
            self.assertEqual(ens2["actions"], ["none"], so)
        finally:
            H.rmtree(non_wf)

    def test_rc_d1b_mcp_server_age_check_ensure_and_preflight(self):
        import time
        non_wf = H.new_dir("nonwf_mcp")
        try:
            rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
            self.assertEqual(rc, 0, (so, se))
            with open(self.settings, "r", encoding="utf-8") as fh:
                s = json.load(fh)
            s["extraKnownMarketplaces"] = {
                "agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}}
            }
            with open(self.settings, "w", encoding="utf-8") as fh:
                json.dump(s, fh)
            time.sleep(0.02)
            self._run_hook({"source": "startup", "cwd": non_wf})

            guard_env = dict(self.env, AGY_BIN=os.path.join(self.data, "bin", "agy-guard.exe"), AGYCTL_SELF_PID="44010")
            stale_procs = json.dumps([
                {
                    "pid": 44000,
                    "ppid": 1,
                    "name": "claude.exe",
                    "command_line": "claude.exe",
                    "creation_date": "2020-01-01T00:00:00Z",
                },
                {
                    "pid": 44010,
                    "ppid": 44000,
                    "name": "bash.exe",
                    "command_line": "bash.exe -c python",
                    "creation_date": "2020-01-01T00:00:01Z",
                },
                {
                    "pid": 44100,
                    "ppid": 44000,
                    "name": "python.exe",
                    "command_line": "python -m agy_mcp_server",
                    "creation_date": "2020-01-01T00:00:02Z",
                },
            ])
            env_stale = dict(guard_env, AGYCTL_PROCS_JSON=stale_procs)
            rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env_stale)
            self.assertEqual(rc, 0, so)
            self.assertIn("restart_claude", ens["actions"], so)
            self.assertEqual(ens["details"].get("restart_reason"), "MCP server started before setup")

            rc, pf, so, _ = H.run_ctl_inproc(["preflight"], env_stale)
            self.assertEqual(rc, 3, so)
            self.assertFalse(pf["ok"])
            self.assertEqual(pf.get("action"), "restart_claude")
            self.assertEqual(pf.get("restart_reason"), "MCP server started before setup")
            self.assertEqual(len(pf.get("stale_mcp_servers", [])), 1)

            fresh_procs = json.dumps([
                {
                    "pid": 44000,
                    "ppid": 1,
                    "name": "claude.exe",
                    "command_line": "claude.exe",
                    "creation_date": "2020-01-01T00:00:00Z",
                },
                {
                    "pid": 44010,
                    "ppid": 44000,
                    "name": "bash.exe",
                    "command_line": "bash.exe -c python",
                    "creation_date": "2020-01-01T00:00:01Z",
                },
                {
                    "pid": 44101,
                    "ppid": 44000,
                    "name": "python.exe",
                    "command_line": "python -m agent-delegation agy",
                    "creation_date": "2099-01-01T00:00:00Z",
                },
            ])
            env_fresh = dict(guard_env, AGYCTL_PROCS_JSON=fresh_procs)
            rc, ens_ok, so, _ = H.run_ctl_inproc(["ensure"], env_fresh)
            self.assertEqual(rc, 0, so)
            self.assertEqual(ens_ok["actions"], ["none"], so)

            rc, pf_ok, so, _ = H.run_ctl_inproc(["preflight"], env_fresh)
            self.assertEqual(rc, 0, so)
            self.assertTrue(pf_ok["ok"])
            self.assertEqual(pf_ok.get("stale_mcp_servers"), [])
        finally:
            H.rmtree(non_wf)

    def test_rc_d1c_verify_run_guard_and_bypass(self):
        proj = H.make_project()
        runs_dir = os.path.join(self.data, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        try:
            rc, _, so, _ = H.run_ctl_inproc(["init-project", proj], self.env)
            self.assertEqual(rc, 0, so)
            rc, _, so, _ = H.run_ctl_inproc(["state", proj, "--iteration", "1", "--status", "running"], self.env)
            self.assertEqual(rc, 0, so)

            # Guard run record -> ok (exit 0)
            H.write_record(runs_dir, {
                "schema": 1,
                "run_id": "run-guard-ok",
                "pid": 77001,
                "argv": [os.path.join(self.data, "bin", "agy-guard.exe"), "--print", "hi"],
                "cwd": proj,
                "state": "running",
            })
            rc, vr_ok, so, _ = H.run_ctl_inproc(["verify-run", "run-guard-ok"], self.env)
            self.assertEqual(rc, 0, so)
            self.assertTrue(vr_ok["ok"])
            self.assertTrue(vr_ok["guard_active"])

            # Raw agy run record -> tree-kill + mark blocked + exit 9
            H.write_record(runs_dir, {
                "schema": 1,
                "run_id": "run-raw-bypass",
                "pid": 77002,
                "argv": [r"C:\Users\Test\AppData\Local\agy\bin\agy.EXE", "--dangerously-skip-permissions", "--print", "hi"],
                "cwd": proj,
                "state": "running",
            })
            env_bypass = dict(self.env, AGYCTL_PROCS_JSON=json.dumps([
                {
                    "pid": 77002,
                    "ppid": 1,
                    "name": "agy.EXE",
                    "command_line": "agy.EXE --dangerously-skip-permissions --print hi",
                    "creation_date": "2026-12-10T21:00:00Z",
                }
            ]))
            rc, vr_bad, so, _ = H.run_ctl_inproc(["verify-run", "run-raw-bypass"], env_bypass)
            self.assertEqual(rc, 9, so)
            self.assertFalse(vr_bad["ok"])
            self.assertFalse(vr_bad["guard_active"])
            self.assertIn("Guard bypassed", vr_bad["error"])
            self.assertIn("/antigravity-dev:antigravity-dev resume", vr_bad["next_step"])
            self.assertEqual(vr_bad["cancel"]["pid"], 77002)

            rc, st, so, _ = H.run_ctl_inproc(["state", proj], self.env)
            self.assertEqual(rc, 0, so)
            self.assertEqual(st["status"], "blocked")
            self.assertIn("Guard bypassed", st["stop_reason"])
        finally:
            H.rmtree(proj)

    def test_rc_d3_skill_ctl_commands_parse_with_argparse(self):
        import re
        import shlex
        import importlib.util

        spec = importlib.util.spec_from_file_location("agyctl", H.AGYCTL)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        parser = mod.build_parser()

        skill_dir = os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev")
        md_files = [os.path.join(skill_dir, "SKILL.md")]
        refs_dir = os.path.join(skill_dir, "references")
        for fn in sorted(os.listdir(refs_dir)):
            if fn.endswith(".md"):
                md_files.append(os.path.join(refs_dir, fn))

        with open(os.path.join(refs_dir, "loop.md"), encoding="utf-8") as fh:
            loop_text = fh.read()
        self.assertNotIn("graph context <dir> --since", loop_text)

        # Extract inline `CTL ...` snippets
        snippets = []
        for path in md_files:
            with open(path, encoding="utf-8") as fh:
                txt = fh.read()
            for m in re.finditer(r"`CTL\s+([^`]+)`", txt):
                snippets.append((os.path.basename(path), m.group(1).strip()))

        self.assertGreater(len(snippets), 15)
        for fname, cmd_str in snippets:
            # Remove optional bracketed groups like [--budget N] or [--symbol <name>]
            cleaned = re.sub(r"\[[^\]]+\]", "", cmd_str)
            # Replace placeholders with valid dummy values
            cleaned = cleaned.replace("<dir>", "proj").replace("<worktree>", "proj")
            cleaned = cleaned.replace("<run_id>", "r1").replace("<id>", "r1")
            cleaned = cleaned.replace("<base>", "HEAD").replace("<picked>", "m1")
            cleaned = cleaned.replace("<cat>", "general").replace("<project>", "proj")
            cleaned = cleaned.replace("simple|normal|complex", "simple")
            cleaned = cleaned.replace("pass|fail", "pass")
            cleaned = cleaned.replace("R<x>", "R1").replace("F<n>", "F1")
            cleaned = cleaned.replace("<reason>", "stopped")
            tokens = shlex.split(cleaned)
            # Replace bare placeholder N / <N> for --iteration / --budget
            norm_tokens = []
            for i, tok in enumerate(tokens):
                if tok in ("N", "<N>") and i > 0 and tokens[i - 1] in ("--iteration", "--budget"):
                    norm_tokens.append("1")
                else:
                    norm_tokens.append(tok)
            try:
                _ns, unknown = parser.parse_known_args(norm_tokens)
            except SystemExit as exc:
                self.fail(f"{fname}: `CTL {cmd_str}` failed argparse validation (exit {exc.code})")
            self.assertEqual(unknown, [], f"{fname}: `CTL {cmd_str}` had unknown args: {unknown}")

    def test_rc_d1a_same_second_setup_requires_restart(self):
        import time
        non_wf = H.new_dir("nonwf_subsec")
        try:
            p1 = self._run_hook({"source": "startup", "cwd": non_wf})
            self.assertEqual(p1.returncode, 0)
            time.sleep(0.01)
            rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
            self.assertEqual(rc, 0, (so, se))
            with open(os.path.join(self.data, "session-timing.json"), encoding="utf-8") as fh:
                timing = json.load(fh)
            self.assertIn(".", timing["session_start_utc"], timing)
            self.assertIn(".", timing["setup_utc"], timing)
            with open(self.settings, "r", encoding="utf-8") as fh:
                s = json.load(fh)
            s["extraKnownMarketplaces"] = {
                "agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}}
            }
            with open(self.settings, "w", encoding="utf-8") as fh:
                json.dump(s, fh)
            guard_env = dict(self.env, AGY_BIN=os.path.join(self.data, "bin", "agy-guard.exe"), AGYCTL_PROCS_JSON="[]")
            rc, ens, so, _ = H.run_ctl_inproc(["ensure"], guard_env)
            self.assertEqual(rc, 0, so)
            self.assertIn("restart_claude", ens["actions"], so)
        finally:
            H.rmtree(non_wf)


class SimulatedIteration22Tests(unittest.TestCase):
    """SIMULATED: Iteration 22 tests for session-scoped MCP age check and restart_loop guard."""

    def setUp(self):
        self.data = H.new_dir("it22_data")
        self.settings = os.path.join(self.data, "settings.json")
        H.write_installed_plugins(self.data)
        self.env = H.ctl_env(self.data, self.settings)
        self.env["AGYCTL_FAKE_REG_JSON"] = os.path.join(self.data, "fake_reg.json")
        self.env["AGYCTL_PROCS_JSON"] = "[]"
        self.env["AGYCTL_CSC"] = ""
        with open(self.env["AGYCTL_FAKE_REG_JSON"], "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)
        self.non_wf = H.new_dir("it22_nonwf")
        rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, (so, se))
        with open(self.settings, "r", encoding="utf-8") as fh:
            s = json.load(fh)
        s["extraKnownMarketplaces"] = {
            "agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}}
        }
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump(s, fh)
        import time
        time.sleep(0.02)
        self._run_hook({"source": "startup", "cwd": self.non_wf})
        self.guard_env = dict(self.env, AGY_BIN=os.path.join(self.data, "bin", "agy-guard.exe"))

    def tearDown(self):
        H.rmtree(self.data)
        H.rmtree(self.non_wf)

    def _run_hook(self, payload):
        return subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-session-start"],
            input=json.dumps(payload),
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )

    def test_it22_foreign_session_older_mcp_ignored(self):
        procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 60000, "ppid": 1, "name": "node.exe", "command_line": "node.exe C:\\app\\claude\\cli.js", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 60001, "ppid": 60000, "name": "uv.exe", "command_line": "uv.exe run agy_mcp_server.py", "creation_date": "2020-01-01T00:00:01Z"},
        ])
        env = dict(self.guard_env, AGYCTL_PROCS_JSON=procs, AGYCTL_SELF_PID="50001")
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens["actions"], ["none"], so)
        rc, pf, so, _ = H.run_ctl_inproc(["preflight"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(pf["stale_mcp_servers"], [])

    def test_it22_this_session_older_server_restart_claude(self):
        procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2020-01-01T00:00:02Z"},
        ])
        env = dict(self.guard_env, AGYCTL_PROCS_JSON=procs, AGYCTL_SELF_PID="50001")
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens["actions"], ["restart_claude"], so)
        self.assertEqual(ens["details"].get("restart_reason"), "MCP server started before setup")
        self.assertEqual(len(ens["details"].get("stale_mcp_servers", [])), 1)
        self.assertEqual(ens["details"]["stale_mcp_servers"][0]["pid"], 50002)

    def test_it22_this_session_newer_server_none(self):
        procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "node.exe", "command_line": "node.exe C:\\app\\claude\\cli.js", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "uvx.exe", "command_line": "uvx.exe agent-delegation agy", "creation_date": "2099-01-01T00:00:00Z"},
        ])
        env = dict(self.guard_env, AGYCTL_PROCS_JSON=procs, AGYCTL_SELF_PID="50001")
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens["actions"], ["none"], so)

    def test_it22_no_claude_ancestor_skipped(self):
        procs = json.dumps([
            {"pid": 1, "ppid": 0, "name": "explorer.exe", "command_line": "explorer.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 1, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 60001, "ppid": 1, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2020-01-01T00:00:02Z"},
        ])
        env = dict(self.guard_env, AGYCTL_PROCS_JSON=procs, AGYCTL_SELF_PID="50001")
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens["actions"], ["none"], so)
        self.assertEqual(ens["details"].get("mcp_age_check"), "skipped", so)
        rc, pf, so, _ = H.run_ctl_inproc(["preflight"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(pf["stale_mcp_servers"], [])
        self.assertEqual(pf.get("mcp_age_check"), "skipped", so)

    def test_it22_bash_matching_text_ignored(self):
        procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "bash.exe", "command_line": "bash.exe -c 'echo agy_mcp_server.py agent-delegation agy'", "creation_date": "2020-01-01T00:00:02Z"},
            {"pid": 50003, "ppid": 50000, "name": "cmd.exe", "command_line": "cmd.exe /c echo agy_mcp_server.py", "creation_date": "2020-01-01T00:00:03Z"},
            {"pid": 50004, "ppid": 50000, "name": "pwsh.exe", "command_line": "pwsh.exe -Command agy_mcp_server.py", "creation_date": "2020-01-01T00:00:04Z"},
        ])
        env = dict(self.guard_env, AGYCTL_PROCS_JSON=procs, AGYCTL_SELF_PID="50001")
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens["actions"], ["none"], so)

    def test_it22_restart_loop_not_triggered_by_foreign_servers(self):
        import time
        s1_procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2020-01-01T00:00:02Z"},
        ])
        env1 = dict(self.guard_env, AGYCTL_PROCS_JSON=s1_procs, AGYCTL_SELF_PID="50001")
        rc, ens1, so, _ = H.run_ctl_inproc(["ensure"], env1)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens1["actions"], ["restart_claude"], so)

        # Simulate restart: SessionStart hook advances session_start_utc > setup_utc.
        # Foreign server PID 50002 still exists under old session 50000, while new session is 70000.
        time.sleep(0.02)
        self._run_hook({"source": "startup", "cwd": self.non_wf})
        s2_procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2020-01-01T00:00:02Z"},
            {"pid": 70000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2099-01-01T00:00:00Z"},
            {"pid": 70001, "ppid": 70000, "name": "python.exe", "command_line": "python.exe agyctl.py ensure", "creation_date": "2099-01-01T00:00:01Z"},
            {"pid": 70002, "ppid": 70000, "name": "uv.exe", "command_line": "uv.exe run agy_mcp_server.py", "creation_date": "2099-01-01T00:00:02Z"},
        ])
        env2 = dict(self.guard_env, AGYCTL_PROCS_JSON=s2_procs, AGYCTL_SELF_PID="70001")
        rc, ens2, so, _ = H.run_ctl_inproc(["ensure"], env2)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens2["actions"], ["none"], so)

    def test_rc3_d1_session_start_newer_clears_last_restart(self):
        timing_path = os.path.join(self.guard_env["AGYCTL_DATA_DIR"], "session-timing.json")
        with open(timing_path, "w", encoding="utf-8") as f:
            json.dump({"session_start_utc": "2020-01-01T00:00:00Z", "setup_utc": "2025-01-01T00:00:00Z"}, f)
        env = dict(self.guard_env, AGYCTL_PROCS_JSON="[]")
        rc1, r1, so1, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc1, 0, so1)
        self.assertEqual(r1["actions"], ["restart_claude"], so1)
        lr_path = os.path.join(self.guard_env["AGYCTL_DATA_DIR"], "last-restart.json")
        self.assertTrue(os.path.isfile(lr_path))

        with open(timing_path, "w", encoding="utf-8") as f:
            json.dump({"session_start_utc": "2099-01-01T00:00:00Z", "setup_utc": "2025-01-01T00:00:00Z"}, f)

        rc2, r2, so2, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc2, 0, so2)
        self.assertEqual(r2["actions"], ["none"], so2)
        self.assertFalse(os.path.isfile(lr_path))

    def test_rc3_o1_ensure_always_emits_mcp_age_check(self):
        procs = json.dumps([
            {"pid": 80001, "ppid": 80000, "name": "python.exe", "cmdline": "python.exe agyctl.py", "created_utc": "2026-12-10T10:05:00Z"},
            {"pid": 80000, "ppid": 1, "name": "claude.exe", "cmdline": "claude.exe", "created_utc": "2026-12-10T10:00:00Z"},
        ])
        env = dict(self.guard_env, AGYCTL_PROCS_JSON=procs, AGYCTL_SELF_PID="80001")
        rc, ens, so, _ = H.run_ctl_inproc(["ensure"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(ens["details"].get("mcp_age_check"), "ok", so)


if __name__ == "__main__":
    unittest.main()
