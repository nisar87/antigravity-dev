import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "plugins", "antigravity-dev", "tools"))
import agyctl
import helpers as H
import test_guard


REPO_ROOT = test_guard.REPO_ROOT
AGYCTL_PY = os.path.join(test_guard.PLUGIN_ROOT, "tools", "agyctl.py")
GUARD_EXE = test_guard.GUARD_EXE
FAKE_AGY = test_guard.FAKE_AGY
TEST_STATE_ROOT = test_guard.TEST_STATE_ROOT
TEST_STATE_DIR = test_guard.TEST_STATE_DIR
TEST_RUNS_DIR = os.path.join(TEST_STATE_ROOT, "mcp-runs")


def collect_descendant_pids(node):
    pids = [node["pid"]]
    for child in node.get("descendants", []):
        pids.extend(collect_descendant_pids(child))
    return pids


@H.slow
class TestAgyCtl(unittest.TestCase):
    """SIMULATED: agyctl process control against guard + fake_agy (no real agy)."""
    @classmethod
    def setUpClass(cls):
        test_guard.TestAgyGuard.setUpClass()
        os.makedirs(TEST_RUNS_DIR, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        if os.path.isdir(TEST_STATE_ROOT):
            shutil.rmtree(TEST_STATE_ROOT, ignore_errors=True)

    def setUp(self):
        self.procs = []
        self.pids_to_cleanup = []
        os.makedirs(TEST_RUNS_DIR, exist_ok=True)
        for name in os.listdir(TEST_RUNS_DIR):
            os.remove(os.path.join(TEST_RUNS_DIR, name))

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                test_guard.kill_pid_tree(p.pid)
                try:
                    p.wait(timeout=5)
                except Exception:
                    pass
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        for pid in self.pids_to_cleanup:
            test_guard.kill_pid_tree(pid)

    def run_ctl(self, args):
        env = H.clean_env({
            "AGYCTL_TEST": "1",
            "AGYCTL_RUNS_DIR": TEST_RUNS_DIR,
            "AGYCTL_FAKE_REG_JSON": json.dumps({"hkcu": {}, "hklm": {}}),
        })
        return subprocess.run(
            [sys.executable, AGYCTL_PY] + args,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def start_guard_sleep(self, seconds=60):
        env = H.clean_env({
            "AGY_GUARD_REAL_AGY": sys.executable,
            "AGY_GUARD_STATE_DIR": TEST_STATE_DIR,
            "AGY_GUARD_LOCK_NAMESPACE": H.TEST_LOCK_NAMESPACE,
        })
        p = subprocess.Popen(
            [GUARD_EXE, FAKE_AGY, "sleep", str(seconds)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.procs.append(p)
        line = p.stdout.readline()
        self.assertTrue(line, "fake child did not output pid JSON")
        info = json.loads(line)
        self.pids_to_cleanup.extend([info["child_pid"], info["grandchild_pid"]])
        return p, info

    def write_run_record(self, run_id, payload):
        path = os.path.join(TEST_RUNS_DIR, f"{run_id}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        return path

    def test_lock_commands_implemented_nothing_to_lock(self):
        # Formerly stubs (iteration 11). An empty dir has nothing to lock: exit 2, no ACL change.
        empty = os.path.join(TEST_STATE_ROOT, "empty-project")
        os.makedirs(empty, exist_ok=True)
        res = self.run_ctl(["lock-config", empty])
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("nothing to lock", json.loads(res.stdout)["error"])
        res = self.run_ctl(["unlock-config", "--dry-run", empty])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["elevated_commands"], [])

    def test_procs_lists_guard_and_descendants(self):
        p, info = self.start_guard_sleep(60)
        res = self.run_ctl(["procs"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        guards = {g["pid"]: g for g in data["agy_guards"]}
        self.assertIn(p.pid, guards)
        desc_pids = collect_descendant_pids(guards[p.pid])
        self.assertIn(info["child_pid"], desc_pids)
        self.assertIn(info["grandchild_pid"], desc_pids)

    def test_status_mismatch_and_ok(self):
        p, _info = self.start_guard_sleep(60)

        self.write_run_record(
            "run-dead-mismatch",
            {"run_id": "run-dead-mismatch", "state": "running", "pid": 99999999},
        )
        r1 = self.run_ctl(["status", "run-dead-mismatch"])
        self.assertEqual(r1.returncode, 0, r1.stderr)
        d1 = json.loads(r1.stdout)
        self.assertFalse(d1["pid_alive"])
        self.assertTrue(d1["mismatch"])
        self.assertEqual(d1["status"], "MISMATCH")

        self.write_run_record(
            "run-alive-mismatch",
            {"run_id": "run-alive-mismatch", "state": "killed", "pid": p.pid},
        )
        r2 = self.run_ctl(["status", "run-alive-mismatch"])
        self.assertEqual(r2.returncode, 0, r2.stderr)
        d2 = json.loads(r2.stdout)
        self.assertTrue(d2["pid_alive"])
        self.assertTrue(d2["descendants_alive"])
        self.assertTrue(d2["mismatch"])
        self.assertEqual(d2["status"], "MISMATCH")

        self.write_run_record(
            "run-ok",
            {"run_id": "run-ok", "state": "running", "pid": p.pid},
        )
        r3 = self.run_ctl(["status", "run-ok"])
        self.assertEqual(r3.returncode, 0, r3.stderr)
        d3 = json.loads(r3.stdout)
        self.assertTrue(d3["pid_alive"])
        self.assertFalse(d3["mismatch"])
        self.assertEqual(d3["status"], "OK")

    def test_cancel_and_reap_safety(self):
        p_cancel, info_cancel = self.start_guard_sleep(60)
        self.write_run_record(
            "run-to-cancel",
            {"run_id": "run-to-cancel", "state": "running", "pid": p_cancel.pid},
        )
        rc_cancel = self.run_ctl(["cancel", "run-to-cancel"])
        self.assertEqual(rc_cancel.returncode, 0, rc_cancel.stdout + rc_cancel.stderr)
        d_cancel = json.loads(rc_cancel.stdout)
        self.assertTrue(d_cancel["ok"])
        self.assertFalse(test_guard.is_pid_alive(p_cancel.pid))
        self.assertFalse(test_guard.is_pid_alive(info_cancel["child_pid"]))
        self.assertFalse(test_guard.is_pid_alive(info_cancel["grandchild_pid"]))

        p_reap, info_reap = self.start_guard_sleep(60)
        self.write_run_record(
            "run-to-reap",
            {"run_id": "run-to-reap", "state": "killed", "pid": p_reap.pid},
        )
        rc_reap = self.run_ctl(["reap"])
        self.assertEqual(rc_reap.returncode, 0, rc_reap.stdout + rc_reap.stderr)
        d_reap = json.loads(rc_reap.stdout)
        self.assertTrue(d_reap["ok"])
        self.assertEqual(len(d_reap["killed"]), 1)
        self.assertEqual(d_reap["killed"][0]["run_id"], "run-to-reap")
        self.assertFalse(test_guard.is_pid_alive(p_reap.pid))
        self.assertFalse(test_guard.is_pid_alive(info_reap["child_pid"]))
        self.assertFalse(test_guard.is_pid_alive(info_reap["grandchild_pid"]))

    def test_refuses_to_kill_unrelated_process(self):
        fake_procs = [
            {
                "pid": 100,
                "ppid": 4,
                "name": "explorer.exe",
                "command_line": "C:\\Windows\\explorer.exe",
                "creation_date": "2026-12-10T00:00:00Z",
                "creation_ts": 1000.0,
            },
            {
                "pid": 200,
                "ppid": 100,
                "name": "notepad.exe",
                "command_line": "notepad.exe",
                "creation_date": "2026-12-10T00:01:00Z",
                "creation_ts": 1060.0,
            },
        ]
        self.write_run_record(
            "run-unrelated",
            {"run_id": "run-unrelated", "state": "finished", "pid": 200},
        )
        with mock.patch.dict(os.environ, {"AGYCTL_TEST": "1", "AGYCTL_RUNS_DIR": TEST_RUNS_DIR}):
            with mock.patch.object(agyctl, "list_processes", return_value=fake_procs):
                with mock.patch.object(agyctl, "taskkill_tree") as m_kill:
                    buf1 = io.StringIO()
                    with mock.patch("sys.stdout", buf1):
                        rc_reap = agyctl.cmd_reap(None)
                    self.assertEqual(rc_reap, 0)
                    m_kill.assert_not_called()
                    reap_data = json.loads(buf1.getvalue())
                    self.assertEqual(len(reap_data["skipped"]), 1)
                    self.assertEqual(reap_data["skipped"][0]["run_id"], "run-unrelated")

                    ns = mock.Mock(run_id="run-unrelated", all_plugin_runs=False)
                    buf2 = io.StringIO()
                    with mock.patch("sys.stdout", buf2):
                        rc_cancel = agyctl.cmd_cancel(ns)
                    self.assertEqual(rc_cancel, 4)
                    m_kill.assert_not_called()
                    cancel_data = json.loads(buf2.getvalue())
                    self.assertEqual(cancel_data["status"], "refused")


if __name__ == "__main__":
    unittest.main()
