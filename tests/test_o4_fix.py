"""SIMULATED (fakes only, no real agy, no real Claude): tests for O4-fix (AUD-O4-02, AUD-O4-01)."""

import json
import os
import shutil
import subprocess
import sys
import unittest

import helpers as H


class SimulatedPluginDataDirTests(unittest.TestCase):
    """SIMULATED: fake plugins/cache and plugins/data directory layout tests for AUD-O4-02."""

    def setUp(self):
        self.root = H.new_dir("o4fix-datadir")
        self.fake_home = os.path.join(self.root, "home")
        os.makedirs(self.fake_home, exist_ok=True)
        self.base_env = H.clean_env({
            "AGYCTL_TEST": "1",
            "USERPROFILE": self.fake_home,
            "HOME": self.fake_home,
            "AGYCTL_FAKE_REG_JSON": json.dumps({"hkcu": {}, "hklm": {}}),
            "AGY_GUARD_LOCK_NAMESPACE": H.TEST_LOCK_NAMESPACE,
        })

    def tearDown(self):
        H.rmtree(self.root)

    def _make_fake_plugin_layout(
        self,
        cfg_dir,
        marketplace="antigravity-dev",
        version="0.10.0",
        create_data_dir=True,
        write_installed_plugins=False,
        copy_guard=False,
        extra_cache_subpath=None,
    ):
        if extra_cache_subpath is not None:
            tools_dir = os.path.join(cfg_dir, "plugins", "cache", *extra_cache_subpath)
        else:
            tools_dir = os.path.join(
                cfg_dir, "plugins", "cache", marketplace, "antigravity-dev", version, "tools"
            )
        os.makedirs(tools_dir, exist_ok=True)
        ctl_copy = os.path.join(tools_dir, "agyctl.py")
        shutil.copyfile(H.AGYCTL, ctl_copy)
        guard_dir = os.path.join(os.path.dirname(tools_dir), "guard")
        os.makedirs(guard_dir, exist_ok=True)
        shutil.copyfile(
            os.path.join(H.PLUGIN_ROOT, "guard", "agy-guard.exe.sha256"),
            os.path.join(guard_dir, "agy-guard.exe.sha256"),
        )
        shutil.copyfile(H.GUARD, os.path.join(tools_dir, "agy-guard.exe"))

        data_dir = os.path.join(cfg_dir, "plugins", "data", f"antigravity-dev-{marketplace}")
        if create_data_dir:
            os.makedirs(data_dir, exist_ok=True)
        if copy_guard:
            os.makedirs(os.path.join(data_dir, "bin"), exist_ok=True)
            shutil.copyfile(H.GUARD, os.path.join(data_dir, "bin", "agy-guard.exe"))

        if write_installed_plugins:
            plugins_dir = os.path.join(cfg_dir, "plugins")
            os.makedirs(plugins_dir, exist_ok=True)
            plugin_root = os.path.dirname(tools_dir)
            with open(os.path.join(plugins_dir, "installed_plugins.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "version": 2,
                    "plugins": {
                        f"antigravity-dev@{marketplace}": [{
                            "scope": "user",
                            "version": version,
                            "installPath": plugin_root,
                        }],
                    },
                }, fh)
        return ctl_copy, data_dir

    def _run_script(self, script_path, args, env, stdin_text=None):
        p = subprocess.run(
            [sys.executable, "-B", script_path] + list(args),
            env=env,
            input=stdin_text if stdin_text is not None else "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        data = None
        try:
            data = json.loads(p.stdout)
        except ValueError:
            pass
        return p.returncode, data, p.stdout, p.stderr

    def test_precedence_and_where_redacted_in_plugin_cache_layout(self):
        cfg_dir = os.path.join(self.fake_home, ".claude")
        ctl_copy, derived_data = self._make_fake_plugin_layout(
            cfg_dir, marketplace="custom-mkt", version="0.10.0", create_data_dir=True, copy_guard=True
        )
        with open(os.path.join(cfg_dir, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump({"env": {}}, fh)

        # 4th in precedence: derived installed plugin data dir (no AGYCTL_DATA_DIR/--data-dir/CLAUDE_PLUGIN_DATA)
        rc, d, so, se = self._run_script(ctl_copy, ["where"], self.base_env)
        self.assertEqual(rc, 0, (so, se))
        self.assertTrue(d["ok"])
        self.assertEqual(d["source"], "plugin_cache")
        self.assertTrue(d["data_dir_exists"])
        self.assertTrue(d["guard_exists"])
        self.assertIn("antigravity-dev-custom-mkt", d["data_dir"])
        self.assertTrue(d["data_dir"].startswith("<home>"), d)
        self.assertTrue(d["settings"].startswith("<home>"), d)
        self.assertTrue(d["guard"].startswith("<home>"), d)
        self.assertNotIn(self.fake_home.lower(), so.lower())

        # 3rd: CLAUDE_PLUGIN_DATA overrides derived
        cpd_dir = os.path.join(self.root, "cpd-data")
        os.makedirs(cpd_dir, exist_ok=True)
        rc3, d3, _, _ = self._run_script(ctl_copy, ["where"], dict(self.base_env, CLAUDE_PLUGIN_DATA=cpd_dir))
        self.assertEqual(rc3, 0)
        self.assertEqual(d3["source"], "CLAUDE_PLUGIN_DATA")
        self.assertEqual(os.path.normcase(d3["data_dir"]), os.path.normcase(cpd_dir))

        # 2nd: --data-dir overrides CLAUDE_PLUGIN_DATA
        arg_dir = os.path.join(self.root, "arg-data")
        os.makedirs(arg_dir, exist_ok=True)
        rc2, d2, _, _ = self._run_script(
            ctl_copy, ["where", "--data-dir", arg_dir], dict(self.base_env, CLAUDE_PLUGIN_DATA=cpd_dir)
        )
        self.assertEqual(rc2, 0)
        self.assertEqual(d2["source"], "--data-dir")
        self.assertEqual(os.path.normcase(d2["data_dir"]), os.path.normcase(arg_dir))

        # 1st: AGYCTL_DATA_DIR overrides --data-dir and CLAUDE_PLUGIN_DATA
        env_dir = os.path.join(self.root, "env-data")
        os.makedirs(env_dir, exist_ok=True)
        rc1, d1, _, _ = self._run_script(
            ctl_copy,
            ["where", "--data-dir", arg_dir],
            dict(self.base_env, AGYCTL_DATA_DIR=env_dir, CLAUDE_PLUGIN_DATA=cpd_dir),
        )
        self.assertEqual(rc1, 0)
        self.assertEqual(d1["source"], "AGYCTL_DATA_DIR")
        self.assertEqual(os.path.normcase(d1["data_dir"]), os.path.normcase(env_dir))

    def test_claude_config_dir_honoured(self):
        custom_cfg = os.path.join(self.root, "custom-claude-cfg")
        ctl_copy, derived_data = self._make_fake_plugin_layout(
            custom_cfg, marketplace="antigravity-dev", version="0.10.0", create_data_dir=True, copy_guard=True
        )
        env = dict(self.base_env, CLAUDE_CONFIG_DIR=custom_cfg)
        rc, d, so, se = self._run_script(ctl_copy, ["where"], env)
        self.assertEqual(rc, 0, (so, se))
        self.assertEqual(os.path.normcase(d["data_dir"]), os.path.normcase(derived_data))
        self.assertEqual(os.path.normcase(d["settings"]), os.path.normcase(os.path.join(custom_cfg, "settings.json")))

        # Also honours CLAUDE_CONFIG_DIR when script is in another cache tree
        other_cfg = os.path.join(self.root, "other-cfg")
        ctl_other, _ = self._make_fake_plugin_layout(
            other_cfg, marketplace="antigravity-dev", version="0.10.0", create_data_dir=False
        )
        rc2, d2, so2, se2 = self._run_script(ctl_other, ["where"], env)
        self.assertEqual(rc2, 0, (so2, se2))
        self.assertEqual(os.path.normcase(d2["data_dir"]), os.path.normcase(derived_data))

    def test_standalone_default_only_for_non_plugin_location(self):
        standalone_bin = os.path.join(self.root, "standalone-install", "bin")
        os.makedirs(standalone_bin, exist_ok=True)
        standalone_ctl = os.path.join(standalone_bin, "agyctl.py")
        shutil.copyfile(H.AGYCTL, standalone_ctl)
        rc, d, so, se = self._run_script(standalone_ctl, ["where"], self.base_env)
        self.assertEqual(rc, 0, (so, se))
        self.assertEqual(d["source"], "standalone")
        self.assertIn(".antigravity-dev", d["data_dir"])

    def test_wait_run_from_plugin_cache_without_data_dir_arg_succeeds_no_false_incident(self):
        cfg_dir = os.path.join(self.fake_home, ".claude")
        ctl_copy, derived_data = self._make_fake_plugin_layout(
            cfg_dir, marketplace="antigravity-dev", version="0.10.0", create_data_dir=True, copy_guard=True
        )
        runs_dir = os.path.join(self.root, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        guard_state_dir = os.path.join(self.root, "guard-runs")
        os.makedirs(guard_state_dir, exist_ok=True)

        gpid = 88123
        with open(os.path.join(guard_state_dir, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T10:00:00Z",
                "ended_utc": "2026-12-11T10:01:00Z",
                "run_id": "o4fix-ok-1",
            }, fh)
        installed_guard = os.path.join(derived_data, "bin", "agy-guard.exe")
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "o4fix-ok-1",
            "argv": [installed_guard, "--print", "hi"],
            "pid": gpid,
            "state": "finished",
            "exit_code": 0,
        })

        env = dict(
            self.base_env,
            AGYCTL_RUNS_DIR=runs_dir,
            AGY_GUARD_STATE_DIR=guard_state_dir,
            AGYCTL_PROCS_JSON="[]",
        )
        rc, d, so, se = self._run_script(ctl_copy, ["wait-run", "--run-id", "o4fix-ok-1", "--max-wait", "1"], env)
        self.assertEqual(rc, 0, (so, se))
        self.assertTrue(d["ok"])
        self.assertEqual(d["status"], "complete")
        self.assertNotIn("SECURITY INCIDENT", se)
        self.assertFalse(os.path.exists(os.path.join(self.fake_home, ".antigravity-dev", "incidents")))
        self.assertFalse(os.path.exists(os.path.join(derived_data, "incidents")))

    def test_missing_or_ambiguous_plugin_data_dir_fails_plainly_without_incident(self):
        cfg_dir = os.path.join(self.fake_home, ".claude")
        # Case 1: listed in installed_plugins.json, but plugins/data dir does not exist on disk
        ctl_missing, _ = self._make_fake_plugin_layout(
            cfg_dir,
            marketplace="antigravity-dev",
            version="0.10.0",
            create_data_dir=False,
            write_installed_plugins=True,
        )
        # Case 2: ambiguous plugin cache path (missing version/tools structure)
        ambig_cfg = os.path.join(self.root, "ambig-cfg")
        ctl_ambig, _ = self._make_fake_plugin_layout(
            ambig_cfg,
            create_data_dir=False,
            extra_cache_subpath=["weird", "agyctl.py"],
        )

        runs_dir = os.path.join(self.root, "runs-miss")
        os.makedirs(runs_dir, exist_ok=True)
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "miss-1",
            "argv": [r"C:\some\agy-guard.exe", "--print", "hi"],
            "pid": 88124,
            "state": "running",
        })
        proj = H.make_project(with_config=True)
        env = dict(
            self.base_env,
            AGYCTL_RUNS_DIR=runs_dir,
            AGYCTL_PROCS_JSON="[]",
        )

        for label, ctl in (("missing", ctl_missing), ("ambiguous", ctl_ambig)):
            with self.subTest(layout=label):
                # wait-run
                rc_w, dw, so_w, se_w = self._run_script(ctl, ["wait-run", "--run-id", "miss-1", "--max-wait", "0"], env)
                self.assertNotEqual(rc_w, 0)
                self.assertEqual(dw.get("error"), "plugin data folder not found; run repair", (so_w, se_w))
                self.assertNotIn("incident", dw)
                self.assertNotIn("SECURITY INCIDENT", so_w + se_w)

                # hook-pre-dispatch
                rc_pre, dpre, so_pre, se_pre = self._run_script(
                    ctl,
                    ["hook-pre-dispatch"],
                    env,
                    stdin_text=json.dumps({"tool_input": {"model": "gemini-4-hydrogen-medium"}}),
                )
                self.assertEqual(rc_pre, 2)
                reason_pre = (dpre.get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")
                self.assertIn("plugin data folder not found; run repair", reason_pre)
                self.assertNotIn("SECURITY INCIDENT", so_pre + se_pre)

                # hook-post-dispatch
                rc_post, dpost, so_post, se_post = self._run_script(
                    ctl,
                    ["hook-post-dispatch"],
                    env,
                    stdin_text=json.dumps({"tool_response": {"run_id": "miss-1"}}),
                )
                self.assertNotIn("incident", dpost)
                self.assertEqual(dpost.get("error"), "plugin data folder not found; run repair")
                self.assertNotIn("SECURITY INCIDENT", so_post + se_post)

                # preflight-all
                rc_pa, dpa, _, se_pa = self._run_script(
                    ctl, ["preflight-all", "--project", proj, "--model", "gemini-4-hydrogen-medium"], env
                )
                self.assertNotEqual(rc_pa, 0)
                self.assertEqual(dpa.get("reason"), "plugin data folder not found; run repair")
                self.assertNotIn("SECURITY INCIDENT", se_pa)

                # security-check
                rc_sc, dsc, _, se_sc = self._run_script(ctl, ["security-check", proj], env)
                self.assertNotEqual(rc_sc, 0)
                self.assertEqual(dsc.get("error"), "plugin data folder not found; run repair")
                self.assertNotIn("SECURITY INCIDENT", se_sc)

                # where
                rc_wh, dwh, _, _ = self._run_script(ctl, ["where"], env)
                self.assertNotEqual(rc_wh, 0)
                self.assertEqual(dwh.get("error"), "plugin data folder not found; run repair")

        # Standalone ~/.antigravity-dev must never have received an incident
        self.assertFalse(os.path.exists(os.path.join(self.fake_home, ".antigravity-dev", "incidents")))

    def test_missing_guard_for_guard_argv0_never_writes_incident(self):
        # Even with explicit --data-dir, if argv0 is agy-guard.exe and installed guard is missing,
        # that is a config/install lookup failure (no SECURITY INCIDENT written).
        empty_data = os.path.join(self.root, "empty-data")
        os.makedirs(empty_data, exist_ok=True)
        runs_dir = os.path.join(self.root, "runs-noguard")
        os.makedirs(runs_dir, exist_ok=True)
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "cfg-miss-1",
            "argv": [r"C:\other\bin\agy-guard.exe", "--print", "hi"],
            "pid": 88125,
            "state": "running",
        })
        env = dict(self.base_env, AGYCTL_DATA_DIR=empty_data, AGYCTL_RUNS_DIR=runs_dir, AGYCTL_PROCS_JSON="[]")
        rc, d, so, se = H.run_ctl_inproc(["wait-run", "--run-id", "cfg-miss-1", "--max-wait", "0"], env)
        self.assertEqual(rc, 9, (so, se))
        self.assertNotIn("incident", d)
        self.assertIn("run repair", d.get("error", ""))
        self.assertNotIn("SECURITY INCIDENT", so + se)
        self.assertFalse(os.path.exists(os.path.join(empty_data, "incidents")))

        rc_p, dp, so_p, se_p = self._run_script(
            H.AGYCTL,
            ["hook-post-dispatch"],
            env,
            stdin_text=json.dumps({"tool_response": {"run_id": "cfg-miss-1"}}),
        )
        self.assertEqual(rc_p, 0, (so_p, se_p))
        self.assertNotIn("incident", dp)
        self.assertIn("run repair", dp.get("error", ""))
        self.assertNotIn("SECURITY INCIDENT", so_p + se_p)
        self.assertFalse(os.path.exists(os.path.join(empty_data, "incidents")))


