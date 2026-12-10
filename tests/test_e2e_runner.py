"""SIMULATED: self-tests for tests/e2e/run_e2e.py argument handling and evidence writer."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers as H  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "e2e"))
import run_e2e  # noqa: E402


MOCK_CLAUDE_PY = r'''import json
import os
import sys

args = sys.argv[1:]
log_path = os.environ["MOCK_CLAUDE_LOG"]
with open(log_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"args": args, "cfg": os.environ.get("CLAUDE_CONFIG_DIR")}) + "\n")

if os.environ.get("MOCK_CLAUDE_NEEDS_LOGIN") == "1":
    print("Not logged in. Please run claude login.")
    sys.exit(1)

if args[:1] == ["plugin"]:
    print("ok: " + " ".join(args))
    sys.exit(0)

if "-p" in args:
    print(json.dumps({
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "echo run_abc12345"}}]},
    }))
    print(json.dumps({
        "type": "result",
        "result": "All requirements verified.",
        "total_cost_usd": 0.042,
        "usage": {"input_tokens": 1200, "output_tokens": 350},
    }))
    sys.exit(0)

sys.exit(0)
'''


class SimulatedE2ERunnerTests(unittest.TestCase):
    """SIMULATED: tests run_e2e.py argument parsing, clean-config/lifecycle, NEEDS_LOGIN, and evidence output."""

    def _make_mock_claude(self, work_dir):
        p = os.path.join(work_dir, "mock_claude.py")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(MOCK_CLAUDE_PY)
        log = os.path.join(work_dir, "claude_calls.jsonl")
        return p, log

    def test_parse_args_modes(self):
        a0 = run_e2e.parse_args(["success"])
        self.assertEqual(a0.scenario, "success")
        self.assertFalse(a0.real_agy)
        self.assertFalse(a0.clean_config)
        self.assertFalse(a0.lifecycle)

        a1 = run_e2e.parse_args(["correction-real", "--real-agy", "--clean-config", "--lifecycle"])
        self.assertEqual(a1.scenario, "correction-real")
        self.assertTrue(a1.real_agy)
        self.assertTrue(a1.clean_config)
        self.assertTrue(a1.lifecycle)

    def test_clean_config_lifecycle_and_evidence_writer(self):
        work = H.new_dir("e2e-selftest")
        ev_dir = os.path.join(work, "evidence")
        mock_claude, log_path = self._make_mock_claude(work)

        old_env = os.environ.copy()
        try:
            os.environ["AGY_E2E_CLAUDE_BIN"] = mock_claude
            os.environ["AGY_E2E_EVIDENCE_DIR"] = ev_dir
            os.environ["MOCK_CLAUDE_LOG"] = log_path
            os.environ.pop("MOCK_CLAUDE_NEEDS_LOGIN", None)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_e2e.main(["correction-real", "--clean-config", "--lifecycle"])
            self.assertEqual(rc, 0)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        ev_path = os.path.join(ev_dir, "correction-real-mock-clean.md")
        self.assertTrue(os.path.isfile(ev_path), ev_path)
        md = open(ev_path, encoding="utf-8").read()
        for needle in (
            "reported cost (USD, from stream result): 0.042",
            '"input_tokens": 1200',
            "agy run ids:",
            "run_abc12345",
            "usage before (pool fractions):",
            "usage after (pool fractions):",
            "wall time (seconds):",
            "## Files changed",
            "### state",
            "leftover processes (tasklist count):",
            "## Clean-config install",
            "## Lifecycle (update / uninstall / prune / remove)",
            "R1 - calc.add",
            "R2 - calc.mul",
        ):
            self.assertIn(needle, md, "missing in evidence: " + needle)

        calls = [json.loads(l) for l in open(log_path, encoding="utf-8")]
        p_calls = [c for c in calls if "-p" in c["args"]]
        self.assertEqual(len(p_calls), 1)
        self.assertNotIn("--plugin-dir", p_calls[0]["args"])
        self.assertTrue(p_calls[0]["cfg"])

    def test_needs_login_exits_3(self):
        work = H.new_dir("e2e-login")
        ev_dir = os.path.join(work, "evidence")
        mock_claude, log_path = self._make_mock_claude(work)

        old_env = os.environ.copy()
        try:
            os.environ["AGY_E2E_CLAUDE_BIN"] = mock_claude
            os.environ["AGY_E2E_EVIDENCE_DIR"] = ev_dir
            os.environ["MOCK_CLAUDE_LOG"] = log_path
            os.environ["MOCK_CLAUDE_NEEDS_LOGIN"] = "1"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_e2e.main(["success", "--clean-config"])
            self.assertEqual(rc, 3)
            self.assertIn("NEEDS_LOGIN", buf.getvalue())
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_login_check_only(self):
        work = H.new_dir("e2e-login-check")
        mock_claude, log_path = self._make_mock_claude(work)
        old_env = os.environ.copy()
        try:
            os.environ["AGY_E2E_CLAUDE_BIN"] = mock_claude
            os.environ["MOCK_CLAUDE_LOG"] = log_path
            os.environ["MOCK_CLAUDE_NEEDS_LOGIN"] = "1"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_e2e.main(["--login-check-only", work])
            self.assertEqual(rc, 3)
            self.assertEqual(buf.getvalue().strip(), "NEEDS_LOGIN")

            os.environ.pop("MOCK_CLAUDE_NEEDS_LOGIN", None)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_e2e.main(["--login-check-only", work])
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "OK")
        finally:
            os.environ.clear()
            os.environ.update(old_env)


if __name__ == "__main__":
    unittest.main()
