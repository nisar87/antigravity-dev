"""SIMULATED: O3-fix tests for PreToolUse/PostToolUse dispatch gates, verified termination, env repair, AUD-O3F-01, and Incident 2026-12-11."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest

import helpers as H


class SimulatedO3FixHooksAndEnvTests(unittest.TestCase):
    """SIMULATED: authoritative dispatch gate hooks, safe PID-verified kill, HKCU env repair, and Incident 2026-12-11."""

    def setUp(self):
        self.root = H.new_dir("o3fix")
        self.data = os.path.join(self.root, "data")
        self.cfg = os.path.join(self.root, "cfg")
        self.settings = os.path.join(self.cfg, "settings.json")
        self.reg_file = os.path.join(self.root, "fake-reg.json")
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.cfg, exist_ok=True)
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump({"extraKnownMarketplaces": {"agent-delegation-mcp": {}}}, fh)
        H.write_installed_plugins(self.cfg)

        self.env = H.ctl_env(self.data, settings=self.settings, extra={
            "CLAUDE_CONFIG_DIR": self.cfg,
            "AGYCTL_CLAUDE": "",
            "AGYCTL_FAKE_REG_JSON": self.reg_file,
            "AGYCTL_PROCS_JSON": "[]",
            "AGYCTL_CSC": "",
        })
        rc, _d, so, se = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, (so, se))
        self.guard_path = os.path.join(self.data, "bin", "agy-guard.exe")
        self.assertTrue(os.path.isfile(self.guard_path))

        # Advance session_start_utc past setup_utc so setup is from a prior session
        time.sleep(0.02)
        p_ss = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-session-start"],
            input=json.dumps({"cwd": self.root, "source": "startup"}),
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_ss.returncode, 0, p_ss.stderr)

        # Clean valid hook environment
        self.ok_env = dict(
            self.env,
            AGY_BIN=self.guard_path,
            AGY_MCP_MODEL="gemini-4-hydrogen-medium",
            AGENT_MCP_QUOTA_CHECK_TIMEOUT="20",
            MCP_TIMEOUT="60000",
            AGY_MCP_FATAL_PATTERNS="resource_exhausted,individual quota reached",
            AGY_GUARD_FORCE_JSON="1",
            AGYCTL_SELF_PID="50001",
            AGYCTL_PROCS_JSON=json.dumps([
                {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
                {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py hook-pre-dispatch", "creation_date": "2020-01-01T00:00:01Z"},
                {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2099-01-01T00:00:00Z"},
            ]),
        )
        self.ok_payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy",
            "tool_input": {"model": "gemini-4-hydrogen-medium", "prompt": "do work", "cwd": self.root},
        }
        self._spawned = []
        self._spawned_pids = []

    def tearDown(self):
        for p in self._spawned:
            try:
                if p.poll() is None:
                    H.kill_tree(p.pid)
                    p.wait(timeout=15)
            except Exception:
                pass
        for pid in self._spawned_pids:
            try:
                H.kill_tree(pid)
            except Exception:
                pass
        H.rmtree(self.root)

    def _run_pre_hook(self, env=None, payload=None, timeout=120):
        p = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-pre-dispatch"],
            input=json.dumps(payload if payload is not None else self.ok_payload),
            env=env or self.ok_env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        data = json.loads(p.stdout)
        return p.returncode, data, p.stdout, p.stderr

    def _run_post_hook(self, env, payload, timeout=120):
        p = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-post-dispatch"],
            input=json.dumps(payload),
            env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        data = json.loads(p.stdout)
        return p.returncode, data, p.stdout, p.stderr

    def _assert_denied(self, rc, data, needle=None):
        self.assertEqual(rc, 2, data)
        hso = data.get("hookSpecificOutput") or {}
        self.assertEqual(hso.get("hookEventName"), "PreToolUse")
        self.assertEqual(hso.get("permissionDecision"), "deny")
        reason = hso.get("permissionDecisionReason") or ""
        self.assertTrue(reason)
        if needle:
            self.assertIn(needle.lower(), reason.lower(), reason)

    def test_hooks_json_matchers_and_crash_fallback_exit_2(self):
        hooks_path = os.path.join(H.PLUGIN_ROOT, "hooks", "hooks.json")
        with open(hooks_path, encoding="utf-8") as fh:
            hooks = json.load(fh)["hooks"]
        pre = hooks["PreToolUse"][0]
        post = hooks["PostToolUse"][0]
        self.assertEqual(pre["hooks"][0]["timeout"], 90)
        for tool_name in (
            "mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy",
            "mcp__custom_agy_server__dispatch_agy",
        ):
            self.assertRegex(tool_name, "^(?:" + pre["matcher"] + ")$")
            self.assertRegex(tool_name, "^(?:" + post["matcher"] + ")$")

        # Verify actual hooks.json command strings exit 2 when agyctl path is broken (crash / missing)
        broken_root = os.path.join(self.root, "nonexistent-plugin-root").replace("\\", "/")
        bash = r"C:\Program Files\Git\bin\bash.exe"
        for hook_entry in (pre, post):
            cmd = hook_entry["hooks"][0]["command"].replace("${CLAUDE_PLUGIN_ROOT}", broken_root)
            self.assertIn("|| exit 2", cmd)
            shells = [["cmd.exe", "/d", "/c", cmd]]
            if os.path.isfile(bash):
                shells.append([bash, "-c", cmd])
            for argv in shells:
                r = subprocess.run(argv, capture_output=True, text=True, env=self.ok_env, input="{}", timeout=30)
                self.assertEqual(r.returncode, 2, (argv, r.stdout, r.stderr))

    def test_pre_dispatch_allow_and_all_denial_conditions(self):
        # 1. Happy path -> allow
        rc, data, _so, _se = self._run_pre_hook()
        self.assertEqual(rc, 0, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["decision"], "allow")

        # 2. AGY_BIN is raw agy.exe
        rc, d, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGY_BIN=r"C:\Users\Test\agy.exe"))
        self._assert_denied(rc, d, "agy-guard.exe")

        # 3. Guard missing
        bak_guard = os.path.join(self.root, "agy-guard.exe.bak")
        shutil.move(self.guard_path, bak_guard)
        try:
            rc, d, _, _ = self._run_pre_hook()
            self._assert_denied(rc, d, "missing")
        finally:
            shutil.move(bak_guard, self.guard_path)

        # 4. Guard hash mismatch against manifest
        with open(self.guard_path, "ab") as fh:
            fh.write(b"tamper")
        try:
            rc, d, _, _ = self._run_pre_hook()
            self._assert_denied(rc, d, "hash mismatch")
        finally:
            shutil.copyfile(H.GUARD, self.guard_path)

        # 5. HKCU conflict
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {"AGY_MCP_MODEL": {"value": "wrong-model", "type": "REG_SZ"}}, "hklm": {}}, fh)
        rc, d, _, _ = self._run_pre_hook()
        self._assert_denied(rc, d, "hkcu")

        # 6. HKLM conflict
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {"AGY_BIN": {"value": r"C:\raw\agy.exe", "type": "REG_SZ"}}}, fh)
        rc, d, _, _ = self._run_pre_hook()
        self._assert_denied(rc, d, "hklm")
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)

        # 7. MCP server older than setup -> deny with restart instructions
        stale_procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2020-01-01T00:00:02Z"},
        ])
        rc, d, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGYCTL_PROCS_JSON=stale_procs))
        self._assert_denied(rc, d, "reopen claude")

        # 8. Foreign unguarded agy.exe -> deny (while guarded agy.exe under agy-guard.exe -> allow)
        foreign_procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2099-01-01T00:00:00Z"},
            {"pid": 61000, "ppid": 50002, "name": "agy.exe", "command_line": "agy.exe --print hi", "creation_date": "2099-01-01T00:00:05Z"},
        ])
        rc, d, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGYCTL_PROCS_JSON=foreign_procs))
        self._assert_denied(rc, d, "unguarded agy.exe")

        guarded_procs = json.dumps([
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2099-01-01T00:00:00Z"},
            {"pid": 61000, "ppid": 50002, "name": "agy-guard.exe", "command_line": "agy-guard.exe --print hi", "creation_date": "2099-01-01T00:00:04Z"},
            {"pid": 61001, "ppid": 61000, "name": "agy.exe", "command_line": "agy.exe --print hi", "creation_date": "2099-01-01T00:00:05Z"},
        ])
        rc_ok_g, d_ok_g, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGYCTL_PROCS_JSON=guarded_procs))
        self.assertEqual(rc_ok_g, 0, d_ok_g)

        # 9. Disallowed model
        bad_model_payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy",
            "tool_input": {"model": "unapproved-model-99", "prompt": "do work"},
        }
        rc, d, _, _ = self._run_pre_hook(payload=bad_model_payload)
        self._assert_denied(rc, d, "allowed model")

        # 10. Quota unknown -> deny
        fail_agy = os.path.join(self.root, "fail_agy.py")
        with open(fail_agy, "w", encoding="utf-8") as fh:
            fh.write("import sys\nif 'models' in sys.argv:\n    print('gemini-4-hydrogen-medium')\n    sys.exit(0)\nsys.exit(1)\n")
        rc, d, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGYCTL_AGY=fail_agy))
        self._assert_denied(rc, d, "quota")

        # 11. Non-Windows -> deny
        rc, d, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGYCTL_FAKE_PLATFORM="linux"))
        self._assert_denied(rc, d, "windows-only")

        # 12. Unresolved incident -> deny
        inc_dir = os.path.join(self.data, "incidents")
        os.makedirs(inc_dir, exist_ok=True)
        inc_path = os.path.join(inc_dir, "inc-manual.json")
        with open(inc_path, "w", encoding="utf-8") as fh:
            json.dump({"incident_id": "inc-manual", "resolved": False, "reason": "test"}, fh)
        try:
            rc, d, _, _ = self._run_pre_hook()
            self._assert_denied(rc, d, "incident")
        finally:
            os.unlink(inc_path)

    def test_d4_pre_dispatch_allowed_model_union_and_gates(self):
        def _payload(model):
            return {
                "hook_event_name": "PreToolUse",
                "tool_name": "mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy",
                "tool_input": {"model": model, "prompt": "do work", "cwd": self.root},
            }

        # 1. hydrogen-high is refused by default (not in ladder, not AGY_MCP_MODEL, not extra_allowed_models)
        rc, d, _, _ = self._run_pre_hook(payload=_payload("gemini-4-hydrogen-high"))
        self._assert_denied(rc, d, "allowed model")

        # 2. Allowed when configured as managed default model (AGY_MCP_MODEL in settings + env)
        with open(self.settings, encoding="utf-8") as fh:
            orig_settings = json.load(fh)
        try:
            mod_settings = json.loads(json.dumps(orig_settings))
            mod_settings.setdefault("env", {})["AGY_MCP_MODEL"] = "gemini-4-hydrogen-high"
            with open(self.settings, "w", encoding="utf-8") as fh:
                json.dump(mod_settings, fh)
            rc, d, _, _ = self._run_pre_hook(
                env=dict(self.ok_env, AGY_MCP_MODEL="gemini-4-hydrogen-high"),
                payload=_payload("gemini-4-hydrogen-high"),
            )
            self.assertEqual(rc, 0, d)
        finally:
            with open(self.settings, "w", encoding="utf-8") as fh:
                json.dump(orig_settings, fh)

        # 3. Allowed after config set extra_allowed_models
        rc_cfg, d_cfg, so_cfg, _ = H.run_ctl_inproc(
            ["config", "set", "extra_allowed_models", "gemini-4-hydrogen-high"], self.ok_env
        )
        self.assertEqual(rc_cfg, 0, so_cfg)
        rc, d, _, _ = self._run_pre_hook(payload=_payload("gemini-4-hydrogen-high"))
        self.assertEqual(rc, 0, d)

        # 4. xhigh still refused when allow_xhigh=false even if present in config/settings
        cfg_path = os.path.join(self.data, "config.json")
        with open(cfg_path, encoding="utf-8") as fh:
            cfg_data = json.load(fh)
        cfg_data["extra_allowed_models"] = ["gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh"]
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(cfg_data, fh)
        rc, d, _, _ = self._run_pre_hook(payload=_payload("gemini-4-hydrogen-xhigh"))
        self._assert_denied(rc, d, "allow_xhigh")

        # 5. invalid-models.json still refused even if in extra_allowed_models
        inv_path = os.path.join(self.data, "invalid-models.json")
        with open(inv_path, "w", encoding="utf-8") as fh:
            json.dump(["gemini-4-hydrogen-high"], fh)
        try:
            rc, d, _, _ = self._run_pre_hook(payload=_payload("gemini-4-hydrogen-high"))
            self._assert_denied(rc, d, "invalid")
        finally:
            os.unlink(inv_path)

        # 6. Pool quota gate (below-reserve) still refuses even when model is allowed
        scn_path = os.path.join(self.root, "below_reserve_scn.json")
        with open(scn_path, "w", encoding="utf-8") as fh:
            json.dump({
                "usage": {
                    "groups": {
                        "Gemini Models": {"weekly": 0.90, "5h": 0.10, "5h_reset": "2026-12-12T12:00:00Z"},
                        "Claude and GPT models": {"weekly": 0.90, "5h": 0.90},
                    }
                }
            }, fh)
        rc, d, _, _ = self._run_pre_hook(
            env=dict(self.ok_env, MOCK_AGY_SCENARIO=scn_path),
            payload=_payload("gemini-4-hydrogen-high"),
        )
        self._assert_denied(rc, d, "reserve")

        # 7. Explicit allowed_models restricts even when extra_allowed_models / AGY_MCP_MODEL set
        rc_al, _, so_al, _ = H.run_ctl_inproc(
            ["config", "set", "allowed_models", '["gemini-4-hydrogen-low"]'], self.ok_env
        )
        self.assertEqual(rc_al, 0, so_al)
        rc, d, _, _ = self._run_pre_hook(payload=_payload("gemini-4-hydrogen-high"))
        self._assert_denied(rc, d, "allowed model")
        rc, d, _, _ = self._run_pre_hook(payload=_payload("gemini-4-hydrogen-low"))
        self.assertEqual(rc, 0, d)

    def test_incident_20261211_unguarded_dispatch_after_desktop_update(self):
        # settings.json has AGY_BIN=guard (from setup), HKCU has AGY_BIN=raw agy.exe,
        # MCP server env inherits HKCU (tested both with hook env inheriting HKCU and with settings.json AGY_BIN).
        raw_agy = os.path.join(self.root, "raw", "agy.exe")
        os.makedirs(os.path.dirname(raw_agy), exist_ok=True)
        with open(raw_agy, "wb") as fh:
            fh.write(b"raw")
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {"AGY_BIN": {"value": raw_agy, "type": "REG_SZ"}}, "hklm": {}}, fh)

        # Case A: hook env still has AGY_BIN=guard (from settings.json), while HKCU has raw agy -> pre-dispatch denies!
        rc_a, d_a, _, _ = self._run_pre_hook(env=self.ok_env)
        self._assert_denied(rc_a, d_a, "hkcu")

        # Case B: hook env itself also inherited HKCU AGY_BIN=raw agy -> pre-dispatch denies!
        rc_b, d_b, _, _ = self._run_pre_hook(env=dict(self.ok_env, AGY_BIN=raw_agy))
        self._assert_denied(rc_b, d_b, "agy-guard.exe")

        # SessionStart hook catches the HKCU conflict at session start without modifying HKCU
        p_ss = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-session-start"],
            input=json.dumps({"cwd": self.root, "source": "startup"}),
            env=self.ok_env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_ss.returncode, 0)
        self.assertIn("HKCU", p_ss.stdout)
        with open(self.reg_file, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["hkcu"]["AGY_BIN"]["value"], raw_agy)

    def test_post_dispatch_guarded_pass_unguarded_kills_only_verified_tree_and_pid_reuse_safe(self):
        runs_dir = self.env["AGYCTL_RUNS_DIR"]
        os.makedirs(runs_dir, exist_ok=True)

        # 1. Guarded run passes
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "run-guarded-1",
            "argv": [self.guard_path, "--model", "gemini-4-hydrogen-medium", "--print", "hi"],
            "pid": 999991,
            "started_at": time.time(),
            "cwd": self.root,
            "state": "running",
        })
        guarded_procs = json.dumps([
            {"pid": 999991, "ppid": 1, "name": "agy-guard.exe", "command_line": "agy-guard.exe", "creation_date": "2099-01-01T00:00:00Z"},
            {"pid": 999992, "ppid": 999991, "name": "agy.exe", "command_line": "agy.exe --print hi", "creation_date": "2099-01-01T00:00:01Z"},
        ])
        rc_g, d_g, _, _ = self._run_post_hook(
            dict(self.ok_env, AGYCTL_PROCS_JSON=guarded_procs),
            {"hook_event_name": "PostToolUse", "tool_response": {"run_id": "run-guarded-1"}},
        )
        self.assertEqual(rc_g, 0, d_g)
        self.assertTrue(d_g["ok"])
        self.assertTrue(d_g["guarded"])

        # 2. Real spawned sleeper unguarded process tree vs unrelated bystander sleeper (NO AGYCTL_PROCS_JSON!)
        fake_bin = os.path.join(self.root, "fake-agy-dir")
        os.makedirs(fake_bin, exist_ok=True)
        fake_agy_exe = os.path.join(fake_bin, "agy.exe")
        shutil.copyfile(sys.executable, fake_agy_exe)
        with open(os.path.join(fake_bin, "pyvenv.cfg"), "w", encoding="utf-8") as fh:
            fh.write("home = {}\ninclude-system-site-packages = false\n".format(os.path.dirname(sys.executable)))
        spawn_env = H.clean_env({"PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")})

        # Spawn unguarded parent (copied python.exe named agy.exe) which spawns a child python sleeper
        child_pid_file = os.path.join(self.root, "child.pid")
        parent_code = (
            "import os, subprocess, sys, time\n"
            f"c = subprocess.Popen([{sys.executable!r}, '-c', 'import time; time.sleep(180)'])\n"
            f"tmp = {child_pid_file!r} + '.tmp'\n"
            "with open(tmp, 'w', encoding='utf-8') as fh:\n"
            "    fh.write(str(c.pid))\n"
            f"os.replace(tmp, {child_pid_file!r})\n"
            "time.sleep(180)\n"
        )
        started_at = time.time()
        unguarded_proc = subprocess.Popen(
            [fake_agy_exe, "-c", parent_code],
            env=spawn_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
        self._spawned.append(unguarded_proc)
        bystander_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(180)"],
            env=spawn_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
        self._spawned.append(bystander_proc)

        deadline = time.monotonic() + 60.0
        child_pid_raw = ""
        while time.monotonic() < deadline:
            self.assertIsNone(unguarded_proc.poll(), "unguarded fake agy exited prematurely")
            if os.path.isfile(child_pid_file):
                with open(child_pid_file, encoding="utf-8") as fh:
                    child_pid_raw = fh.read().strip()
                if child_pid_raw.isdigit():
                    break
            time.sleep(0.05)
        self.assertTrue(child_pid_raw.isdigit(), "child pid file not ready within 60s")
        child_pid = int(child_pid_raw)
        self._spawned_pids.append(child_pid)

        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "run-unguarded-real",
            "argv": [fake_agy_exe, "--model", "gemini-4-hydrogen-medium", "--print", "hi"],
            "pid": unguarded_proc.pid,
            "started_at": started_at,
            "cwd": self.root,
            "state": "running",
        })

        real_env = dict(self.ok_env)
        real_env.pop("AGYCTL_PROCS_JSON", None)
        real_env.pop("AGYCTL_SELF_PID", None)
        rc_u, d_u, _, _ = self._run_post_hook(
            real_env,
            {"hook_event_name": "PostToolUse", "tool_response": json.dumps({"run_id": "run-unguarded-real"})},
        )
        self.assertEqual(rc_u, 0, d_u)
        self.assertEqual(d_u.get("decision"), "block", d_u)
        self.assertIn("SECURITY INCIDENT", d_u.get("reason", ""))

        # Verified tree (parent + child) terminated; bystander untouched!
        self.assertTrue(H.wait_dead([unguarded_proc.pid, child_pid], timeout=45), "verified unguarded tree must be dead")
        self.assertIsNone(bystander_proc.poll(), "unrelated bystander must NOT be terminated")
        self.assertTrue(H.tasklist_alive(bystander_proc.pid))

        # Next pre-dispatch is denied due to unresolved incident
        rc_blk, d_blk, _, _ = self._run_pre_hook()
        self._assert_denied(rc_blk, d_blk, "incident")

        # Repair clears incident -> next pre-dispatch allows
        rc_rep, rep, so_rep, _ = H.run_ctl_inproc(["repair", "--yes"], self.env)
        self.assertEqual(rc_rep, 0, so_rep)
        self.assertTrue(rep.get("resolved_incidents"), rep)
        rc_after, d_after, _, _ = self._run_pre_hook()
        self.assertEqual(rc_after, 0, d_after)

        # 3. PID reuse (creation time mismatch) -> nothing terminated
        reuse_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(180)"],
            env=spawn_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
        self._spawned.append(reuse_proc)
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "run-pid-reuse",
            "argv": [fake_agy_exe, "--print", "old"],
            "pid": reuse_proc.pid,
            "started_at": time.time() - 3600.0,  # 1 hour older than reuse_proc -> creation time mismatch!
            "cwd": self.root,
            "state": "finished",
        })
        rc_r, d_r, _, _ = self._run_post_hook(
            real_env,
            {"hook_event_name": "PostToolUse", "tool_response": {"run_id": "run-pid-reuse"}},
        )
        self.assertEqual(rc_r, 0, d_r)
        self.assertIsNone(reuse_proc.poll(), "PID-reused process must NOT be terminated")
        self.assertTrue(H.tasklist_alive(reuse_proc.pid))

        # Clean up incidents created in this test before subsequent tests
        H.run_ctl_inproc(["repair", "--yes"], self.env)

    def test_env_repair_consent_and_aud_o3f_01_real_data_dir_resolution(self):
        raw_agy = os.path.join(self.root, "raw", "agy.exe")
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({
                "hkcu": {
                    "AGY_BIN": {"value": raw_agy, "type": "REG_EXPAND_SZ"},
                    "AGY_MCP_MODEL": {"value": "old-model", "type": "REG_SZ"},
                },
                "hklm": {},
            }, fh)

        # 1. Consent NO -> HKCU unchanged
        p_no = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "repair"],
            input="n\n", env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_no.returncode, 0, p_no.stdout + p_no.stderr)
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_no = json.load(fh)
        self.assertEqual(reg_no["hkcu"]["AGY_BIN"]["value"], raw_agy)
        self.assertEqual(reg_no["hkcu"]["AGY_MCP_MODEL"]["value"], "old-model")

        # 2. Consent YES -> HKCU updated to existing guard path, backup recorded in journal & manifest
        p_yes = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "repair", "--yes"],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_yes.returncode, 0, p_yes.stdout + p_yes.stderr)
        rep = json.loads(p_yes.stdout)
        self.assertEqual(rep["hkcu_env"]["status"], "applied")
        self.assertTrue(rep["hkcu_env"]["broadcast_wm_settingchange"])
        self.assertIn("Claude Desktop", rep["restart_instructions"])
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_yes = json.load(fh)
        self.assertEqual(os.path.normcase(reg_yes["hkcu"]["AGY_BIN"]["value"]), os.path.normcase(self.guard_path))
        self.assertEqual(reg_yes["hkcu"]["AGY_BIN"]["type"], "REG_EXPAND_SZ")
        self.assertEqual(reg_yes["hkcu"]["AGY_MCP_MODEL"]["value"], "gemini-4-hydrogen-medium")

        with open(os.path.join(self.data, "install", "journal.json"), encoding="utf-8") as fh:
            j = json.load(fh)
        self.assertIn("AGY_BIN", j.get("hkcu_env_backup", {}))
        self.assertEqual(j["hkcu_env_backup"]["AGY_BIN"]["previous"], raw_agy)

        # 3. Uninstall restores exact original values & types
        rc_un, un, so_un, _ = H.run_ctl_inproc(["uninstall"], self.env)
        self.assertEqual(rc_un, 0, so_un)
        self.assertIn("AGY_BIN", un["hkcu_restored"])
        self.assertIn("AGY_MCP_MODEL", un["hkcu_restored"])
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_rest = json.load(fh)
        self.assertEqual(reg_rest["hkcu"]["AGY_BIN"]["value"], raw_agy)
        self.assertEqual(reg_rest["hkcu"]["AGY_BIN"]["type"], "REG_EXPAND_SZ")
        self.assertEqual(reg_rest["hkcu"]["AGY_MCP_MODEL"]["value"], "old-model")

        # 4. AUD-O3F-01: set-user-env without --data-dir resolves plugin data dir under CLAUDE_CONFIG_DIR
        # and refuses if no existing guard exists anywhere.
        plugin_data = os.path.join(self.cfg, "plugins", "data", "antigravity-dev-antigravity-dev")
        os.makedirs(os.path.join(plugin_data, "bin"), exist_ok=True)
        real_guard = os.path.join(plugin_data, "bin", "agy-guard.exe")
        shutil.copyfile(H.GUARD, real_guard)
        with open(os.path.join(plugin_data, "setup-manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"guard": {"installed_sha256": "abc"}}, fh)

        env_no_ddir = dict(self.env, USERPROFILE=os.path.join(self.root, "fake-home"))
        env_no_ddir.pop("AGYCTL_DATA_DIR", None)
        env_no_ddir.pop("CLAUDE_PLUGIN_DATA", None)
        rc_sue, sue, so_sue, _ = H.run_ctl_inproc(["set-user-env", "--yes"], env_no_ddir)
        self.assertEqual(rc_sue, 0, so_sue)
        with open(self.reg_file, encoding="utf-8") as fh:
            reg_sue = json.load(fh)
        self.assertEqual(os.path.normcase(reg_sue["hkcu"]["AGY_BIN"]["value"]), os.path.normcase(real_guard))

        # Remove guard binary & settings AGY_BIN -> set-user-env must refuse rather than write missing path
        os.unlink(real_guard)
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump({"env": {}}, fh)
        rc_miss, d_miss, so_miss, _ = H.run_ctl_inproc(["set-user-env", "--yes"], env_no_ddir)
        self.assertNotEqual(rc_miss, 0, so_miss)
        self.assertIn("No existing installed agy-guard.exe", d_miss["error"])

    def test_pre_dispatch_hard_deadline_denies_and_short_quota_retries(self):
        import agyctl as ctl_mod
        self.assertEqual(ctl_mod.PRE_DISPATCH_DEADLINE_SECONDS, 45.0)

        # Slow usage call triggers internal deadline -> DENY (exit 2)
        slow_agy = os.path.join(self.root, "slow_agy.py")
        with open(slow_agy, "w", encoding="utf-8") as fh:
            fh.write(
                "import sys, time\n"
                "if 'usage' in sys.argv:\n"
                "    time.sleep(5)\n"
                "print('{}')\n"
            )
        deadline_env = dict(self.ok_env, AGYCTL_AGY=slow_agy, AGYCTL_PRE_DISPATCH_DEADLINE="0.4")
        deadline_env.pop("AGYCTL_USAGE_RETRY_DELAYS", None)
        t0 = time.monotonic()
        rc, d, _, _ = self._run_pre_hook(env=deadline_env)
        elapsed = time.monotonic() - t0
        self._assert_denied(rc, d, "deadline")
        self.assertEqual(d.get("code"), "pre_dispatch_deadline")
        self.assertLess(elapsed, 10.0)

        # Verify hook-pre-dispatch defaults to at most 2 quota attempts (1 retry) with a 5s delay
        attempts_log = os.path.join(self.root, "usage_attempts.txt")
        flaky_agy = os.path.join(self.root, "flaky_agy.py")
        with open(flaky_agy, "w", encoding="utf-8") as fh:
            fh.write(
                "import json, os, sys\n"
                "if 'usage' in sys.argv:\n"
                f"    with open({attempts_log!r}, 'a', encoding='utf-8') as f: f.write('1\\n')\n"
                "    sys.exit(1)\n"
                "if 'models' in sys.argv:\n"
                "    print('gemini-4-hydrogen-medium')\n"
                "    sys.exit(0)\n"
            )
        retry_env = dict(self.ok_env, AGYCTL_AGY=flaky_agy, AGYCTL_PRE_DISPATCH_DEADLINE="12.0")
        retry_env.pop("AGYCTL_USAGE_RETRY_DELAYS", None)
        t1 = time.monotonic()
        rc_r, d_r, _, _ = self._run_pre_hook(env=retry_env)
        dt_r = time.monotonic() - t1
        self._assert_denied(rc_r, d_r, "quota")
        with open(attempts_log, encoding="utf-8") as fh:
            n_attempts = len([l for l in fh.read().splitlines() if l.strip()])
        self.assertEqual(n_attempts, 2, "hook-pre-dispatch must make at most 2 quota attempts (1 retry)")
        self.assertGreaterEqual(dt_r, 4.0)
        self.assertLess(dt_r, 15.0)

    def test_aud_o3f_03_post_dispatch_records_unrelated_unguarded_agy_without_killing(self):
        import agyctl as ctl_mod
        import argparse

        runs_dir = self.env["AGYCTL_RUNS_DIR"]
        os.makedirs(runs_dir, exist_ok=True)
        run_cwd = os.path.join(self.root, "matched-cwd")
        os.makedirs(run_cwd, exist_ok=True)

        # 1. Deterministic process-table test (works whether runner is under agy-guard or not):
        #    unrelated agy.exe started within 30s with --dangerously-skip-permissions (is_plugin_agy=True)
        #    but NOT matching run pid, descendants, cwd, or run_id -> recorded in incident, blocks, NOT killed;
        #    cwd-matched unguarded agy.exe -> IS killed.
        now_dt = ctl_mod.now_utc()
        now_iso = ctl_mod.iso_us(now_dt)
        now_ts = now_dt.timestamp()
        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "run-other-check-1",
            "argv": [self.guard_path, "--model", "gemini-4-hydrogen-medium", "--print", "hi"],
            "pid": 999990,
            "started_at": now_ts,
            "cwd": run_cwd,
            "state": "finished",
        })
        sim_procs = [
            ctl_mod._normalize_proc_entry({
                "pid": 880001,
                "ppid": 1,
                "name": "agy.exe",
                "command_line": "agy.exe --dangerously-skip-permissions --print other-project",
                "creation_date": now_iso,
            }),
            ctl_mod._normalize_proc_entry({
                "pid": 880002,
                "ppid": 1,
                "name": "agy.exe",
                "command_line": f"agy.exe --dangerously-skip-permissions --print {run_cwd}",
                "creation_date": now_iso,
            }),
        ]
        killed_calls = []

        def fake_kill(tpid, tname, tct, **_kw):
            killed_calls.append(tpid)
            return {"ok": True, "killed": [{"pid": tpid, "name": tname, "terminated": True}], "skipped": []}

        args_ns = argparse.Namespace(data_dir=self.data, settings=self.settings)
        old_env = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(self.ok_env)
            os.environ["AGY_GUARD_STATE_DIR"] = os.path.join(self.root, "empty-guard-states")
            d_s, rc_s = ctl_mod.evaluate_post_dispatch(
                args_ns,
                stdin_data={"hook_event_name": "PostToolUse", "tool_response": {"run_id": "run-other-check-1"}},
                procs_fn=lambda: sim_procs,
                kill_fn=fake_kill,
            )
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        self.assertEqual(rc_s, 0, d_s)
        self.assertEqual(d_s.get("decision"), "block", d_s)
        self.assertEqual(killed_calls, [880002], "only cwd-matched agy.exe may be killed, never unrelated 880001")
        self.assertIn("880001", d_s.get("reason", ""))
        self.assertIn("NOT terminated", d_s.get("reason", ""))
        inc_s = d_s.get("incident") or {}
        other_list = inc_s.get("other_unguarded_agy") or []
        self.assertEqual([x.get("pid") for x in other_list], [880001], inc_s)

        # Subsequent pre-dispatch is blocked until repair
        rc_pre, d_pre, _, _ = self._run_pre_hook()
        self._assert_denied(rc_pre, d_pre, "incident")
        H.run_ctl_inproc(["repair", "--yes"], self.env)

        # 2. Real spawned process test: matched unguarded agy.exe (run_id/pid) is terminated while
        #    an unrelated unguarded agy.exe (--dangerously-skip-permissions) started in the same window stays alive.
        fake_bin = os.path.join(self.root, "fake-agy-other")
        os.makedirs(fake_bin, exist_ok=True)
        fake_agy_exe = os.path.join(fake_bin, "agy.exe")
        shutil.copyfile(sys.executable, fake_agy_exe)
        with open(os.path.join(fake_bin, "pyvenv.cfg"), "w", encoding="utf-8") as fh:
            fh.write("home = {}\ninclude-system-site-packages = false\n".format(os.path.dirname(sys.executable)))
        spawn_env = H.clean_env({"PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")})

        unrelated_proc = subprocess.Popen(
            [fake_agy_exe, "-c", "import time; time.sleep(180)", "--dangerously-skip-permissions", "--print", "other"],
            env=spawn_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
        self._spawned.append(unrelated_proc)
        matched_started = time.time()
        matched_proc = subprocess.Popen(
            [fake_agy_exe, "-c", "import time; time.sleep(180)", "--print", "run-real-match-1"],
            env=spawn_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
        self._spawned.append(matched_proc)
        t_wait = time.monotonic() + 15.0
        while time.monotonic() < t_wait and not (
            H.tasklist_alive(unrelated_proc.pid) and H.tasklist_alive(matched_proc.pid)
        ):
            time.sleep(0.05)
        self.assertTrue(H.tasklist_alive(unrelated_proc.pid))
        self.assertTrue(H.tasklist_alive(matched_proc.pid))

        H.write_record(runs_dir, {
            "schema": 1,
            "run_id": "run-real-match-1",
            "argv": [fake_agy_exe, "--model", "gemini-4-hydrogen-medium", "--print", "hi"],
            "pid": matched_proc.pid,
            "started_at": matched_started,
            "cwd": run_cwd,
            "state": "running",
        })
        real_env = dict(self.ok_env)
        real_env.pop("AGYCTL_PROCS_JSON", None)
        real_env.pop("AGYCTL_SELF_PID", None)
        rc_r, d_r, _, _ = self._run_post_hook(
            real_env,
            {"hook_event_name": "PostToolUse", "tool_response": {"run_id": "run-real-match-1"}},
        )
        self.assertEqual(rc_r, 0, d_r)
        self.assertEqual(d_r.get("decision"), "block", d_r)
        self.assertTrue(H.wait_dead([matched_proc.pid], timeout=45), "proven unguarded agy.exe must be terminated")
        self.assertIsNone(unrelated_proc.poll(), "unrelated agy.exe must NOT be terminated")
        self.assertTrue(H.tasklist_alive(unrelated_proc.pid))
        H.run_ctl_inproc(["repair", "--yes"], self.env)

    def test_aud_o3f_01_test_mode_never_reads_real_registry_and_env_scrubbed(self):
        import importlib.util
        import agyctl as ctl_mod

        # 1. helpers.clean_env / run_tests.scrub_host_env scrub all host AGY_*, MCP_*, AGENT_MCP_*, CLAUDE*, CLAUDECODE
        dirty = {
            "PATH": os.environ.get("PATH", ""),
            "AGY_BIN": r"C:\host\agy-guard.exe",
            "AGY_MCP_MODEL": "host-model",
            "MCP_TIMEOUT": "180000",
            "AGENT_MCP_QUOTA_CHECK_TIMEOUT": "99",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_SESSION_ID": "host-sess",
        }
        cleaned = H.scrub_host_env(dict(dirty))
        self.assertEqual(list(cleaned.keys()), ["PATH"])

        # 2. Poison winreg in-process and verify agyctl & launcher in test mode NEVER call it (even without AGYCTL_FAKE_REG_JSON)
        class _ForbiddenWinreg:
            HKEY_CURRENT_USER = object()
            HKEY_LOCAL_MACHINE = object()
            KEY_READ = 1
            KEY_SET_VALUE = 2
            REG_SZ = 1
            REG_EXPAND_SZ = 2

            def OpenKey(self, *a, **kw):
                raise AssertionError("Real Windows registry accessed in test mode! args={!r}".format(a))

            def QueryValueEx(self, *a, **kw):
                raise AssertionError("Real Windows registry QueryValueEx in test mode!")

            def SetValueEx(self, *a, **kw):
                raise AssertionError("Real Windows registry SetValueEx in test mode!")

            def DeleteValue(self, *a, **kw):
                raise AssertionError("Real Windows registry DeleteValue in test mode!")

        forbidden = _ForbiddenWinreg()
        old_ctl_winreg = ctl_mod.winreg
        old_sys_winreg = sys.modules.get("winreg")
        launcher_path = os.path.join(H.REPO_ROOT, "tools", "launcher.py")
        spec = importlib.util.spec_from_file_location("launcher_reg_guard", launcher_path)
        launcher_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher_mod)

        env_no_fake = dict(self.env)
        env_no_fake.pop("AGYCTL_FAKE_REG_JSON", None)
        old_env = os.environ.copy()
        try:
            ctl_mod.winreg = forbidden
            sys.modules["winreg"] = forbidden
            os.environ.clear()
            os.environ.update(env_no_fake)

            self.assertEqual(ctl_mod.read_registry_env(), {"hkcu": {}, "hklm": {}})
            self.assertEqual(ctl_mod._registry_path(), "")
            self.assertTrue(ctl_mod._write_hkcu_env({"AGY_BIN": ("x", "REG_SZ")}))

            rc_doc, _doc, so_doc, se_doc = H.run_ctl_inproc(["doctor", "--fast", "--json"], env_no_fake)
            self.assertIn(rc_doc, (0, 1), (so_doc, se_doc))

            # Launcher dry-run in test mode with poisoned winreg (uses ctl_mod loaded with poisoned sys.modules['winreg'])
            proj = H.make_project()
            try:
                os.environ["AGYCTL_BIN"] = H.AGYCTL
                rc_l = launcher_mod.run_launcher(
                    [proj, "--dry-run"],
                    cwd=self.root,
                    output_fn=lambda _s: None,
                    procs_fn=lambda: [],
                    app_id_fn=lambda: "Claude_fake!Claude",
                )
                self.assertEqual(rc_l, 0)
            finally:
                H.rmtree(proj)
        finally:
            ctl_mod.winreg = old_ctl_winreg
            if old_sys_winreg is not None:
                sys.modules["winreg"] = old_sys_winreg
            os.environ.clear()
            os.environ.update(old_env)

        # 3. Subprocess guard check: poison winreg before importing/invoking agyctl in a fresh subprocess with AGYCTL_TEST=1
        probe_code = (
            "import sys, winreg\n"
            "def _fail(*a, **kw): raise AssertionError('winreg called in test mode')\n"
            "winreg.OpenKey = _fail\n"
            "winreg.QueryValueEx = _fail\n"
            "winreg.SetValueEx = _fail\n"
            "sys.path.insert(0, {!r})\n"
            "import agyctl\n"
            "agyctl.winreg = winreg\n"
            "sys.exit(agyctl.main(['doctor', '--fast', '--json']))\n"
        ).format(os.path.dirname(H.AGYCTL))
        p_sub = subprocess.run(
            [sys.executable, "-B", "-c", probe_code],
            env=env_no_fake, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertIn(p_sub.returncode, (0, 1), p_sub.stdout + "\n" + p_sub.stderr)
        self.assertNotIn("winreg called in test mode", p_sub.stderr)


if __name__ == "__main__":
    unittest.main()
