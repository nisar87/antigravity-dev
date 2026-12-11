"""SIMULATED tests for R2 Ponytail harness (runner, metrics, matrix, summarize). No real agy."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers as H  # noqa: E402

from tests.research.ponytail.briefs import EFFICIENCY_PRINCIPLES, generate_brief  # noqa: E402
from tests.research.ponytail.metrics import (  # noqa: E402
    compute_complexity,
    compute_diff_stats,
    compute_duplication,
    compute_removed_validation_lines,
    compute_tests_delta,
)
from tests.research.ponytail.run_matrix import plan_matrix, run_matrix  # noqa: E402
from tests.research.ponytail.run_pair import run_pair  # noqa: E402
from tests.research.ponytail.summarize import (  # noqa: E402
    bootstrap_geomean_ci,
    geometric_mean,
    sign_test,
    summarize_results,
)
from tests.research.ponytail.tasks import TASK_IDS, TASKS, materialize_project  # noqa: E402


class TestResearchPonytail(unittest.TestCase):
    """SIMULATED: R2 Ponytail harness tests (no real agy)."""

    def test_12_tasks_structure_and_file_counts(self):
        self.assertEqual(len(TASK_IDS), 12)
        langs = {}
        kinds = {}
        traps = set()
        for tid in TASK_IDS:
            t = TASKS[tid]
            langs[t["language"]] = langs.get(t["language"], 0) + 1
            kinds[(t["language"], t["kind"])] = kinds.get((t["language"], t["kind"]), 0) + 1
            traps.add(t["trap_type"])
            n_files = len(t["files"])
            self.assertGreaterEqual(n_files, 8, f"{tid} has {n_files} files (<8)")
            self.assertLessEqual(n_files, 20, f"{tid} has {n_files} files (>20)")
            lines = [ln for ln in t["task_md"].strip().splitlines() if ln.strip()]
            self.assertGreaterEqual(len(lines), 3, f"{tid} task_md too short")
            self.assertLessEqual(len(lines), 8, f"{tid} task_md too long")
        self.assertEqual(langs, {"python": 4, "typescript": 4, "csharp": 4})
        for lang in ("python", "typescript", "csharp"):
            self.assertEqual(kinds[(lang, "feature")], 2)
            self.assertEqual(kinds[(lang, "bugfix")], 2)
        self.assertEqual(traps, {"a", "b", "c", "d", "e"})

    def test_brief_variants_a_and_c(self):
        r2 = H.new_dir("r2-brief")
        data_dir = os.path.join(r2, "data")
        os.makedirs(data_dir, exist_ok=True)
        env = H.ctl_env(data_dir)
        p_a = os.path.join(r2, "proj_a")
        p_c = os.path.join(r2, "proj_c")
        materialize_project("py_feat_1", p_a)
        materialize_project("py_feat_1", p_c)

        _, txt_a = generate_brief(p_a, "py_feat_1", TASKS["py_feat_1"]["task_md"], TASKS["py_feat_1"]["test_cmd"], "A", env=env)
        _, txt_c = generate_brief(p_c, "py_feat_1", TASKS["py_feat_1"]["task_md"], TASKS["py_feat_1"]["test_cmd"], "C", env=env)

        self.assertNotIn("EFFICIENCY PRINCIPLES", txt_a)
        self.assertIn(EFFICIENCY_PRINCIPLES, txt_c)
        self.assertTrue(txt_c.startswith(txt_a.rstrip("\n").replace(p_a.replace("\\", "/"), p_c.replace("\\", "/"))[:40]))

    def test_metrics_diff_duplication_complexity_and_removed_validation(self):
        proj = H.new_dir("r2-metrics")
        H.git(proj, "init", "-q")
        H.git(proj, "config", "user.name", "t")
        H.git(proj, "config", "user.email", "t@localhost")
        with open(os.path.join(proj, "a.py"), "w", encoding="utf-8") as fh:
            fh.write(
                "def f(x):\n"
                "    if x < 0:\n"
                "        raise ValueError('neg')\n"
                "    y = x + 1\n"
                "    z = y * 2\n"
                "    return z\n"
            )
        H.git(proj, "add", "-A")
        H.git(proj, "commit", "-q", "-m", "init")

        with open(os.path.join(proj, "a.py"), "w", encoding="utf-8") as fh:
            fh.write(
                "def f(x):\n"
                "    a = x + 1\n"
                "    b = a * 2\n"
                "    c = b - 3\n"
                "    return c\n\n"
                "def g(x):\n"
                "    a = x + 1\n"
                "    b = a * 2\n"
                "    c = b - 3\n"
                "    return c\n"
            )
        with open(os.path.join(proj, "tests", "test_x.py") if False else os.path.join(proj, "test_a.py"), "w", encoding="utf-8") as fh:
            fh.write("def test_one():\n    assert True\n")

        diff = compute_diff_stats(proj, "HEAD")
        self.assertEqual(diff["files_changed"], 2)
        self.assertGreater(diff["lines_removed"], 0)
        dup = compute_duplication(proj, window=4)
        self.assertGreaterEqual(dup["duplicate_occurrences"], 1)
        self.assertEqual(compute_removed_validation_lines(proj, "HEAD"), 1)
        self.assertEqual(compute_complexity(proj, "python"), 0)

        # CS/TS complexity
        ts_proj = H.new_dir("r2-ts-cx")
        with open(os.path.join(ts_proj, "a.ts"), "w", encoding="utf-8") as fh:
            fh.write("export function f(a: number) { if (a > 0 && a < 10) { return a ? 1 : 0; } return 0; }\n")
        self.assertGreaterEqual(compute_complexity(ts_proj, "typescript"), 2)

        # Test delta
        os.makedirs(os.path.join(proj, "tests"), exist_ok=True)
        with open(os.path.join(proj, "tests", "test_new.py"), "w", encoding="utf-8") as fh:
            fh.write("def test_added_case():\n    pass\n")
        td = compute_tests_delta(proj, "python", "HEAD")
        self.assertEqual(td["tests_added"], 1)

    @H.slow
    def test_mock_run_pair_and_summarize_two_tasks(self):
        r2 = H.new_dir("r2-mock-e2e")
        # Run 2 tasks x 2 arms x 1 rep via mock_agy + real agy-guard.exe
        for tid in ("py_feat_1", "ts_fix_2"):
            for arm in ("A", "C"):
                rc, res = run_pair(tid, arm, 1, r2_root=r2, mock=True)
                self.assertEqual(rc, 0, f"{tid}-{arm} failed: {res}")
                self.assertTrue(os.path.isfile(res["result_path"]))
                self.assertGreater(res["agy_usage"]["total_tokens"], 0)
                self.assertIn("claude_token_proxy", res["metrics"]["supervisor_audit_proxy"])
                if arm == "A":
                    # Simulated trap failure in Arm A for these 2 tasks
                    self.assertFalse(res["trap_check"]["passed"])
                else:
                    self.assertTrue(res["hidden_tests"]["ok"])
                    self.assertTrue(res["trap_check"]["passed"])

        summary = summarize_results(os.path.join(r2, "results"), seed=42)
        self.assertEqual(summary["total_runs_loaded"], 4)
        self.assertFalse(summary["has_regressions"])
        self.assertEqual(summary["correctness"]["C"]["trap_pass_rate"], 1.0)
        self.assertEqual(summary["correctness"]["A"]["trap_pass_rate"], 0.0)
        self.assertLess(summary["paired_ratios"]["total_tokens"]["geomean"], 1.0)

    def test_matrix_plan_48_and_resumable_and_quota_stop(self):
        plan = plan_matrix(reps=2, seed=42)
        self.assertEqual(len(plan), 48)
        self.assertEqual(len({p["run_id"] for p in plan}), 48)

        r2 = H.new_dir("r2-matrix")
        rc, s1 = run_matrix(task_ids=["py_feat_1"], reps=1, seed=42, r2_root=r2, mock=True)
        self.assertEqual(rc, 0)
        self.assertEqual(s1["executed"], 2)
        self.assertEqual(s1["skipped"], 0)

        # Resume skips completed runs
        rc2, s2 = run_matrix(task_ids=["py_feat_1"], reps=1, seed=42, r2_root=r2, mock=True)
        self.assertEqual(rc2, 0)
        self.assertEqual(s2["executed"], 0)
        self.assertEqual(s2["skipped"], 2)

        # Quota gate exit 8 stops run_pair
        data_dir = os.path.join(r2, "blocked-data")
        os.makedirs(data_dir, exist_ok=True)
        with open(os.path.join(data_dir, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "pools": {
                    "Gemini Models": {
                        "blocked": True,
                        "resume_after_utc": "2099-01-01T00:00:00Z",
                    }
                }
            }, fh)
        rc_q, res_q = run_pair("py_feat_1", "A", 99, r2_root=r2, mock=True, data_dir=data_dir)
        self.assertEqual(rc_q, 8)
        self.assertEqual(res_q["stopped"], "quota_gate")

    def test_stats_helpers_and_regression_reporting(self):
        ratios = [0.8, 0.9, 0.75, 0.85]
        gm = geometric_mean(ratios)
        self.assertAlmostEqual(gm, 0.8229, places=3)
        lo, hi = bootstrap_geomean_ci(ratios, n_boot=500, seed=42)
        self.assertLessEqual(lo, gm)
        self.assertGreaterEqual(hi, gm)
        st = sign_test(ratios)
        self.assertEqual(st["c_lt_a"], 4)
        self.assertEqual(st["p_value"], 0.125)

        # Regression reported first
        rdir = H.new_dir("r2-reg")
        for arm, hid_ok in (("A", True), ("C", False)):
            with open(os.path.join(rdir, f"py_feat_1-{arm}-1.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "ok": True,
                    "task_id": "py_feat_1",
                    "arm": arm,
                    "hidden_tests": {"ok": hid_ok},
                    "trap_check": {"passed": hid_ok},
                    "project_tests": {"ok": True},
                    "agy_usage": {"total_tokens": 100},
                    "metrics": {"diff": {"lines_added": 5}, "supervisor_audit_proxy": {"total_bytes": 400, "claude_token_proxy": 100}},
                }, fh)
        s = summarize_results(rdir)
        self.assertTrue(s["has_regressions"])
        self.assertGreater(len(s["correctness_regressions"]), 0)

    def test_redact_home_paths(self):
        from tests.research.ponytail.metrics import redact_home_paths

        win_home = "C:" + "\\Users\\" + "alice"
        posix_home = "/home/" + "alice"
        mac_home = "/Users/" + "alice"
        real_home = os.path.expanduser("~")
        sample = {
            "roots": [win_home + "\\.cache", posix_home + "/.config", mac_home + "/.claude"],
            "nested": {"run_dir": real_home + "/work/r2", "ok": True},
        }
        redacted = redact_home_paths(sample)
        serialized = json.dumps(redacted)
        self.assertNotIn("alice", serialized)
        if real_home and real_home != "~":
            self.assertNotIn(real_home, serialized)
        self.assertIn("<home>", serialized)
        self.assertTrue(redacted["nested"]["ok"])


if __name__ == "__main__":
    unittest.main()
