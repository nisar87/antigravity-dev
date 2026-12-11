"""SIMULATED: O2d tests for one-supervisor-per-project lock, AUD-O2c-01 gating, AUD-O2a-01, and --desktop-link."""

import datetime
import importlib.util
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.parse

import helpers as H

LAUNCHER_PY = os.path.join(H.REPO_ROOT, "tools", "launcher.py")


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _session_procs(claude_pid, self_pid, creation_date="2026-12-11T03:00:00Z", extra=None):
    procs = [
        {
            "pid": claude_pid,
            "ppid": 1,
            "name": "claude.exe",
            "command_line": "claude.exe",
            "creation_date": creation_date,
        },
        {
            "pid": self_pid,
            "ppid": claude_pid,
            "name": "python.exe",
            "command_line": "python.exe -B agyctl.py",
            "creation_date": creation_date,
        },
    ]
    if extra:
        procs.extend(extra)
    return procs


class SimulatedO2dSupervisorLockTests(unittest.TestCase):
    """SIMULATED: per-project supervisor lock, multiprocess race, AUD-O2c-01, AUD-O2a-01, and --desktop-link."""

    def setUp(self):
        self.root = H.new_dir("o2d")
        self.data = os.path.join(self.root, "data")
        self.cfg = os.path.join(self.root, "cfg")
        self.sm = os.path.join(self.root, "StartMenu")
        self.reg_file = os.path.join(self.root, "reg.json")
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.cfg, exist_ok=True)
        os.makedirs(self.sm, exist_ok=True)
        with open(self.reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)
        self.settings = os.path.join(self.cfg, "settings.json")
        H.write_installed_plugins(self.cfg)
        self.env = H.ctl_env(self.data, settings=self.settings, extra={
            "CLAUDE_CONFIG_DIR": self.cfg,
            "AGYCTL_START_MENU_DIR": self.sm,
            "AGYCTL_FAKE_REG_JSON": self.reg_file,
            "AGYCTL_CLAUDE": "",
            "AGYCTL_PROCS_JSON": "[]",
        })

    def tearDown(self):
        H.rmtree(self.root)

    def test_two_fake_supervisors_on_one_project_enforcement_and_heartbeat(self):
        proj = H.make_project()
        try:
            procs_both = _session_procs(51000, 51001, "2026-12-11T03:00:00Z") + _session_procs(
                52000, 52001, "2026-12-11T03:05:00Z"
            )
            env_a = dict(
                self.env,
                AGYCTL_PROCS_JSON=json.dumps(procs_both),
                AGYCTL_SELF_PID="51001",
                CLAUDE_CODE_SESSION_ID="sess-alpha-123",
                CLAUDE_AUTH_TOKEN="secret-token-do-not-store",
            )
            env_b = dict(
                self.env,
                AGYCTL_PROCS_JSON=json.dumps(procs_both),
                AGYCTL_SELF_PID="52001",
                CLAUDE_CODE_SESSION_ID="sess-beta-456",
            )

            # Session B cannot skip lock acquire and run init-project/preflight
            rc_no_lock, d_nl, so_nl, _ = H.run_ctl_inproc(["preflight", "--project-dir", proj], env_b)
            self.assertEqual(rc_no_lock, 10, so_nl)
            self.assertFalse(d_nl["ok"])

            # Session A acquires lock
            rc_acq, d_acq, so_acq, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_a)
            self.assertEqual(rc_acq, 0, so_acq)
            self.assertTrue(d_acq["acquired"])
            lock_path = os.path.join(proj, ".agent-runs", "antigravity-dev", "supervisor.lock")
            self.assertTrue(os.path.isfile(lock_path))
            with open(lock_path, "r", encoding="utf-8") as fh:
                lock_data = json.load(fh)
            self.assertEqual(lock_data["owner"]["pid"], 51000)
            self.assertEqual(lock_data["owner"]["kind"], "claude_ancestor")
            self.assertEqual(lock_data["project"], os.path.abspath(proj))
            self.assertIn("CLAUDE_CODE_SESSION_ID", lock_data["session_env"]["present"])
            self.assertEqual(lock_data["session_env"]["values"].get("CLAUDE_CODE_SESSION_ID"), "sess-alpha-123")
            self.assertNotIn("secret-token-do-not-store", json.dumps(lock_data))
            self.assertNotIn("CLAUDE_AUTH_TOKEN", lock_data["session_env"]["present"])

            # projects.json updated
            reg_path = os.path.join(self.data, "projects.json")
            self.assertTrue(os.path.isfile(reg_path))
            with open(reg_path, "r", encoding="utf-8") as fh:
                reg = json.load(fh)
            self.assertIn(os.path.abspath(proj), [p["path"] for p in reg["projects"]])

            # Session B tries to acquire -> refused exit 10 + plain HH:MM message
            rc_b, d_b, so_b, se_b = H.run_ctl_inproc(["lock", "acquire", proj], env_b)
            self.assertEqual(rc_b, 10, so_b)
            self.assertFalse(d_b["ok"])
            self.assertRegex(
                d_b["error"],
                r"^Another Claude session started at \d{2}:\d{2} is already supervising this project\. Finish or close it first\.$",
            )
            self.assertIn("Next step: Another Claude session started at", se_b)

            # Session A initializes project and runs workflow commands (which succeed and refresh heartbeat)
            rc, _, so, _ = H.run_ctl_inproc(["init-project", proj], env_a)
            self.assertEqual(rc, 0, so)
            rc, _, so, _ = H.run_ctl_inproc(["state", proj, "--req", "R1", "--text", "Implement add", "--budget", "3", "--status", "running"], env_a)
            self.assertEqual(rc, 0, so)

            # Set heartbeat_utc to 2 hours ago; Session B MUST STILL BE REFUSED because Session A is live!
            with open(lock_path, "r", encoding="utf-8") as fh:
                ld = json.load(fh)
            old_hb = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            ld["heartbeat_utc"] = old_hb
            with open(lock_path, "w", encoding="utf-8") as fh:
                json.dump(ld, fh, indent=2)

            rc_b_oldhb, d_b_oldhb, so_b_oldhb, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_b)
            self.assertEqual(rc_b_oldhb, 10, so_b_oldhb)
            self.assertIn("already supervising this project", d_b_oldhb["error"])

            # Prepare dummy guard state for await-run check
            runs_dir = os.path.join(self.data, "runs")
            guard_dir = os.path.join(self.data, "guard-runs")
            os.makedirs(runs_dir, exist_ok=True)
            os.makedirs(guard_dir, exist_ok=True)
            H.write_record(runs_dir, {
                "schema": 1, "run_id": "run-lock-1", "pid": 88001,
                "argv": [H.GUARD, "--print", "hi"], "cwd": proj, "state": "running",
            })
            with open(os.path.join(guard_dir, "88001.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "guard_pid": 88001, "child_pid": 88002, "cwd": proj,
                    "started_utc": "2026-12-11T03:01:00Z", "ended_utc": "2026-12-11T03:02:00Z",
                    "state": "exited", "exit_code": 0,
                }, fh)
            env_a_aw = dict(env_a, AGY_GUARD_STATE_DIR=guard_dir, AGYCTL_STDOUT_STABLE_SECONDS="0")
            env_b_aw = dict(env_b, AGY_GUARD_STATE_DIR=guard_dir, AGYCTL_STDOUT_STABLE_SECONDS="0")

            # Session B refused with exit 10 on preflight, brief, await-run, outcome, state write
            for cmd in (
                ["preflight", "--project-dir", proj],
                ["brief", proj, "--iteration", "1", "--set-iteration"],
                ["await-run", "--run-id", "run-lock-1", "--max-wait", "0"],
                ["outcome", proj, "--iteration", "1", "--model", "m1", "--category", "general", "--result", "pass"],
                ["state", proj, "--budget", "9"],
                ["finding", proj, "--id", "F1", "--req", "R1", "--text", "bad"],
                ["verify", proj, "--req", "R1", "--evidence", "verified manually in test"],
                ["usage-snapshot", proj, "--iteration", "1", "--label", "before"],
                ["progress", proj],
                ["log", proj, "--kind", "history", "--text", "note"],
            ):
                e_use = env_b_aw if cmd[0] == "await-run" else env_b
                rc_ref, d_ref, so_ref, _ = H.run_ctl_inproc(cmd, e_use)
                self.assertEqual(rc_ref, 10, "expected exit 10 for {}: {}".format(cmd, so_ref))
                self.assertFalse(d_ref["ok"])

            # Session A succeeds on preflight, brief, await-run, outcome and refreshes heartbeat_utc
            for cmd in (
                ["preflight", "--project-dir", proj],
                ["brief", proj, "--iteration", "1", "--set-iteration"],
                ["await-run", "--run-id", "run-lock-1", "--max-wait", "0"],
                ["outcome", proj, "--iteration", "1", "--model", "m1", "--category", "general", "--result", "pass"],
            ):
                e_use = env_a_aw if cmd[0] == "await-run" else env_a
                rc_ok, _d_ok, so_ok, se_ok = H.run_ctl_inproc(cmd, e_use)
                self.assertEqual(rc_ok, 0, "expected exit 0 for {}: {} {}".format(cmd, so_ok, se_ok))

            with open(lock_path, "r", encoding="utf-8") as fh:
                ld_after = json.load(fh)
            self.assertNotEqual(ld_after["heartbeat_utc"], old_hb)

            # Session B cannot release Session A's lock without --other --i-understand
            rc_rel_b, _, so_rel_b, _ = H.run_ctl_inproc(["lock", "release", proj], env_b)
            self.assertEqual(rc_rel_b, 10, so_rel_b)
            rc_rel_half, _, so_rel_half, _ = H.run_ctl_inproc(["lock", "release", proj, "--other"], env_b)
            self.assertEqual(rc_rel_half, 7, so_rel_half)

            # Normal end (`state --status done`) by Session A releases the lock
            rc_done, d_done, so_done, _ = H.run_ctl_inproc(["state", proj, "--status", "done"], env_a)
            self.assertEqual(rc_done, 0, so_done)
            self.assertTrue(d_done.get("lock_released"))
            self.assertFalse(os.path.exists(lock_path))

            # Explicit `lock release` is idempotent after release
            rc_rel_id, d_rel_id, so_rel_id, _ = H.run_ctl_inproc(["lock", "release", proj], env_a)
            self.assertEqual(rc_rel_id, 0, so_rel_id)
            self.assertFalse(d_rel_id["released"])
        finally:
            H.rmtree(proj)

    def test_atomic_multiprocess_acquire_n_contenders_exactly_one_wins(self):
        proj = H.make_project()
        try:
            n = 6
            all_procs = []
            for i in range(n):
                all_procs.extend(_session_procs(61000 + i * 10, 61001 + i * 10, "2026-12-11T03:10:00Z"))
            procs_json = json.dumps(all_procs)

            children = []
            for i in range(n):
                env_i = dict(
                    self.env,
                    AGYCTL_PROCS_JSON=procs_json,
                    AGYCTL_SELF_PID=str(61001 + i * 10),
                )
                p = subprocess.Popen(
                    [sys.executable, "-B", H.AGYCTL, "lock", "acquire", proj],
                    env=env_i,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                children.append((i, p))

            results = []
            for i, p in children:
                so, se = p.communicate(timeout=120)
                results.append((i, p.returncode, so, se))

            winners = [r for r in results if r[1] == 0]
            losers = [r for r in results if r[1] == 10]
            self.assertEqual(len(winners), 1, "expected exactly 1 winner among {} contenders: {}".format(n, results))
            self.assertEqual(len(losers), n - 1, "expected {} losers: {}".format(n - 1, results))
            winner_idx = winners[0][0]
            expected_pid = 61000 + winner_idx * 10
            lock_path = os.path.join(proj, ".agent-runs", "antigravity-dev", "supervisor.lock")
            with open(lock_path, "r", encoding="utf-8") as fh:
                ldata = json.load(fh)
            self.assertEqual(ldata["owner"]["pid"], expected_pid)
        finally:
            H.rmtree(proj)

    def test_stale_owner_and_pid_reuse_automatic_takeover(self):
        proj = H.make_project()
        try:
            # 1. Owner disappears -> stale -> Session B takes over automatically with plain message
            procs_a = _session_procs(53000, 53001, "2026-12-11T03:00:00Z")
            env_a = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_a), AGYCTL_SELF_PID="53001")
            rc_a, _, so_a, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_a)
            self.assertEqual(rc_a, 0, so_a)

            procs_b_only = _session_procs(54000, 54001, "2026-12-11T03:20:00Z")
            env_b = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_b_only), AGYCTL_SELF_PID="54001")
            rc_b, d_b, so_b, se_b = H.run_ctl_inproc(["lock", "acquire", proj], env_b)
            self.assertEqual(rc_b, 0, so_b)
            self.assertTrue(d_b["took_over_stale"])
            self.assertIn("Took over stale supervisor lock", d_b["message"])
            self.assertIn("Took over stale supervisor lock", se_b)
            self.assertEqual(d_b["lock"]["owner"]["pid"], 54000)

            # 2. PID reuse Case A: PID 54000 now belongs to notepad.exe
            procs_reused_img = _session_procs(55000, 55001, "2026-12-11T03:30:00Z", extra=[
                {"pid": 54000, "ppid": 1, "name": "notepad.exe", "command_line": "notepad.exe", "creation_date": "2026-12-11T03:20:00Z"}
            ])
            env_c = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_reused_img), AGYCTL_SELF_PID="55001")
            rc_c, d_c, so_c, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_c)
            self.assertEqual(rc_c, 0, so_c)
            self.assertTrue(d_c["took_over_stale"])
            self.assertEqual(d_c["lock"]["owner"]["pid"], 55000)

            # 3. PID reuse Case B: PID 55000 now belongs to a DIFFERENT claude.exe with newer creation_date
            procs_reused_ts = _session_procs(56000, 56001, "2026-12-11T03:45:00Z", extra=[
                {"pid": 55000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2026-12-11T03:44:00Z"}
            ])
            env_d = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_reused_ts), AGYCTL_SELF_PID="56001")
            rc_d, d_d, so_d, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_d)
            self.assertEqual(rc_d, 0, so_d)
            self.assertTrue(d_d["took_over_stale"])
            self.assertEqual(d_d["lock"]["owner"]["pid"], 56000)

            # Explicit --other --i-understand release works even from another session
            rc_force, d_force, so_force, _ = H.run_ctl_inproc(["lock", "release", proj, "--other", "--i-understand"], env_b)
            self.assertEqual(rc_force, 0, so_force)
            self.assertTrue(d_force["released"])
            self.assertTrue(d_force["forced_other"])
        finally:
            H.rmtree(proj)

    def test_restart_consent_checks_real_locks_and_uninstall_releases(self):
        agyctl = _load_module("agyctl_o2d_rst", H.AGYCTL)
        proj = H.make_project()
        try:
            procs_a = _session_procs(57000, 57001, "2026-12-11T03:00:00Z")
            env_a = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_a), AGYCTL_SELF_PID="57001")
            rc_acq, _, so_acq, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_a)
            self.assertEqual(rc_acq, 0, so_acq)

            import argparse
            args_ns = argparse.Namespace(data_dir=self.data, settings=self.settings)

            old_env = os.environ.copy()
            try:
                os.environ.clear()
                os.environ.update(self.env)
                # Confirm AGYCTL_SUPERVISOR_LOCK_HELD placeholder is completely removed/ignored
                os.environ["AGYCTL_SUPERVISOR_LOCK_HELD"] = "1"
                held_stale, _reasons_stale = agyctl.has_active_runs_or_locks(args_ns, procs=[])
                self.assertFalse(held_stale, "stale lock + removed placeholder must NOT block restart")

                # With live owner process in procs -> real lock blocks restart
                held_live, reasons_live = agyctl.has_active_runs_or_locks(args_ns, procs=procs_a)
                self.assertTrue(held_live)
                self.assertTrue(any("live supervisor lock" in r for r in reasons_live))
            finally:
                os.environ.clear()
                os.environ.update(old_env)

            # Uninstall releases caller-owned lock
            rc_un, d_un, so_un, _ = H.run_ctl_inproc(["uninstall"], env_a)
            self.assertEqual(rc_un, 0, so_un)
            lock_path = os.path.join(proj, ".agent-runs", "antigravity-dev", "supervisor.lock")
            self.assertFalse(os.path.exists(lock_path))
            self.assertIn(lock_path, d_un.get("locks_released") or [])
        finally:
            H.rmtree(proj)

    def test_aud_o2c_01_hooks_ignored_without_agyctl_test(self):
        agyctl = _load_module("agyctl_o2d_gate", H.AGYCTL)
        launcher = _load_module("launcher_o2d_gate", LAUNCHER_PY)

        marker_close = os.path.join(self.root, "marker_close.txt")
        marker_launch = os.path.join(self.root, "marker_launch.txt")
        marker_clip = os.path.join(self.root, "marker_clip.txt")
        hook_script = os.path.join(self.root, "touch_marker.py")
        with open(hook_script, "w", encoding="utf-8") as fh:
            fh.write("import sys\nopen(sys.argv[1], 'w').write('RAN')\n")
        fake_agyctl = os.path.join(self.root, "fake_agyctl.py")
        with open(fake_agyctl, "w", encoding="utf-8") as fh:
            fh.write("# fake\n")

        old_env = os.environ.copy()
        try:
            os.environ.pop("AGYCTL_TEST", None)
            os.environ["AGYCTL_DESKTOP_CLOSE_CMD"] = '"{}" -B "{}" "{}"'.format(sys.executable, hook_script, marker_close)
            os.environ["AGYCTL_APP_LAUNCHER_CMD"] = '"{}" -B "{}" "{}"'.format(sys.executable, hook_script, marker_launch)
            os.environ["AGYCTL_CLIPBOARD_CMD"] = '"{}" -B "{}" "{}"'.format(sys.executable, hook_script, marker_clip)
            os.environ["AGYCTL_BIN"] = fake_agyctl
            os.environ["AGYCTL_CLAUDE"] = fake_agyctl
            os.environ["AGYCTL_CSC"] = fake_agyctl
            os.environ["AGYCTL_PROCS_JSON"] = '[{"pid": 999999, "ppid": 1, "name": "agy-guard.exe", "command_line": "agy-guard.exe", "creation_date": "2026-12-11T03:00:00Z"}]'
            os.environ["AGYCTL_SELF_PID"] = "999998"
            os.environ["AGYCTL_FAKE_REG_JSON"] = json.dumps({"hkcu": {"AGY_BIN": "fake"}, "hklm": {}})
            os.environ["AGYCTL_GUARD_SELFTEST_FAIL"] = "1"
            os.environ["AGYCTL_FAIL_SHORTCUT"] = "1"
            os.environ["AGYCTL_DESKTOP_APP_ID"] = "Fake_App!Id"
            os.environ["AGYCTL_START_MENU_DIR"] = self.sm

            # Without AGYCTL_TEST=1, none of the hooks are honored:
            ok_close, _ = agyctl._default_close_desktop_windows([])
            self.assertTrue(ok_close)
            self.assertFalse(os.path.exists(marker_close), "AGYCTL_DESKTOP_CLOSE_CMD ran without AGYCTL_TEST=1")

            ok_launch, _ = agyctl._default_launch_desktop_app("")
            self.assertFalse(ok_launch)  # returns False because empty app_id and override ignored!
            self.assertFalse(os.path.exists(marker_launch), "AGYCTL_APP_LAUNCHER_CMD ran without AGYCTL_TEST=1")

            self.assertNotEqual(os.path.abspath(launcher.resolve_agyctl_path(self.data)), os.path.abspath(fake_agyctl))
            self.assertNotEqual(agyctl.tool_cmd("AGYCTL_CLAUDE", "claude"), [sys.executable, "-B", fake_agyctl])
            self.assertNotEqual(agyctl._find_csc(), [sys.executable, fake_agyctl])
            self.assertEqual(agyctl._self_pid(), os.getpid())
            self.assertNotEqual(agyctl._start_menu_dir(), os.path.abspath(self.sm))

            # Run agyctl paths subprocess without AGYCTL_TEST=1 -> AGYCTL_PROCS_JSON ignored too
            env_no_test = dict(os.environ)
            env_no_test.pop("AGYCTL_TEST", None)
            rc, pf, so, _ = H.run_ctl(["preflight"], env_no_test)
            # In real proc list, fake pid 999999 agy-guard.exe from AGYCTL_PROCS_JSON must NOT appear
            if pf and isinstance(pf.get("agy_guards"), list):
                self.assertFalse(any(g.get("pid") == 999999 for g in pf["agy_guards"]))

            # With AGYCTL_TEST=1, AGYCTL_CLIPBOARD_CMD / AGYCTL_BIN / AGYCTL_DESKTOP_CLOSE_CMD ARE active
            os.environ["AGYCTL_TEST"] = "1"
            self.assertEqual(os.path.abspath(launcher.resolve_agyctl_path(self.data)), os.path.abspath(fake_agyctl))
            ok_clip, _ = launcher._default_copy_clipboard("hello")
            self.assertTrue(ok_clip)
            self.assertTrue(os.path.exists(marker_clip))
            ok_close2, _ = agyctl._default_close_desktop_windows([1234])
            self.assertTrue(ok_close2)
            self.assertTrue(os.path.exists(marker_close))
            ok_launch2, _ = agyctl._default_launch_desktop_app("Fake!Id")
            self.assertTrue(ok_launch2)
            self.assertTrue(os.path.exists(marker_launch))
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_aud_o2a_01_confirmation_guard_rebuild_and_await_run_message(self):
        # 1. Pre-0.10 guard state (exited without ended_utc) -> await-run reports not auditable + repair hint
        guard_runs = os.path.join(self.data, "guard-runs")
        os.makedirs(guard_runs, exist_ok=True)
        gpid = 992201
        with open(os.path.join(guard_runs, "{}.json".format(gpid)), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid,
                "child_pid": 992202,
                "cwd": self.root,
                "started_utc": "2026-12-10T01:00:00Z",
                "state": "exited",
                "exit_code": 0,
            }, fh)
        env_aw = dict(self.env, AGY_GUARD_STATE_DIR=guard_runs, AGYCTL_PROCS_JSON="[]")
        rc, aw, so, _ = H.run_ctl_inproc(["await-run", "--guard-pid", str(gpid), "--max-wait", "0"], env_aw)
        self.assertEqual(rc, 3, so)
        self.assertFalse(aw["auditable"])
        self.assertEqual(aw["error"], "guard predates 0.10, run repair")
        self.assertEqual(aw["next_step"], "guard predates 0.10: run antigravity-dev repair")

        # 2. Both `update` and `repair` rebuild the installed guard binary
        gdst = os.path.join(self.data, "bin", "agy-guard.exe")
        os.makedirs(os.path.dirname(gdst), exist_ok=True)
        with open(gdst, "wb") as fh:
            fh.write(b"stale-pre-0.10-guard")
        rc_up, up, so_up, _ = H.run_ctl_inproc(["update"], dict(self.env, AGYCTL_PROCS_JSON="[]"))
        self.assertEqual(rc_up, 0, so_up)
        self.assertEqual(up["state"], "completed")
        with open(gdst, "rb") as fh:
            rebuilt_up = fh.read()
        self.assertNotEqual(rebuilt_up, b"stale-pre-0.10-guard")

        with open(gdst, "wb") as fh:
            fh.write(b"corrupt-guard-2")
        rc_rep, rep, so_rep, _ = H.run_ctl_inproc(["repair"], dict(self.env, AGYCTL_PROCS_JSON="[]"))
        self.assertEqual(rc_rep, 0, so_rep)
        self.assertEqual(rep["state"], "completed")
        with open(gdst, "rb") as fh:
            rebuilt_rep = fh.read()
        self.assertNotEqual(rebuilt_rep, b"corrupt-guard-2")

    def test_launcher_desktop_link_url_construction_and_fallback(self):
        launcher = _load_module("launcher_o2d_link", LAUNCHER_PY)

        # URL construction with spaces, unicode, quotes, and query delimiters
        folder = r'C:\Users\Test\My Projects\café 日本語 "app"'
        prompt = '/antigravity-dev:antigravity-dev "{}" Build "café & tea" v=1?'.format(folder)
        url = launcher.build_desktop_deep_link(folder, prompt)
        self.assertTrue(url.startswith("claude://code/new?"))
        self.assertNotIn(" ", url)
        self.assertNotIn('"', url)
        parsed = urllib.parse.urlsplit(url)
        self.assertEqual(parsed.scheme, "claude")
        self.assertEqual(parsed.netloc, "code")
        self.assertEqual(parsed.path, "/new")
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["folder"], [folder])
        self.assertEqual(qs["prompt"], [prompt])

        # Default mode is clipboard + AppUserModelID (does NOT call open_url_fn)
        rc_inst, _, so_inst, _ = H.run_ctl_inproc(["install", "--yes-consented"], dict(self.env, AGYCTL_PROCS_JSON="[]", AGYCTL_CLAUDE=""))
        # Install guard via setup so doctor passes
        rc_set, _, so_set, _ = H.run_ctl_inproc(["setup"], dict(self.env, AGYCTL_PROCS_JSON="[]"))
        self.assertEqual(rc_set, 0, so_set)

        proj = os.path.join(self.root, "My Café App")
        os.makedirs(proj, exist_ok=True)
        old_env = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(self.env)
            os.environ["AGYCTL_PROCS_JSON"] = "[]"
            os.environ["AGYCTL_BIN"] = H.AGYCTL

            clips = []
            opened_urls = []
            launched_apps = []
            lines = []
            rc_def = launcher.run_launcher(
                [proj, "--req", 'Fix "quotes"'],
                cwd=self.root,
                output_fn=lines.append,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                app_id_fn=lambda: "Claude_fake!Claude",
                launch_fn=lambda aid: (launched_apps.append(aid), (True, ""))[1],
                open_url_fn=lambda u: (opened_urls.append(u), (True, ""))[1],
            )
            self.assertEqual(rc_def, 0, "\n".join(lines))
            self.assertEqual(opened_urls, [])
            self.assertEqual(launched_apps, ["Claude_fake!Claude"])
            self.assertEqual(len(clips), 1)

            # --desktop-link mode prints experimental, copies clipboard fallback, and calls open_url_fn
            clips.clear()
            opened_urls.clear()
            launched_apps.clear()
            lines.clear()
            rc_link = launcher.run_launcher(
                [proj, "--desktop-link", "--req", 'Fix "quotes" & café'],
                cwd=self.root,
                output_fn=lines.append,
                clipboard_fn=lambda txt: (clips.append(txt), (True, ""))[1],
                open_url_fn=lambda u: (opened_urls.append(u), (True, ""))[1],
            )
            self.assertEqual(rc_link, 0, "\n".join(lines))
            joined = "\n".join(lines)
            self.assertIn("Experimental:", joined)
            self.assertIn("clipboard", joined.lower())
            self.assertEqual(launched_apps, [])
            self.assertEqual(len(clips), 1)
            self.assertEqual(len(opened_urls), 1)
            p_link = urllib.parse.urlsplit(opened_urls[0])
            q_link = urllib.parse.parse_qs(p_link.query)
            self.assertEqual(q_link["folder"], [os.path.abspath(proj)])
            self.assertEqual(q_link["prompt"], [clips[0]])

            # Desktop not installed: clear user message, no path/traceback error
            lines.clear()
            rc_nd = launcher.run_launcher(
                [proj],
                cwd=self.root,
                output_fn=lines.append,
                procs_fn=lambda: [],
                app_id_fn=lambda: None,
            )
            self.assertEqual(rc_nd, 1, "\n".join(lines))
            nd_text = "\n".join(lines)
            self.assertIn("Claude Desktop was not found", nd_text)
            self.assertNotIn("cannot find the path specified", nd_text.lower())
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_aud_o2d_01_missing_creation_ts_fails_closed(self):
        agyctl = _load_module("agyctl_o2d_aud01", H.AGYCTL)
        proj = H.make_project()
        try:
            # 1. _identities_match and _is_lock_live never match when creation_ts is missing
            no_ts_owner = {"pid": 71000, "name": "python.exe", "creation_date": None, "creation_ts": None, "kind": "ppid_fallback"}
            no_ts_proc = {"pid": 71000, "name": "python.exe", "creation_date": None, "creation_ts": None}
            self.assertFalse(agyctl._identities_match(no_ts_owner, no_ts_proc))
            self.assertFalse(agyctl._is_lock_live({"owner": no_ts_owner}, {71000: no_ts_proc}))

            # 2. Acquiring without a resolvable creation time is refused with exit 10 and plain message
            env_ppid_fallback = dict(self.env, AGYCTL_PROCS_JSON="[]", AGYCTL_SELF_PID="71001")
            rc_fb, d_fb, so_fb, se_fb = H.run_ctl_inproc(["lock", "acquire", proj], env_ppid_fallback)
            self.assertEqual(rc_fb, 10, so_fb)
            self.assertFalse(d_fb["ok"])
            self.assertIn("creation time", d_fb["error"].lower())
            self.assertIn("Next step:", se_fb)
            lock_path = os.path.join(proj, ".agent-runs", "antigravity-dev", "supervisor.lock")
            self.assertFalse(os.path.exists(lock_path))

            # parent_process without creation_date is also refused
            procs_parent_nots = [
                {"pid": 71000, "ppid": 1, "name": "cmd.exe", "command_line": "cmd.exe"},
                {"pid": 71001, "ppid": 71000, "name": "python.exe", "command_line": "python.exe"},
            ]
            env_parent_nots = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_parent_nots), AGYCTL_SELF_PID="71001")
            rc_pn, d_pn, so_pn, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_parent_nots)
            self.assertEqual(rc_pn, 10, so_pn)
            self.assertFalse(d_pn["ok"])
            self.assertIn("creation time", d_pn["error"].lower())

            # 3. Existing lock on disk without owner creation_ts fails closed:
            # treated as held (not stale, not owned, not live) and requires explicit release
            os.makedirs(os.path.dirname(lock_path), exist_ok=True)
            with open(lock_path, "w", encoding="utf-8") as fh:
                json.dump({
                    "schema": 1,
                    "project": os.path.abspath(proj),
                    "owner": no_ts_owner,
                    "acquired_utc": "2026-12-11T03:00:00Z",
                    "heartbeat_utc": "2026-12-11T03:00:00Z",
                }, fh, indent=2)

            procs_valid = _session_procs(72000, 72001, "2026-12-11T04:00:00Z")
            env_valid = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs_valid), AGYCTL_SELF_PID="72001")

            rc_st, d_st, so_st, _ = H.run_ctl_inproc(["lock", "status", proj], env_valid)
            self.assertEqual(rc_st, 0, so_st)
            self.assertTrue(d_st["locked"])
            self.assertFalse(d_st["live"])
            self.assertFalse(d_st["stale"])
            self.assertFalse(d_st["owned_by_caller"])
            self.assertFalse(d_st["verifiable_owner"])

            # Acquire must NOT auto-takeover; must refuse exit 10 and point to explicit release
            rc_acq, d_acq, so_acq, _ = H.run_ctl_inproc(["lock", "acquire", proj], env_valid)
            self.assertEqual(rc_acq, 10, so_acq)
            self.assertFalse(d_acq["ok"])
            self.assertIn("--other --i-understand", d_acq["error"])

            # Preflight also refuses exit 10
            rc_pf, d_pf, so_pf, _ = H.run_ctl_inproc(["preflight", "--project-dir", proj], env_valid)
            self.assertEqual(rc_pf, 10, so_pf)
            self.assertFalse(d_pf["ok"])

            # Normal release refuses (even from matching pid without creation_ts)
            rc_rel1, _, so_rel1, _ = H.run_ctl_inproc(["lock", "release", proj], env_parent_nots)
            self.assertEqual(rc_rel1, 7, so_rel1)
            self.assertTrue(os.path.isfile(lock_path))

            # Explicit release path clears it
            rc_rel2, d_rel2, so_rel2, _ = H.run_ctl_inproc(["lock", "release", proj, "--other", "--i-understand"], env_valid)
            self.assertEqual(rc_rel2, 0, so_rel2)
            self.assertTrue(d_rel2["released"])
            self.assertFalse(os.path.exists(lock_path))
        finally:
            H.rmtree(proj)


if __name__ == "__main__":
    unittest.main()
