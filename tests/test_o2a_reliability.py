"""SIMULATED: O2a reliability tests (guard-authoritative await-run, O1 audit fixes, token accounting)."""

import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

import helpers as H


def _iso_now(offset_seconds=0):
    dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=offset_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class SimulatedO2aReliabilityTests(unittest.TestCase):
    """SIMULATED: O2a guard-authoritative completion gate, O1 fixes, and token accounting."""

    def setUp(self):
        self.data = H.new_dir("o2a")
        self.runs = os.path.join(self.data, "runs")
        self.guard_runs = os.path.join(self.data, "guard-runs")
        os.makedirs(self.runs, exist_ok=True)
        os.makedirs(self.guard_runs, exist_ok=True)
        reg_file = os.path.join(self.data, "reg.json")
        with open(reg_file, "w", encoding="utf-8") as fh:
            json.dump({"hkcu": {}, "hklm": {}}, fh)
        self.env = H.ctl_env(self.data, extra={
            "AGY_GUARD_STATE_DIR": self.guard_runs,
            "AGYCTL_FAKE_REG_JSON": reg_file,
            "AGYCTL_STDOUT_STABLE_SECONDS": "0",
            "AGYCTL_AWAIT_POLL_SECONDS": "0.05",
            "AGYCTL_PROCS_JSON": "[]",
        })
        self.dirs = [self.data]
        self.procs = []
        self.pids = []

    def tearDown(self):
        for pid in self.pids:
            H.kill_tree(pid)
        for p in self.procs:
            try:
                p.wait(timeout=10)
            except Exception:
                pass
        for d in self.dirs:
            H.rmtree(d)

    def _make_fake_agy_script(self, body_py):
        d = H.new_dir("fakeagy")
        self.dirs.append(d)
        script = os.path.join(d, "fake_agy_o2a.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(body_py)
        return script

    def _start_guard(self, cwd, script_path, run_id, extra_env=None):
        out_p = os.path.join(self.runs, run_id + ".out")
        err_p = os.path.join(self.runs, run_id + ".err")
        g_env = H.guard_env(self.data, extra={
            "AGY_GUARD_TARGET_PREFIX": '"{}"'.format(script_path),
            "AGY_GUARD_RUN_ID": run_id,
            "AGY_GUARD_WRAPPER": "agent-delegation",
        })
        if extra_env:
            g_env.update(extra_env)
        with open(out_p, "wb") as o, open(err_p, "wb") as e:
            p = subprocess.Popen(
                H.dispatch_argv("gemini-4-hydrogen-high", "do it"),
                cwd=cwd,
                env=g_env,
                stdout=o,
                stderr=e,
                stdin=subprocess.DEVNULL,
            )
        self.pids.append(p.pid)
        self.procs.append(p)
        return p, out_p, err_p

    def _wait_guard_state(self, guard_pid, timeout=30.0):
        gpath = os.path.join(self.guard_runs, "{}.json".format(guard_pid))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if os.path.isfile(gpath):
                try:
                    with open(gpath, "r", encoding="utf-8") as fh:
                        return json.load(fh), gpath
                except Exception:
                    pass
            time.sleep(0.05)
        self.fail("guard state file did not appear: " + gpath)

    @H.slow
    def test_voxstride_premature_wrapper_completion_regression(self):
        """Reproduce VoxStride defect: wrapper says finished/null while guard+child still run."""
        proj = H.make_project()
        self.dirs.append(proj)
        flag_file = os.path.join(proj, "allow_exit.flag")
        script = self._make_fake_agy_script(
            "import os, sys, time\n"
            "flag = sys.argv[1] if False else os.path.join(os.getcwd(), 'allow_exit.flag')\n"
            "while not os.path.exists(flag):\n"
            "    time.sleep(0.05)\n"
            "print('{\"status\":\"SUCCESS\",\"response\":\"done\"}')\n"
        )
        p, out_p, err_p = self._start_guard(proj, script, "vox-1")
        st, _ = self._wait_guard_state(p.pid)
        self.assertEqual(st["state"], "running")
        self.assertEqual(st["run_id"], "vox-1")
        self.assertEqual(st["wrapper"], "agent-delegation")

        # Write premature wrapper record: state=finished, exit_code=None, ended_at early
        H.write_record(self.runs, {
            "schema": 1,
            "run_id": "vox-1",
            "pid": p.pid,
            "argv": [H.GUARD, "--print", "do it"],
            "cwd": proj,
            "started_at": time.time(),
            "ended_at": time.time(),
            "state": "finished",
            "exit_code": None,
            "stdout_path": out_p,
            "stderr_path": err_p,
        })

        # While guard + child are still running, preflight must refuse and await-run must return stale_record (exit 3)
        real_env = dict(self.env)
        real_env.pop("AGYCTL_PROCS_JSON", None)
        rc_pf, pf, so_pf, _ = H.run_ctl_inproc(["preflight", "--project-dir", proj], real_env)
        self.assertEqual(rc_pf, 3, so_pf)
        self.assertFalse(pf["ok"])
        self.assertTrue(pf["running_guard_states"])

        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--run-id", "vox-1", "--max-wait", "0.2"], real_env)
        self.assertEqual(rc, 3, so)
        self.assertEqual(res["status"], "stale_record")
        self.assertTrue(res["running"])
        self.assertIn("stale_record", res.get("discrepancy", ""))

        # Signal child to exit; guard writes exited + ended_utc; await-run must return complete (exit 0)
        with open(flag_file, "w", encoding="utf-8") as fh:
            fh.write("go\n")
        self.assertEqual(p.wait(timeout=60), 0)

        rc2, res2, so2, _ = H.run_ctl_inproc(["await-run", "--run-id", "vox-1", "--max-wait", "5"], real_env)
        self.assertEqual(rc2, 0, so2)
        self.assertEqual(res2["status"], "complete")
        self.assertEqual(res2["exit_code"], 0)
        self.assertTrue(res2["ended_utc"])
        self.assertEqual(res2["advisory_wrapper"]["state"], "finished")
        self.assertIsNone(res2["advisory_wrapper"]["exit_code"])

    def test_await_run_crash_when_guard_killed_state_running(self):
        proj = H.make_project()
        self.dirs.append(proj)
        gpid = 990101
        with open(os.path.join(self.guard_runs, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid,
                "child_pid": 990102,
                "cwd": proj,
                "started_utc": _iso_now(-10),
                "ended_utc": None,
                "state": "running",
                "exit_code": None,
            }, fh)
        H.write_record(self.runs, {
            "schema": 1, "run_id": "crash-1", "pid": gpid,
            "argv": [H.GUARD, "--print", "hi"], "cwd": proj,
            "started_at": time.time() - 10, "state": "running",
        })
        env = dict(self.env, AGYCTL_PROCS_JSON="[]")
        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--run-id", "crash-1", "--max-wait", "0"], env)
        self.assertEqual(rc, 3, so)
        self.assertEqual(res["status"], "crashed")
        self.assertFalse(res["auditable"])
        self.assertIsNone(res["exit_code"])

    @H.slow
    def test_await_run_timeout_124_with_real_guard(self):
        proj = H.make_project()
        self.dirs.append(proj)
        script = self._make_fake_agy_script("import time\ntime.sleep(10)\n")
        p, out_p, err_p = self._start_guard(proj, script, "to-124", extra_env={"AGY_GUARD_MAX_SECONDS": "2"})
        self.assertEqual(p.wait(timeout=90), 124)
        H.write_record(self.runs, {
            "schema": 1, "run_id": "to-124", "pid": p.pid,
            "argv": [H.GUARD, "--print", "hi"], "cwd": proj,
            "started_at": time.time() - 3, "stdout_path": out_p, "stderr_path": err_p,
        })
        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--run-id", "to-124", "--max-wait", "1"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(res["status"], "timed_out")
        self.assertEqual(res["exit_code"], 124)
        self.assertTrue(res["ended_utc"])

    def test_await_run_cancellation(self):
        proj = H.make_project()
        self.dirs.append(proj)
        gpid = 990201
        with open(os.path.join(self.guard_runs, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid, "child_pid": 990202, "cwd": proj,
                "started_utc": _iso_now(-20), "ended_utc": _iso_now(-1),
                "state": "cancelled", "exit_code": 130,
            }, fh)
        env = dict(self.env, AGYCTL_PROCS_JSON="[]")
        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--guard-pid", str(gpid), "--max-wait", "0"], env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(res["status"], "cancelled")
        self.assertTrue(res["auditable"])

    def test_await_run_pid_reuse_defeated(self):
        """Stale state file whose pid now belongs to another process (or newer start time) is not treated as live."""
        proj = H.make_project()
        self.dirs.append(proj)
        gpid = 990301
        with open(os.path.join(self.guard_runs, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid, "child_pid": 990302, "cwd": proj,
                "started_utc": _iso_now(-3600), "ended_utc": None,
                "state": "running", "exit_code": None,
            }, fh)
        # Same PID, but now belongs to notepad.exe (or agy-guard.exe started 1h later)
        procs = [{
            "pid": gpid, "ppid": 1, "name": "notepad.exe",
            "command_line": "notepad.exe", "creation_date": _iso_now(-10),
        }]
        env = dict(self.env, AGYCTL_PROCS_JSON=json.dumps(procs))
        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--guard-pid", str(gpid), "--max-wait", "0"], env)
        self.assertEqual(rc, 3, so)
        self.assertEqual(res["status"], "crashed")
        self.assertFalse(res["auditable"])

    def test_await_run_missing_exit_code_and_missing_guard_record(self):
        proj = H.make_project()
        self.dirs.append(proj)
        gpid = 990401
        with open(os.path.join(self.guard_runs, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid, "child_pid": 990402, "cwd": proj,
                "started_utc": _iso_now(-20), "ended_utc": _iso_now(-1),
                "state": "exited", "exit_code": None,
            }, fh)
        env = dict(self.env, AGYCTL_PROCS_JSON="[]")
        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--guard-pid", str(gpid), "--max-wait", "0"], env)
        self.assertEqual(rc, 3, so)
        self.assertEqual(res["status"], "crashed")
        self.assertFalse(res["auditable"])

        # Missing guard record -> unknown, exit 9
        rc2, res2, so2, _ = H.run_ctl_inproc(["await-run", "--guard-pid", "990499", "--max-wait", "0"], env)
        self.assertEqual(rc2, 9, so2)
        self.assertEqual(res2["status"], "unknown")

    def test_await_run_stdout_still_growing(self):
        proj = H.make_project()
        self.dirs.append(proj)
        gpid = 990501
        out_p = os.path.join(self.runs, "grow.out")
        with open(out_p, "w", encoding="utf-8") as fh:
            fh.write("partial")
        with open(os.path.join(self.guard_runs, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid, "child_pid": 990502, "cwd": proj,
                "started_utc": _iso_now(-10), "ended_utc": _iso_now(-1),
                "state": "exited", "exit_code": 0,
            }, fh)
        H.write_record(self.runs, {
            "schema": 1, "run_id": "grow-1", "pid": gpid,
            "argv": [H.GUARD, "--print", "hi"], "cwd": proj,
            "started_at": time.time() - 10, "stdout_path": out_p,
        })
        env = dict(self.env, AGYCTL_PROCS_JSON="[]", AGYCTL_STDOUT_STABLE_SECONDS="5.0")
        rc, res, so, _ = H.run_ctl_inproc(["await-run", "--run-id", "grow-1", "--max-wait", "0.1"], env)
        self.assertEqual(rc, 3, so)
        self.assertEqual(res["status"], "running")
        self.assertTrue(res.get("stdout_growing"))

    def test_aud_o1_01_effective_env_and_no_restart_loop(self):
        H.write_installed_plugins(self.data)
        rc, _, so, _ = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, so)
        with open(os.path.join(self.data, "settings.json"), "r+", encoding="utf-8") as fh:
            s = json.load(fh)
            s["extraKnownMarketplaces"] = {
                "agent-delegation-mcp": {"source": {"source": "github", "repo": "artcar12/agent-delegation-mcp"}}
            }
            fh.seek(0)
            json.dump(s, fh, indent=2)
            fh.truncate()

        env_diff = dict(self.env, AGY_BIN=r"C:\wrong\agy.exe", AGYCTL_PROCS_JSON="[]")
        rc_doc, doc, so_doc, _ = H.run_ctl_inproc(["doctor", "--fast", "--json"], env_diff)
        self.assertEqual(rc_doc, 1, so_doc)
        self.assertFalse(doc["ok"])
        self.assertIn("env_conflicts", doc["problems"])
        self.assertEqual(doc["checks"]["session"]["AGY_BIN_source"], "settings_json")
        self.assertEqual(doc["checks"]["effective_env"]["AGY_BIN"]["source"], "settings_json")

        rc_ens, ens, so_ens, _ = H.run_ctl_inproc(["ensure"], env_diff)
        self.assertEqual(rc_ens, 0, so_ens)
        self.assertIn("env_override_parent", ens["actions"], so_ens)

        # When process env matches installed guard, doctor and ensure succeed.
        gdst = os.path.join(self.data, "bin", "agy-guard.exe")
        env_match = dict(self.env, AGY_BIN=gdst, AGYCTL_PROCS_JSON="[]")
        rc_doc2, doc2, so_doc2, _ = H.run_ctl_inproc(["doctor", "--fast", "--json"], env_match)
        self.assertEqual(rc_doc2, 0, so_doc2)
        self.assertTrue(doc2["ok"])
        rc_ens2, ens2, so_ens2, _ = H.run_ctl_inproc(["ensure"], env_match)
        self.assertEqual(rc_ens2, 0, so_ens2)
        self.assertEqual(ens2["actions"], ["none"], so_ens2)

    @H.slow
    def test_aud_o1_02_isolated_namespace_while_default_lock_held(self):
        """Isolated lock namespace succeeds even while another guard holds the default lock."""
        proj = H.make_project()
        self.dirs.append(proj)
        flag = os.path.join(proj, "release_default.flag")
        holder_script = self._make_fake_agy_script(
            "import os, time\n"
            "flag = os.path.join(os.getcwd(), 'release_default.flag')\n"
            "while not os.path.exists(flag):\n"
            "    time.sleep(0.05)\n"
        )
        fast_script = self._make_fake_agy_script("print('ok')\n")

        # Start dummy holder WITHOUT AGY_GUARD_LOCK_NAMESPACE (holds default lock)
        holder_env = H.guard_env(self.data, extra={"AGY_GUARD_TARGET_PREFIX": '"{}"'.format(holder_script)})
        holder_env.pop("AGY_GUARD_LOCK_NAMESPACE", None)
        holder_proc = subprocess.Popen(
            H.dispatch_argv("gemini-4-hydrogen-high", "hold"),
            cwd=proj, env=holder_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
        self.pids.append(holder_proc.pid)
        self.procs.append(holder_proc)
        # Wait for either guard state file (we acquired default lock) or exit 75 (default lock already held externally)
        gpath = os.path.join(self.guard_runs, "{}.json".format(holder_proc.pid))
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if os.path.isfile(gpath):
                break
            if holder_proc.poll() is not None:
                self.assertEqual(holder_proc.returncode, 75, "unexpected holder exit")
                break
            time.sleep(0.05)

        try:
            # Second default-namespace dispatch must fail with exit 75
            def_env = H.guard_env(self.data, extra={"AGY_GUARD_TARGET_PREFIX": '"{}"'.format(fast_script)})
            def_env.pop("AGY_GUARD_LOCK_NAMESPACE", None)
            rc_def = subprocess.run(
                H.dispatch_argv("gemini-4-hydrogen-high", "blocked"),
                cwd=proj, env=def_env, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
            ).returncode
            self.assertEqual(rc_def, 75)

            # Isolated namespace dispatch must succeed with exit 0!
            iso_env = H.guard_env(self.data, extra={
                "AGY_GUARD_TARGET_PREFIX": '"{}"'.format(fast_script),
                "AGY_GUARD_LOCK_NAMESPACE": "isolated-o2a-test",
            })
            rc_iso = subprocess.run(
                H.dispatch_argv("gemini-4-hydrogen-high", "iso"),
                cwd=proj, env=iso_env, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
            ).returncode
            self.assertEqual(rc_iso, 0)
        finally:
            with open(flag, "w", encoding="utf-8") as fh:
                fh.write("go\n")
            holder_proc.wait(timeout=60)

    def test_aud_o1_03_no_pycache_written_by_agyctl(self):
        pycache = os.path.join(H.PLUGIN_ROOT, "tools", "__pycache__")
        if os.path.isdir(pycache):
            shutil.rmtree(pycache, ignore_errors=True)
        p = subprocess.run(
            [sys.executable, H.AGYCTL, "paths", "--data-dir", self.data],
            env=self.env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(pycache), "agyctl must not write __pycache__ into plugin dir")

    def test_token_accounting_excludes_thinking_real_record(self):
        """Enforce total_tokens = input_tokens + output_tokens; thinking_tokens separate (real record)."""
        proj = H.make_project()
        self.dirs.append(proj)
        rc, _, so, _ = H.run_ctl_inproc(["init-project", proj], self.env)
        self.assertEqual(rc, 0, so)
        rc, _, so, _ = H.run_ctl_inproc(["state", proj, "--iteration", "1", "--status", "running"], self.env)
        self.assertEqual(rc, 0, so)

        out_p = os.path.join(self.runs, "tok-real.out")
        with open(out_p, "w", encoding="utf-8") as fh:
            json.dump({
                "status": "SUCCESS",
                "response": "ok",
                "usage": {
                    "input_tokens": 162473,
                    "output_tokens": 21627,
                    "thinking_tokens": 12656,
                    "total_tokens": 196756,  # erroneously includes thinking; agyctl must fix to 184100
                },
            }, fh)
        H.write_record(self.runs, {
            "schema": 1, "run_id": "tok-real", "pid": 12345,
            "cwd": proj, "stdout_path": out_p, "exit_code": 0,
        })
        rc, rr, so, _ = H.run_ctl_inproc(["run-result", "--from-run", "tok-real", "--project-dir", proj], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(rr["usage"]["input_tokens"], 162473)
        self.assertEqual(rr["usage"]["output_tokens"], 21627)
        self.assertEqual(rr["usage"]["thinking_tokens"], 12656)
        self.assertEqual(rr["usage"]["total_tokens"], 196756)
        self.assertEqual(rr["usage"]["computed_total"], 184100)
        self.assertTrue(rr["usage"]["total_mismatch"])


if __name__ == "__main__":
    unittest.main()
