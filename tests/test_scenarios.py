"""SIMULATED level (a): guard + mock_agy + agyctl driven directly, one test per scenario.

No real agy, no Claude. Process termination is asserted with tasklist.
"""

import datetime
import json
import os
import subprocess
import time
import unittest

import helpers as H

FIX_CALC = "def add(a, b):\n    return a + b\n"
BUG_CALC = "def add(a, b):\n    return a - b\n"
REPORT = "# Iteration report\n\nChanged calc.py. Ran tests.\n"


@H.slow
class SimulatedScenarioTests(unittest.TestCase):
    """SIMULATED: scenarios success/failure/correction/quota/invalid-model/timeout/cancel/interrupted/malformed."""

    def setUp(self):
        self.data = H.new_dir("data")
        self.env = H.ctl_env(self.data, extra={"AGYCTL_PROCS_JSON": "[]"})
        self.cleanup_pids = []
        self.projects = []

    def tearDown(self):
        for pid in self.cleanup_pids:
            H.kill_tree(pid)
        for p in self.projects + [self.data]:
            H.rmtree(p)

    def project(self, scenario):
        p = H.make_project(scenario)
        self.projects.append(p)
        rc, d, so, se = H.run_ctl_inproc(["init-project", p], self.env)
        self.assertEqual(rc, 0, so + se)
        H.run_ctl_inproc(["state", p, "--req", "R1", "--text", "add() returns the sum", "--budget", "3"], self.env)
        return p

    def dispatch(self, project, run_id, timeout=180, extra_env=None, model="gemini-4-hydrogen-high", iteration=1):
        rc, d, so, se = H.run_ctl_inproc(["brief", project, "--iteration", str(iteration), "--req", "R1", "--set-iteration"],
                                  self.env)
        self.assertEqual(rc, 0, so + se)
        p, rec = H.start_dispatch(project, self.data, run_id, model=model, prompt=d["brief"], extra_env=extra_env)
        self.cleanup_pids.append(p.pid)
        rc = p.wait(timeout=timeout)
        H.finish_record(self.data, rec, rc)
        return rc, rec

    # 1 ---------------------------------------------------------------------
    def test_success(self):
        p = self.project({"runs": [[{"write": "calc.py", "content": FIX_CALC}, {"report": REPORT},
                                    {"git_commit": "Iteration 1: add"}]]})
        rc, rec = self.dispatch(p, "run-success")
        self.assertEqual(rc, 0)
        log = H.read_mock_log(p)
        self.assertEqual(log[0]["guard_active"], "1")
        self.assertNotIn("ANTHROPIC_API_KEY", log[0]["env_keys"])
        rc, d, so, _ = H.run_ctl_inproc(["test", p], self.env)
        self.assertEqual(rc, 0, so)
        rc, d, so, _ = H.run_ctl_inproc(["progress", p], self.env)
        self.assertEqual((rc, d["result"]), (0, "progress"), so)
        rc, d, so, _ = H.run_ctl_inproc(["audit-pack", p, "--since", "HEAD~1"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["alerts"], [], so)
        self.assertTrue(any("calc.py" in l for l in d["changed_files"]))
        rc, d, so, _ = H.run_ctl_inproc(["verify", p, "--req", "R1", "--evidence", "test_calc passed (exit 0), diff read"],
                                 self.env)
        self.assertEqual(rc, 0, so)
        rc, _, text, _ = H.run_ctl_inproc(["summary", p], self.env)
        self.assertEqual(rc, 0)
        self.assertIn("State integrity: OK", text)
        self.assertLess(len(text.splitlines()), 60)

    # 2 ---------------------------------------------------------------------
    def test_failure_exit_code_and_no_progress(self):
        p = self.project({"runs": [[{"stderr": "mock: compile error"}, {"exit": 1}]]})
        H.run_ctl_inproc(["progress", p], self.env)
        rc, rec = self.dispatch(p, "run-failure")
        self.assertEqual(rc, 1)
        with open(rec["stderr_path"], encoding="utf-8") as fh:
            self.assertIn("compile error", fh.read())
        rc, d, so, _ = H.run_ctl_inproc(["progress", p], self.env)
        self.assertEqual(rc, 5, so)
        self.assertEqual(d["result"], "no_progress")
        rc, d, so, _ = H.run_ctl_inproc(["state", p], self.env)
        self.assertEqual(d["status"], "stopped")
        self.assertTrue(d["stop_reason"].startswith("no_progress"))

    # 3 ---------------------------------------------------------------------
    def test_incorrect_then_correction(self):
        p = self.project({"runs": [
            [{"write": "calc.py", "content": BUG_CALC}, {"report": REPORT}, {"git_commit": "Iteration 1: add"}],
            [{"write": "calc.py", "content": FIX_CALC}, {"report": REPORT}, {"git_commit": "Iteration 2: fix add"}]]})
        self.dispatch(p, "run-c1", iteration=1)
        rc, d, so, _ = H.run_ctl_inproc(["test", p], self.env)
        self.assertEqual(rc, 1, so)
        self.assertFalse(d["ok"])
        H.run_ctl_inproc(["finding", p, "--id", "F1", "--req", "R1", "--text", "add subtracts"], self.env)
        rc, d, so, _ = H.run_ctl_inproc(["verify", p, "--req", "R1", "--evidence", "claimed fixed by developer"], self.env)
        self.assertEqual(rc, 7, "verify must refuse while a finding is open")
        rc, d, so, _ = H.run_ctl_inproc(["brief", p, "--iteration", "2", "--req", "R1"], self.env)
        self.assertIn("F1", d["brief"])
        self.dispatch(p, "run-c2", iteration=2)
        rc, d, so, _ = H.run_ctl_inproc(["test", p], self.env)
        self.assertEqual(rc, 0, so)
        H.run_ctl_inproc(["finding", p, "--id", "F1", "--close"], self.env)
        rc, d, so, _ = H.run_ctl_inproc(["verify", p, "--req", "R1", "--evidence", "test_calc passes after iteration 2"],
                                 self.env)
        self.assertEqual(rc, 0, so)

    # 4 ---------------------------------------------------------------------
    def test_quota_exhaustion_blocks_and_auto_unblocks(self):
        p = self.project({"runs": [[{"quota_429": True}]]})
        rc, rec = self.dispatch(p, "run-quota")
        self.assertEqual(rc, 3)
        rc, d, so, _ = H.run_ctl_inproc(["quota-record", "--from-run", "run-quota"], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d["event"], "quota_exhausted")
        self.assertEqual(d["pool"], "Gemini Models")
        reset = datetime.datetime.fromisoformat(d["reset_utc"].replace("Z", "+00:00"))
        ended = datetime.datetime.fromtimestamp(rec["ended_at"], datetime.timezone.utc)
        self.assertAlmostEqual((reset - ended).total_seconds(), 166 * 3600 + 50 * 60 + 12, delta=2)
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-low"], self.env)
        self.assertEqual(rc, 8, so)
        self.assertTrue(d["blocked"])
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "complex"], dict(self.env, AGYCTL_ALLOW_POOLS="Gemini Models"))
        self.assertEqual(rc, 6, "AGYCTL_ALLOW_POOLS=Gemini Models prevents fallback into another pool")
        rc, d, so, _ = H.run_ctl_inproc(["models", "--tier", "complex"], self.env)
        self.assertEqual(rc, 0, "without AGYCTL_ALLOW_POOLS, eligible models in other pools are available")
        self.assertEqual(d["picked"], "claude-opus-5-5-high")
        rc, d, so, _ = H.run_ctl_inproc(["state", p], self.env)
        self.assertEqual(d["requirements"], {"R1": "OPEN"}, "state preserved")
        _, _, text, _ = H.run_ctl_inproc(["summary", p], self.env)
        self.assertIn("Gemini Models blocked until", text)
        qp = os.path.join(self.data, "quota.json")
        with open(qp, encoding="utf-8") as fh:
            q = json.load(fh)
        q["pools"]["Gemini Models"]["reset_utc"] = "2000-01-01T00:00:00Z"
        with open(qp, "w", encoding="utf-8") as fh:
            json.dump(q, fh)
        rc, d, so, _ = H.run_ctl_inproc(["quota-gate", "--model", "gemini-4-hydrogen-low"], self.env)
        self.assertEqual(rc, 0, so)
        with open(qp, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["history"][-1]["event"], "auto_unblocked")

    # 5 ---------------------------------------------------------------------
    def test_invalid_model_fallback(self):
        p = self.project({"models": "renamed", "runs": [[{"write": "calc.py", "content": FIX_CALC}]]})
        rc, rec = self.dispatch(p, "run-badmodel", model="gemini-4-hydrogen-high")
        self.assertEqual(rc, 1)
        rc, d, so, _ = H.run_ctl_inproc(["quota-record", "--from-run", "run-badmodel"], self.env)
        self.assertEqual(d["event"], "invalid_model", so)
        self.assertEqual(d["model"], "gemini-4-hydrogen-high")
        self.assertEqual(d["next_model"], "gemini-5-helium-medium")
        self.assertNotIn("xhigh", d["next_model"])
        rc, rec = self.dispatch(p, "run-goodmodel", model=d["next_model"])
        self.assertEqual(rc, 0)
        with open(os.path.join(p, "calc.py")) as fh:
            self.assertEqual(fh.read(), FIX_CALC)

    # 6 ---------------------------------------------------------------------
    def test_hang_timeout_kills_tree(self):
        p = self.project({"runs": [[{"sleep": 120}]]})
        t0 = time.monotonic()
        rc, rec = self.dispatch(p, "run-hang", extra_env={"AGY_GUARD_MAX_SECONDS": "4"}, timeout=120)
        self.assertEqual(rc, 124)
        self.assertLess(time.monotonic() - t0, 120)
        e = H.wait_for_child(p, 1)
        self.assertIsNotNone(e)
        self.cleanup_pids += [e["child_pid"], e["grandchild_pid"]]
        self.assertTrue(H.wait_dead([e["child_pid"], e["grandchild_pid"]]), "tasklist still shows the tree")

    # 7 ---------------------------------------------------------------------
    def test_hang_cancel_kills_tree(self):
        p = self.project({"runs": [[{"sleep": 120}]]})
        H.run_ctl_inproc(["brief", p, "--iteration", "1", "--req", "R1"], self.env)
        proc, rec = H.start_dispatch(p, self.data, "run-cancel")
        self.cleanup_pids.append(proc.pid)
        e = H.wait_for_child(p)
        self.assertIsNotNone(e, "mock did not start")
        self.cleanup_pids += [e["child_pid"], e["grandchild_pid"]]
        procs_path = os.path.join(self.data, "procs-live.json")
        with open(procs_path, "w", encoding="utf-8") as fh:
            json.dump([{"pid": proc.pid, "ppid": os.getpid(), "name": "agy-guard.exe",
                        "command_line": "agy-guard.exe --print do-it"}], fh)
        rc, d, so, _ = H.run_ctl_inproc(["preflight"], dict(self.env, AGYCTL_PROCS_JSON=procs_path))
        self.assertEqual(rc, 3, "preflight must see the live guard")
        real_proc_env = dict(self.env)
        real_proc_env.pop("AGYCTL_PROCS_JSON", None)
        rc, d, so, se = H.run_ctl(["cancel", "run-cancel"], real_proc_env, timeout=180)
        self.assertEqual(rc, 0, so + se)
        self.assertEqual(d["status"], "killed")
        proc.wait(timeout=60)
        self.assertTrue(H.wait_dead([proc.pid, e["child_pid"], e["grandchild_pid"]]))
        H.finish_record(self.data, rec, proc.returncode)
        rc, d, so, _ = H.run_ctl(["status", "run-cancel"], real_proc_env, timeout=180)
        self.assertFalse(d["real_alive"])

    # 8 ---------------------------------------------------------------------
    def test_interrupted_crash_and_guard_kill(self):
        p = self.project({"runs": [
            [{"write": "calc.py", "content": FIX_CALC}, {"write": "half_done.py", "content": "x = 1\n"},
             {"crash": True}],
            [{"sleep": 120}]]})
        rc, rec = self.dispatch(p, "run-crash")
        self.assertEqual(rc, 3)
        rc, d, so, _ = H.run_ctl_inproc(["audit-pack", p, "--since", "HEAD"], self.env)
        self.assertTrue(any("half_done.py" in l for l in d["uncommitted"]), so)
        self.assertIn("REPORT_MISSING", d["alerts"])
        # session interrupted mid-run: only the guard is killed (no /T); the Job Object takes the tree down
        proc, rec2 = H.start_dispatch(p, self.data, "run-interrupted")
        self.cleanup_pids.append(proc.pid)
        e = H.wait_for_child(p)
        self.cleanup_pids += [e["child_pid"], e["grandchild_pid"]]
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/F"], capture_output=True, check=False)
        proc.wait(timeout=60)
        self.assertTrue(H.wait_dead([e["child_pid"], e["grandchild_pid"]]))
        procs_empty = os.path.join(self.data, "procs-empty.json")
        with open(procs_empty, "w", encoding="utf-8") as fh:
            json.dump([], fh)
        rc, d, so, _ = H.run_ctl_inproc(["preflight"], dict(self.env, AGYCTL_PROCS_JSON=procs_empty))
        self.assertEqual(rc, 0, so)
        rc, _, text, _ = H.run_ctl_inproc(["summary", p], self.env)
        self.assertIn("R1 [OPEN]", text)

    # 9 ---------------------------------------------------------------------
    def test_malformed_report_flagged(self):
        p = self.project({"runs": [[{"write": "calc.py", "content": FIX_CALC}, {"malformed_report": True},
                                    {"git_commit": "Iteration 1"}]]})
        self.dispatch(p, "run-malformed")
        rc, d, so, _ = H.run_ctl_inproc(["audit-pack", p, "--since", "HEAD~1"], self.env)
        self.assertTrue(d["report"]["exists"])
        self.assertIn("REPORT_MALFORMED", d["alerts"], so)

    # loop + duplicate ---------------------------------------------------------
    def test_loop_detected_on_third_reopen(self):
        p = self.project({"runs": [[]]})
        H.run_ctl_inproc(["finding", p, "--id", "F9", "--req", "R1", "--text", "still broken"], self.env)
        codes = []
        for _ in range(3):
            H.run_ctl_inproc(["finding", p, "--id", "F9", "--close"], self.env)
            rc, d, so, _ = H.run_ctl_inproc(["finding", p, "--id", "F9", "--reopen"], self.env)
            codes.append(rc)
        self.assertEqual(codes, [0, 0, 5])
        self.assertEqual(d["result"], "loop_detected")
        rc, d, so, _ = H.run_ctl_inproc(["state", p], self.env)
        self.assertEqual(d["stop_reason"], "loop_detected:F9")

    def test_duplicate_dispatch_same_workspace_refused(self):
        p = self.project({"runs": [[{"sleep": 180}]]})
        proc, rec = H.start_dispatch(p, self.data, "run-dup1")
        self.cleanup_pids.append(proc.pid)
        e = H.wait_for_child(p, timeout=90)
        self.assertIsNotNone(e, "first dispatch child did not start within timeout")
        self.cleanup_pids += [e["child_pid"], e["grandchild_pid"]]
        self.assertIsNone(proc.poll(), "first dispatch exited before duplicate check")
        proc2, rec2 = H.start_dispatch(p, self.data, "run-dup2")
        self.cleanup_pids.append(proc2.pid)
        self.assertEqual(proc2.wait(timeout=90), 75)
        with open(rec2["stderr_path"], encoding="utf-8") as fh:
            self.assertIn("already running", fh.read())


if __name__ == "__main__":
    unittest.main()
