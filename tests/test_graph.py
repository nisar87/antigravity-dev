"""SIMULATED tests for agyctl graph status|refresh|context and targeted-search fallback."""

import json
import os
import subprocess
import sys
import unittest

import helpers as H

FAKE_CRG_PY = r"""
import json, os, sys, time

mode = os.environ.get("FAKE_CRG_MODE", "fresh")
args = sys.argv[1:]
cmd = args[0] if args else ""
repo = ""
if "--repo" in args:
    repo = args[args.index("--repo") + 1]

if mode == "timeout":
    time.sleep(5)
    sys.exit(0)

if mode == "error":
    sys.stderr.write("simulated crg failure\n")
    sys.exit(1)

state_file = os.environ.get("FAKE_CRG_STATE_FILE", "")

if cmd == "status":
    head = os.environ.get("FAKE_CRG_HEAD", "deadbeef")
    if mode == "always_stale":
        built = "0000000"
    elif mode == "stale_then_fresh":
        built = head if (state_file and os.path.isfile(state_file)) else "0000000"
    else:
        built = head
    print(json.dumps({"built_at_commit": built, "nodes": 10, "edges": 20, "files": 2}))
    sys.exit(0)

if cmd in ("build", "update"):
    if state_file:
        with open(state_file, "w", encoding="utf-8") as fh:
            fh.write("ok")
    print("updated")
    sys.exit(0)

if cmd == "query":
    big = os.environ.get("FAKE_CRG_BIG", "")
    res = [{"file_path": "src/caller.py", "name": "call_it"}]
    if big:
        res[0]["pad"] = "x" * 2000
    print(json.dumps({"status": "ok", "results": res}))
    sys.exit(0)

if cmd == "detect-changes":
    print(json.dumps({"status": "ok", "summary": "low risk"}))
    sys.exit(0)

sys.exit(2)
"""


class SimulatedGraphFallbackTests(unittest.TestCase):
    """SIMULATED: agyctl graph status|refresh|context with fake CRG script and absent CRG."""

    def setUp(self):
        self.data = H.new_dir("gdata")
        self.proj = H.new_dir("gproj")
        os.makedirs(os.path.join(self.proj, "src"), exist_ok=True)
        with open(os.path.join(self.proj, "src", "def.py"), "w", encoding="utf-8") as fh:
            fh.write("def target_fn():\n    return 42\n")
        with open(os.path.join(self.proj, "src", "caller.py"), "w", encoding="utf-8") as fh:
            fh.write("from src.def import target_fn\n\ndef run():\n    return target_fn()\n")
        for args in (
            ["init"],
            ["config", "user.name", "Test"],
            ["config", "user.email", "test@example.invalid"],
            ["add", "-A"],
            ["commit", "-m", "init"],
        ):
            subprocess.run(["git", "-C", self.proj] + args, check=True, capture_output=True)
        self.head = subprocess.run(
            ["git", "-C", self.proj, "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        self.fake_py = os.path.join(self.data, "fake_crg.py")
        with open(self.fake_py, "w", encoding="utf-8") as fh:
            fh.write(FAKE_CRG_PY)
        self.fake_cmd = os.path.join(self.data, "fake_crg.cmd")
        with open(self.fake_cmd, "w", encoding="utf-8") as fh:
            fh.write(f'@echo off\n"{sys.executable}" "{self.fake_py}" %*\n')

    def _env(self, extra=None):
        e = H.ctl_env(self.data, extra=extra)
        e["FAKE_CRG_HEAD"] = self.head
        e["FAKE_CRG_STATE_FILE"] = os.path.join(self.data, "fake_crg_built.flag")
        e["AGYCTL_CRG_TIMEOUT"] = "1"
        return e

    def _set_crg_bin(self, path):
        rc, data, _so, se = H.run_ctl(["config", "set", "crg_bin", path], self._env())
        self.assertEqual(rc, 0, se)
        self.assertTrue(data["ok"])

    def test_absent_falls_back_to_targeted_search(self):
        # Keep git on PATH, but ensure no code-review-graph is on PATH
        clean_path = os.pathsep.join(
            p for p in os.environ.get("PATH", "").split(os.pathsep)
            if "crg-trial" not in p.lower()
        )
        env = self._env({"PATH": clean_path})
        rc_s, st, _so, se = H.run_ctl(["graph", "status", self.proj], env)
        self.assertEqual(rc_s, 0, se)
        self.assertEqual(st["state"], "ABSENT")

        rc_c, _d, so, se = H.run_ctl(
            ["graph", "context", self.proj, "--symbol", "target_fn"], env
        )
        self.assertEqual(rc_c, 0, se)
        first_line = json.loads(so.splitlines()[0])
        self.assertEqual(first_line["fallback"], "targeted-search")
        self.assertIn("absent", first_line["reason"])
        self.assertIn("src/caller.py", so)

    def test_error_falls_back_to_targeted_search(self):
        self._set_crg_bin(self.fake_cmd)
        env = self._env({"FAKE_CRG_MODE": "error"})
        rc, _d, so, se = H.run_ctl(
            ["graph", "context", self.proj, "--symbol", "target_fn"], env
        )
        self.assertEqual(rc, 0, se)
        first_line = json.loads(so.splitlines()[0])
        self.assertEqual(first_line["fallback"], "targeted-search")
        self.assertIn("src/caller.py", so)

    def test_timeout_falls_back_to_targeted_search(self):
        self._set_crg_bin(self.fake_cmd)
        env = self._env({"FAKE_CRG_MODE": "timeout"})
        rc, _d, so, se = H.run_ctl(
            ["graph", "context", self.proj, "--symbol", "target_fn"], env
        )
        self.assertEqual(rc, 0, se)
        first_line = json.loads(so.splitlines()[0])
        self.assertEqual(first_line["fallback"], "targeted-search")
        self.assertIn("timeout", first_line["reason"])

    def test_stale_after_refresh_falls_back(self):
        self._set_crg_bin(self.fake_cmd)
        env = self._env({"FAKE_CRG_MODE": "always_stale"})
        rc, _d, so, se = H.run_ctl(
            ["graph", "context", self.proj, "--symbol", "target_fn"], env
        )
        self.assertEqual(rc, 0, se)
        first_line = json.loads(so.splitlines()[0])
        self.assertEqual(first_line["fallback"], "targeted-search")
        self.assertIn("stale", first_line["reason"])

    def test_fresh_and_stale_refresh_to_graph(self):
        self._set_crg_bin(self.fake_cmd)
        env = self._env({"FAKE_CRG_MODE": "stale_then_fresh"})
        rc, data, _so, se = H.run_ctl(
            ["graph", "context", self.proj, "--symbol", "target_fn"], env
        )
        self.assertEqual(rc, 0, se)
        self.assertEqual(data["source"], "graph")
        self.assertEqual(data["state"], "FRESH")
        self.assertEqual(data["data"]["results"][0]["file_path"], "src/caller.py")

    def test_truncation_enforces_max_bytes_and_marker(self):
        self._set_crg_bin(self.fake_cmd)
        env = self._env({"FAKE_CRG_MODE": "fresh", "FAKE_CRG_BIG": "1"})
        rc, _d, so, se = H.run_ctl(
            ["graph", "context", self.proj, "--symbol", "target_fn", "--max-bytes", "200"],
            env,
        )
        self.assertEqual(rc, 0, se)
        body = so.rstrip("\r\n")
        self.assertLessEqual(len(body.encode("utf-8")), 200)
        self.assertIn("[truncated ", body)
        self.assertIn(" bytes]", body)