class SimulatedMeasureRedactionTests(unittest.TestCase):
    """SIMULATED: measure output redacts home and defaults to file name unless --show-path (AUD-O4-01)."""

    def setUp(self):
        self.root = H.new_dir("o4fix-measure")
        self.fake_home = os.path.join(self.root, "Users", "FakeAlice")
        self.proj_dir = os.path.join(self.fake_home, ".claude", "projects", "demo")
        os.makedirs(self.proj_dir, exist_ok=True)
        self.transcript = os.path.join(self.proj_dir, "voxstride-test.jsonl")
        with open(self.transcript, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T10:00:00Z",
                "requestId": "req_1",
                "message": {
                    "id": "msg_1",
                    "model": "claude-opus-5-5",
                    "usage": {"input_tokens": 10, "output_tokens": 25},
                    "content": [{"type": "text", "text": "ok"}],
                },
            }) + "\n")
        self.env = H.clean_env({
            "AGYCTL_TEST": "1",
            "USERPROFILE": self.fake_home,
            "HOME": self.fake_home,
        })

    def tearDown(self):
        H.rmtree(self.root)

    def test_measure_defaults_to_filename_and_show_path_redacts_home(self):
        measure_script = os.path.join(H.REPO_ROOT, "tools", "measure_session.py")

        # 1. Default text and JSON via agyctl measure -> file name only, no home folder
        rc_t, _, so_t, _ = H.run_ctl_inproc(["measure", self.transcript], self.env)
        self.assertEqual(rc_t, 0)
        self.assertIn("transcript: voxstride-test.jsonl", so_t)
        self.assertNotIn("FakeAlice", so_t)
        self.assertNotIn(".claude", so_t)

        rc_j, dj, so_j, _ = H.run_ctl_inproc(["measure", self.transcript, "--json"], self.env)
        self.assertEqual(rc_j, 0)
        self.assertEqual(dj["path"], "voxstride-test.jsonl")
        self.assertNotIn("FakeAlice", so_j)

        # 2. --show-path text and JSON via agyctl measure -> full path redacted with <home>
        rc_st, _, so_st, _ = H.run_ctl_inproc(["measure", self.transcript, "--show-path"], self.env)
        self.assertEqual(rc_st, 0)
        self.assertIn("transcript: <home>", so_st)
        self.assertIn("voxstride-test.jsonl", so_st)
        self.assertNotIn("FakeAlice", so_st)

        rc_sj, dsj, so_sj, _ = H.run_ctl_inproc(["measure", self.transcript, "--show-path", "--json"], self.env)
        self.assertEqual(rc_sj, 0)
        self.assertTrue(dsj["path"].startswith("<home>"), dsj["path"])
        self.assertTrue(dsj["path"].endswith("voxstride-test.jsonl"), dsj["path"])
        self.assertNotIn("FakeAlice", so_sj)

        # 3. tools/measure_session.py CLI parity
        cp_def = subprocess.run(
            [sys.executable, "-B", measure_script, self.transcript],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(cp_def.returncode, 0, cp_def.stderr)
        self.assertIn("transcript: voxstride-test.jsonl", cp_def.stdout)
        self.assertNotIn("FakeAlice", cp_def.stdout)

        cp_sp = subprocess.run(
            [sys.executable, "-B", measure_script, self.transcript, "--show-path", "--json"],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(cp_sp.returncode, 0, cp_sp.stderr)
        dsp = json.loads(cp_sp.stdout)
        self.assertTrue(dsp["path"].startswith("<home>"), dsp["path"])
        self.assertNotIn("FakeAlice", cp_sp.stdout)

        # 4. Missing file error also hides home path
        missing = os.path.join(self.proj_dir, "missing.jsonl")
        rc_m, dm, so_m, _ = H.run_ctl_inproc(["measure", missing, "--show-path", "--json"], self.env)
        self.assertEqual(rc_m, 2)
        self.assertIn("<home>", dm["error"])
        self.assertNotIn("FakeAlice", so_m)

