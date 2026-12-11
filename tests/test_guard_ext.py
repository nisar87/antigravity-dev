"""SIMULATED: guard milestone-1 features (per-workspace mutex, parallel semaphore, inherit-mode marker,
target prefix) using mock_agy.py. No real agy."""

import json
import os
import subprocess
import sys
import unittest

import helpers as H

sys.path.insert(0, os.path.join(H.PLUGIN_ROOT, "tools"))
import agyctl  # noqa: E402


@H.slow
class SimulatedGuardExtTests(unittest.TestCase):
    """SIMULATED: agy-guard.exe + mock_agy.py."""

    def setUp(self):
        self.data = H.new_dir("gdata")
        self.dirs = [self.data]
        self.pids = []
        self.procs = []

    def tearDown(self):
        for pid in self.pids:
            H.kill_tree(pid)
        for p in self.procs:
            try:
                p.wait(timeout=60)
            except Exception:
                pass
        for d in self.dirs:
            H.rmtree(d)

    def proj(self, scenario):
        p = H.make_project(scenario)
        self.dirs.append(p)
        return p

    def start(self, project, run_id, extra=None):
        proc, rec = H.start_dispatch(project, self.data, run_id, extra_env=extra)
        self.pids.append(proc.pid)
        self.procs.append(proc)
        return proc, rec

    def test_target_prefix_and_args(self):
        p = self.proj({"runs": [[{"stdout": "hello"}]]})
        proc, rec = self.start(p, "pfx")
        self.assertEqual(proc.wait(timeout=90), 0)
        log = H.read_mock_log(p)
        self.assertEqual(log[0]["model"], "gemini-4-hydrogen-high")
        self.assertEqual(log[0]["prompt_preview"], "do it")

    def test_inherit_mode_sets_guard_active(self):
        p = self.proj({"runs": [[]]})
        proc, rec = self.start(p, "inh", {"AGY_GUARD_ENV_MODE": "inherit", "FAKE_SECRET_X": "1"})
        self.assertEqual(proc.wait(timeout=90), 0)
        e = H.read_mock_log(p)[0]
        self.assertEqual(e["guard_active"], "1")
        self.assertIn("FAKE_SECRET_X", e["env_keys"])

    def test_scrub_mode_drops_secrets(self):
        p = self.proj({"runs": [[]]})
        proc, rec = self.start(p, "scr", {"FAKE_SECRET_X": "1", "ANTHROPIC_API_KEY": "dummy"})
        self.assertEqual(proc.wait(timeout=90), 0)
        e = H.read_mock_log(p)[0]
        self.assertNotIn("FAKE_SECRET_X", e["env_keys"])
        self.assertNotIn("ANTHROPIC_API_KEY", e["env_keys"])

    def test_parallel_default_one_across_workspaces(self):
        a = self.proj({"runs": [[{"sleep": 60}]]})
        b = self.proj({"runs": [[]]})
        pa, _ = self.start(a, "pa")
        e = H.wait_for_child(a)
        self.pids += [e["child_pid"], e["grandchild_pid"]]
        pb, rb = self.start(b, "pb")
        self.assertEqual(pb.wait(timeout=90), 75)
        with open(rb["stderr_path"], encoding="utf-8") as fh:
            self.assertIn("parallel limit reached", fh.read())

    def test_parallel_two_allows_second_workspace_not_same(self):
        extra = {"AGY_GUARD_MAX_PARALLEL": "2"}
        a = self.proj({"runs": [[{"sleep": 60}]]})
        b = self.proj({"runs": [[{"stdout": "b ran"}]]})
        pa, _ = self.start(a, "pa2", extra)
        e = H.wait_for_child(a)
        self.pids += [e["child_pid"], e["grandchild_pid"]]
        pb, _ = self.start(b, "pb2", extra)
        self.assertEqual(pb.wait(timeout=90), 0, "different workspace must run with MAX_PARALLEL=2")
        pa2, ra2 = self.start(a, "pa3", extra)
        self.assertEqual(pa2.wait(timeout=90), 75, "same workspace is always exclusive")

    def test_parallel_clamped_to_four(self):
        extra = {"AGY_GUARD_MAX_PARALLEL": "99"}
        projs = [self.proj({"runs": [[{"sleep": 60}]]}) for _ in range(5)]
        started = []
        for i, p in enumerate(projs[:4]):
            pr, _ = self.start(p, "c{}".format(i), extra)
            e = H.wait_for_child(p)
            self.assertIsNotNone(e, "dispatch {} did not start".format(i))
            self.pids += [e["child_pid"], e["grandchild_pid"]]
            started.append(pr)
        p5, r5 = self.start(projs[4], "c5", extra)
        self.assertEqual(p5.wait(timeout=90), 75)

    def test_workspace_key_matches_agyctl(self):
        p = self.proj({"runs": [[{"sleep": 30}]]})
        proc, _ = self.start(p, "key")
        e = H.wait_for_child(p)
        self.pids += [e["child_pid"], e["grandchild_pid"]]
        ns = (os.environ.get("AGY_GUARD_LOCK_NAMESPACE") or H.TEST_LOCK_NAMESPACE).strip().replace("\\", "_").replace("/", "_")
        name = ("Local\\" + ns + "-AgyGuard-" if ns else "Local\\AgyGuard-") + agyctl.workspace_key(p)
        # A second process opening the same named mutex must see it held: probe via a tiny PowerShell check.
        ps = ("$m=[System.Threading.Mutex]::OpenExisting($env:MN); "
              "if($m.WaitOne(0)){$m.ReleaseMutex(); 'free'} else {'held'}")
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], env=dict(os.environ, MN=name),
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.stdout.strip(), "held", r.stderr)


if __name__ == "__main__":
    unittest.main()
