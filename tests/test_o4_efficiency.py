"""SIMULATED (fakes only, no real agy, no real Claude): tests for O4 supervisor efficiency commands."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

import helpers as H

MEASURE_SCRIPT = os.path.join(H.REPO_ROOT, "tools", "measure_session.py")


class SimulatedMeasureSessionTests(unittest.TestCase):
    """SIMULATED: measure_session.py and agyctl measure transcript parsing tests."""

    def setUp(self):
        self.tmp = H.new_dir("o4-measure")
        self.env = H.clean_env()

    def tearDown(self):
        H.rmtree(self.tmp)

    def _write_jsonl(self, name, lines):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            for item in lines:
                if isinstance(item, str):
                    fh.write(item + "\n")
                else:
                    fh.write(json.dumps(item) + "\n")
        return p

    def test_dedup_last_usage_thinking_cache_and_tool_calls(self):
        # req_1: 3 lines with duplicate requestId; usage must come from LAST line;
        # tool_use ids across lines deduped (t1 appears twice, t2 once => 2).
        # req_2: uses fallback message.id (no requestId); has snake_case/missing optional fields.
        # req_3: uses snake_case request_id; non-assistant & assistant-without-usage ignored.
        lines = [
            {"type": "user", "timestamp": "2026-12-11T10:00:00Z", "message": {"role": "user", "content": "hi"}},
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:00:01Z",
                "requestId": "req_1",
                "message": {
                    "id": "msg_1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "output_tokens_details": {"thinking_tokens": 3},
                        "cache_read_input_tokens": 100,
                        "cache_creation_input_tokens": 50,
                        "cache_creation": {"ephemeral_5m_input_tokens": 50, "ephemeral_1h_input_tokens": 0},
                    },
                    "content": [{"type": "thinking", "thinking": "..."}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:00:02Z",
                "requestId": "req_1",
                "message": {
                    "id": "msg_1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 40,
                        "output_tokens_details": {"thinking_tokens": 25},
                        "cache_read_input_tokens": 100,
                        "cache_creation_input_tokens": 50,
                        "cache_creation": {"ephemeral_5m_input_tokens": 50, "ephemeral_1h_input_tokens": 0},
                    },
                    "content": [{"type": "tool_use", "id": "t1", "name": "Read"}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:00:03Z",
                "requestId": "req_1",
                "message": {
                    "id": "msg_1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 120,
                        "output_tokens_details": {"thinking_tokens": 30},
                        "cache_read_input_tokens": 100,
                        "cache_creation_input_tokens": 50,
                        "cache_creation": {"ephemeral_5m_input_tokens": 20, "ephemeral_1h_input_tokens": 30},
                    },
                    "content": [
                        {"type": "tool_use", "id": "t1", "name": "Read"},
                        {"type": "tool_use", "id": "t2", "name": "Grep"},
                    ],
                },
            },
            # Assistant without usage: must be ignored
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:00:04Z",
                "requestId": "req_no_usage",
                "message": {"id": "msg_nu", "model": "claude-opus-5-5", "content": []},
            },
            # Malformed lines
            "{not valid json",
            "[1, 2, 3]",
            "",
            # Fallback to message.id (no requestId), missing output_tokens_details & cache_creation
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:01:00Z",
                "message": {
                    "id": "msg_2",
                    "model": "claude-sonnet-5-5",
                    "usage": {
                        "input_tokens": 4,
                        "output_tokens": 20,
                        "cache_read_input_tokens": 200,
                    },
                    "content": [{"type": "tool_use", "id": "t3", "name": "Bash"}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:01:05Z",
                "message": {
                    "id": "msg_2",
                    "model": "claude-sonnet-5-5",
                    "usage": {
                        "input_tokens": 4,
                        "output_tokens": 35,
                        "cache_read_input_tokens": 200,
                        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 15},
                    },
                    "content": [{"type": "text", "text": "done"}],
                },
            },
            # request_id snake_case
            {
                "type": "assistant",
                "timestamp": "2026-12-11T10:02:00Z",
                "request_id": "req_3",
                "message": {
                    "id": "msg_3",
                    "usage": {
                        "input_tokens": 2,
                        "output_tokens": 10,
                        "output_tokens_details": {"thinking_tokens": 4},
                    },
                },
            },
        ]
        p = self._write_jsonl("session.jsonl", lines)

        # Test via agyctl measure --json
        rc, d, so, se = H.run_ctl_inproc(["measure", p, "--json"], self.env)
        self.assertEqual(rc, 0, se)
        self.assertTrue(d["ok"])
        self.assertEqual(d["responses"], 3)
        self.assertEqual(d["input"], 16)  # 10 + 4 + 2
        self.assertEqual(d["output"], 165)  # 120 + 35 + 10 (thinking never added)
        self.assertEqual(d["thinking"], 34)  # 30 + 0 + 4
        self.assertEqual(d["cache_read"], 300)  # 100 + 200 + 0
        self.assertEqual(d["cache_write"], 65)  # 50 + 15 + 0
        self.assertEqual(d["cache_write_5m"], 20)
        self.assertEqual(d["cache_write_1h"], 45)
        self.assertEqual(d["tool_calls"], 3)  # t1, t2, t3
        self.assertEqual(d["first_timestamp"], "2026-12-11T10:00:01Z")
        self.assertEqual(d["last_timestamp"], "2026-12-11T10:02:00Z")
        self.assertEqual(d["models"], {"claude-opus-5-5": 1, "claude-sonnet-5-5": 1, "unknown": 1})
        self.assertEqual(d["malformed_lines"], 2)

        # Test via tools/measure_session.py CLI (--first 2, --since, --until, human text)
        cp = subprocess.run(
            [sys.executable, "-B", MEASURE_SCRIPT, p, "--first", "2", "--json"],
            capture_output=True, text=True, env=self.env, check=False,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        d2 = json.loads(cp.stdout)
        self.assertEqual(d2["responses"], 2)
        self.assertEqual(d2["output"], 155)  # 120 + 35
        self.assertEqual(d2["thinking"], 30)
        self.assertEqual(d2["tool_calls"], 3)

        cp_win = subprocess.run(
            [
                sys.executable, "-B", MEASURE_SCRIPT, p,
                "--since", "2026-12-11T10:01:00Z",
                "--until", "2026-12-11T10:01:30Z",
                "--json",
            ],
            capture_output=True, text=True, env=self.env, check=False,
        )
        self.assertEqual(cp_win.returncode, 0, cp_win.stderr)
        dw = json.loads(cp_win.stdout)
        self.assertEqual(dw["responses"], 1)
        self.assertEqual(dw["output"], 35)
        self.assertEqual(dw["tool_calls"], 1)

        # Human-readable output
        cp_txt = subprocess.run(
            [sys.executable, "-B", MEASURE_SCRIPT, p],
            capture_output=True, text=True, env=self.env, check=False,
        )
        self.assertEqual(cp_txt.returncode, 0, cp_txt.stderr)
        self.assertIn("responses: 3", cp_txt.stdout)
        self.assertIn("thinking: 34", cp_txt.stdout)

    def test_missing_file_returns_nonzero(self):
        missing = os.path.join(self.tmp, "missing.jsonl")
        rc, d, so, _ = H.run_ctl_inproc(["measure", missing, "--json"], self.env)
        self.assertEqual(rc, 2)
        self.assertFalse(d["ok"])


class SimulatedPreflightAllTests(unittest.TestCase):
    """SIMULATED: agyctl preflight-all tests with fake procs, fake git config, fake quota, and supervisor lock."""

    def setUp(self):
        self.root = H.new_dir("o4-preflight-all")
        self.proj = H.make_project(with_config=True)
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

        base_env = H.ctl_env(self.data, settings=self.settings, extra={
            "CLAUDE_CONFIG_DIR": self.cfg,
            "AGYCTL_CLAUDE": "",
            "AGYCTL_FAKE_REG_JSON": self.reg_file,
            "AGYCTL_PROCS_JSON": "[]",
            "AGYCTL_CSC": "",
        })
        rc, _d, so, se = H.run_ctl_inproc(["setup"], base_env)
        self.assertEqual(rc, 0, (so, se))
        self.guard_path = os.path.join(self.data, "bin", "agy-guard.exe")
        time.sleep(0.02)
        p_ss = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "hook-session-start"],
            input=json.dumps({"cwd": self.proj, "source": "startup"}),
            env=base_env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(p_ss.returncode, 0, p_ss.stderr)

        self.procs = [
            {"pid": 50000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 50001, "ppid": 50000, "name": "python.exe", "command_line": "python.exe agyctl.py", "creation_date": "2020-01-01T00:00:01Z"},
            {"pid": 50002, "ppid": 50000, "name": "python.exe", "command_line": "python.exe -m agy_mcp_server", "creation_date": "2099-01-01T00:00:00Z"},
        ]
        self.ok_env = dict(
            base_env,
            AGY_BIN=self.guard_path,
            AGY_MCP_MODEL="gemini-4-hydrogen-medium",
            AGENT_MCP_QUOTA_CHECK_TIMEOUT="20",
            MCP_TIMEOUT="60000",
            AGY_MCP_FATAL_PATTERNS="resource_exhausted,individual quota reached",
            AGY_GUARD_FORCE_JSON="1",
            AGYCTL_SELF_PID="50001",
            AGYCTL_PROCS_JSON=json.dumps(self.procs),
        )
        rc, _, so, se = H.run_ctl_inproc(["lock", "acquire", self.proj], self.ok_env)
        self.assertEqual(rc, 0, (so, se))
        rc, _, so, se = H.run_ctl_inproc(["init-project", self.proj], self.ok_env)
        self.assertEqual(rc, 0, (so, se))

    def tearDown(self):
        H.rmtree(self.proj)
        H.rmtree(self.root)

    def test_preflight_all_happy_path_and_summary_limit(self):
        rc, d, so, se = H.run_ctl_inproc(
            ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
            self.ok_env,
        )
        self.assertEqual(rc, 0, (so, se))
        self.assertTrue(d["ok"])
        self.assertIsNone(d["reason"])
        self.assertEqual(len(so.strip().splitlines()), 1, "JSON output should be compact single line")
        summary_lines = se.strip().splitlines()
        self.assertGreaterEqual(len(summary_lines), 5)
        self.assertLessEqual(len(summary_lines), 15)
        self.assertTrue(d["git"]["head"])
        self.assertEqual(d["git"]["dirty"], 0)  # .agent-runs/ is in .gitignore
        self.assertIn("CLAUDE.md", d["protected_files"])
        self.assertTrue(d["guard_env"]["ok"])
        self.assertFalse(d["quota_gate"]["blocked"])
        self.assertTrue(d["supervisor_lock"]["ok"])

    def test_preflight_all_blocks_dangerous_git_config_keys(self):
        cfg_path = os.path.join(self.proj, ".git", "config")
        orig = open(cfg_path, encoding="utf-8").read()
        for snippet in (
            "[core]\n\tfsmonitor = evil.bat\n",
            "[core]\n\thooksPath = evil-hooks\n",
            "[core]\n\tpager = evil-pager\n",
            "[diff]\n\texternal = evil-diff\n",
            "[diff \"x\"]\n\ttextconv = evil-conv\n",
            "[alias]\n\tco = !evil\n",
        ):
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write(orig + "\n" + snippet)
            rc, d, so, se = H.run_ctl_inproc(
                ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
                self.ok_env,
            )
            self.assertNotEqual(rc, 0, snippet)
            self.assertFalse(d["ok"])
            self.assertIn("git config", d["reason"].lower())
            self.assertLessEqual(len(se.strip().splitlines()), 15)
        with open(cfg_path, "w", encoding="utf-8") as fh:
            fh.write(orig)

    def test_preflight_all_blocks_live_guard_and_protected_and_quota_and_guard_env_and_lock(self):
        # 1. Live agy-guard.exe
        live_procs = list(self.procs) + [
            {"pid": 61000, "ppid": 50002, "name": "agy-guard.exe", "command_line": "agy-guard.exe --print hi", "creation_date": "2099-01-01T00:00:01Z"}
        ]
        rc, d, _, se = H.run_ctl_inproc(
            ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
            dict(self.ok_env, AGYCTL_PROCS_JSON=json.dumps(live_procs)),
        )
        self.assertEqual(rc, 3)
        self.assertFalse(d["ok"])
        self.assertTrue(d["reason"])
        self.assertLessEqual(len(se.strip().splitlines()), 15)

        # 2. Guard env invalid (raw agy.exe)
        rc, d, _, _ = H.run_ctl_inproc(
            ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
            dict(self.ok_env, AGY_BIN=r"C:\Users\Test\agy.exe"),
        )
        self.assertEqual(rc, 9)
        self.assertFalse(d["ok"])
        self.assertIn("agy-guard.exe", d["reason"].lower())

        # 3. Quota gate fail-closed on unknown quota
        fail_agy = os.path.join(self.root, "fail_agy.py")
        with open(fail_agy, "w", encoding="utf-8") as fh:
            fh.write("import sys\nif 'models' in sys.argv:\n    print('gemini-4-hydrogen-medium')\n    sys.exit(0)\nsys.exit(1)\n")
        rc, d, _, _ = H.run_ctl_inproc(
            ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
            dict(self.ok_env, AGYCTL_AGY=fail_agy),
        )
        self.assertEqual(rc, 8)
        self.assertFalse(d["ok"])
        self.assertIn("quota", d["reason"].lower())

        # 4. Supervisor lock held by another live session (include original 50000 in procs!)
        other_procs = list(self.procs) + [
            {"pid": 60000, "ppid": 1, "name": "claude.exe", "command_line": "claude.exe", "creation_date": "2020-01-01T00:00:00Z"},
            {"pid": 60001, "ppid": 60000, "name": "python.exe", "command_line": "python.exe agyctl.py", "creation_date": "2020-01-01T00:00:01Z"},
        ]
        rc, d, _, _ = H.run_ctl_inproc(
            ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
            dict(self.ok_env, AGYCTL_SELF_PID="60001", AGYCTL_PROCS_JSON=json.dumps(other_procs)),
        )
        self.assertEqual(rc, 10)
        self.assertFalse(d["ok"])
        self.assertIn("another claude session", d["reason"].lower())

        # 5. Protected file changed
        with open(os.path.join(self.proj, "CLAUDE.md"), "a", encoding="utf-8") as fh:
            fh.write("tamper\n")
        rc, d, _, _ = H.run_ctl_inproc(
            ["preflight-all", "--project", self.proj, "--model", "gemini-4-hydrogen-medium"],
            self.ok_env,
        )
        self.assertEqual(rc, 9)
        self.assertFalse(d["ok"])
        self.assertIn("protected file", d["reason"].lower())


class SimulatedWaitRunTests(unittest.TestCase):
    """SIMULATED: agyctl wait-run tests with real guard + mock_agy, disagreement, and exit 12 incident."""

    def setUp(self):
        self.root = H.new_dir("o4-wait-run")
        self.proj = H.make_project(with_config=True)
        self.data = os.path.join(self.root, "data")
        self.runs = os.path.join(self.data, "runs")
        os.makedirs(self.runs, exist_ok=True)
        self.env = H.ctl_env(self.data, extra={
            "AGYCTL_CSC": "",
            "AGY_GUARD_STATE_DIR": os.path.join(self.data, "guard-runs"),
        })
        rc, _, so, se = H.run_ctl_inproc(["setup"], self.env)
        self.assertEqual(rc, 0, (so, se))
        self.guard_bin = os.path.join(self.data, "bin", "agy-guard.exe")
        self.assertTrue(os.path.isfile(self.guard_bin))
        rc, _, so, se = H.run_ctl_inproc(["init-project", self.proj], self.env)
        self.assertEqual(rc, 0, (so, se))
        rc, _, so, se = H.run_ctl_inproc(["state", self.proj, "--iteration", "1", "--status", "running"], self.env)
        self.assertEqual(rc, 0, (so, se))
        self._procs = []

    def tearDown(self):
        for p in self._procs:
            try:
                if p.poll() is None:
                    H.kill_tree(p.pid)
                    p.wait(timeout=10)
            except Exception:
                pass
        H.rmtree(self.proj)
        H.rmtree(self.root)

    def test_wait_run_installed_guard_usage_commits_and_report(self):
        base_head = H.git(self.proj, "rev-parse", "HEAD").stdout.strip()
        H.set_scenario(self.proj, {
            "runs": [[
                {"write": "feat.py", "content": "x = 42\n"},
                {"git_commit": "Iteration 1: add feat"},
                {"report": "# Iteration 1 Report\n\nAll good.\n"},
                {"usage": {
                    "input_tokens": 1200,
                    "output_tokens": 300,
                    "thinking_tokens": 80,
                    "cache_read_input_tokens": 5000,
                    "total_tokens": 1580,
                }},
            ]]
        })
        out_p = os.path.join(self.runs, "wr-1.out")
        err_p = os.path.join(self.runs, "wr-1.err")
        argv = [
            self.guard_bin, "--dangerously-skip-permissions", "--new-project",
            "--disable-slash-commands", "--print-timeout", "0s",
            "--model", "gemini-4-hydrogen-medium", "--output-format", "json",
            "--print", "Write report to .agent-runs/antigravity-dev/iteration1-report.md",
        ]
        with open(out_p, "wb") as o, open(err_p, "wb") as e:
            p = subprocess.Popen(
                argv, cwd=self.proj, env=H.guard_env(self.data, {"AGY_GUARD_FORCE_JSON": "1"}),
                stdout=o, stderr=e, stdin=subprocess.DEVNULL,
            )
            self._procs.append(p)
        rec = {
            "schema": 1,
            "run_id": "wr-1",
            "cli": "agy",
            "argv": argv,
            "pid": p.pid,
            "cwd": self.proj,
            "base_head": base_head,
            "model": "gemini-4-hydrogen-medium",
            "started_at": time.time(),
            "stdout_path": out_p,
            "stderr_path": err_p,
            "state": "running",
            "exit_code": None,
            "ended_at": None,
        }
        H.write_record(self.runs, rec)

        env_fast_stable = dict(self.env, AGYCTL_STDOUT_STABLE_SECONDS="0.1")
        rc, d, so, se = H.run_ctl_inproc(["wait-run", "--run-id", "wr-1", "--max-wait", "30"], env_fast_stable)
        self.assertEqual(rc, 0, (so, se))
        self.assertTrue(d["ok"])
        self.assertEqual(d["status"], "complete")
        self.assertEqual(d["exit_code"], 0)
        self.assertTrue(d["ended_utc"])
        self.assertFalse(d["disagreement"])
        self.assertEqual(d["agy_usage"]["input"], 1200)
        self.assertEqual(d["agy_usage"]["output"], 300)
        self.assertEqual(d["agy_usage"]["thinking"], 80)
        self.assertEqual(d["agy_usage"]["cache_read"], 5000)
        self.assertEqual(d["agy_usage"]["total"], 1500)  # input + output, thinking separate
        self.assertTrue(d["agy_usage"]["total_mismatch"])
        self.assertEqual(len(d["commits_since_head"]), 1)
        self.assertIn("Iteration 1: add feat", d["commits_since_head"][0])
        self.assertTrue(d["report"]["present"])
        self.assertIn("wait-run wr-1:", se)

    def test_wait_run_argv0_not_installed_guard_writes_incident_and_exits_12(self):
        # 1. Raw agy.exe
        H.write_record(self.runs, {
            "schema": 1, "run_id": "bad-raw", "argv": [r"C:\Users\Test\agy.exe", "--print", "hi"],
            "pid": 99999, "cwd": self.proj, "state": "running",
        })
        rc, d, so, se = H.run_ctl_inproc(["wait-run", "--run-id", "bad-raw", "--max-wait", "1"], self.env)
        self.assertEqual(rc, 12, (so, se))
        self.assertFalse(d["ok"])
        self.assertTrue(d["incident"]["incident_id"])
        inc_files = os.listdir(os.path.join(self.data, "incidents"))
        self.assertTrue(inc_files)

        # 2. Other agy-guard.exe path (not installed guard_dst)
        H.write_record(self.runs, {
            "schema": 1, "run_id": "bad-other-guard", "argv": [H.GUARD, "--print", "hi"],
            "pid": 99998, "cwd": self.proj, "state": "running",
        })
        rc2, d2, _, _ = H.run_ctl_inproc(["wait-run", "--run-id", "bad-other-guard", "--max-wait", "1"], self.env)
        self.assertEqual(rc2, 12)
        self.assertFalse(d2["ok"])

    def test_wait_run_wrapper_vs_guard_disagreement_flagged(self):
        gdir = os.path.join(self.data, "guard-runs")
        os.makedirs(gdir, exist_ok=True)
        gpid = 77123
        with open(os.path.join(gdir, f"{gpid}.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": gpid,
                "cwd": self.proj,
                "started_utc": "2026-12-11T10:00:00Z",
                "ended_utc": "2026-12-11T10:05:00Z",
                "state": "exited",
                "exit_code": 3,
                "run_id": "disagree-1",
            }, fh)
        H.write_record(self.runs, {
            "schema": 1,
            "run_id": "disagree-1",
            "argv": [self.guard_bin, "--print", "hi"],
            "pid": gpid,
            "cwd": self.proj,
            "started_at": "2026-12-11T10:00:00Z",
            "ended_at": "2026-12-11T10:01:00Z",
            "state": "finished",
            "exit_code": 0,
        })
        env_fake_procs = dict(self.env, AGYCTL_PROCS_JSON="[]")
        rc, d, so, _ = H.run_ctl_inproc(["wait-run", "--run-id", "disagree-1", "--max-wait", "1"], env_fake_procs)
        self.assertEqual(rc, 0, so)
        self.assertTrue(d["disagreement"])
        self.assertTrue(d["disagreement_reasons"])
        self.assertEqual(d["exit_code"], 3)


class SimulatedAuditPackExtTests(unittest.TestCase):
    """SIMULATED: extended agyctl audit-pack tests (secret/PII scan, --tests, guard result, evidence + SHA256SUMS, <=30-line summary)."""

    def setUp(self):
        self.root = H.new_dir("o4-audit-pack")
        self.proj = H.make_project(with_config=True)
        self.data = os.path.join(self.root, "data")
        self.runs = os.path.join(self.data, "runs")
        os.makedirs(self.runs, exist_ok=True)
        self.env = H.ctl_env(self.data, extra={
            "AGY_GUARD_STATE_DIR": os.path.join(self.data, "guard-runs"),
        })
        H.run_ctl_inproc(["init-project", self.proj], self.env)
        H.run_ctl_inproc(["state", self.proj, "--iteration", "2", "--status", "running"], self.env)

    def tearDown(self):
        H.rmtree(self.proj)
        H.rmtree(self.root)

    def test_audit_pack_secret_scan_tests_guard_and_evidence_sha256(self):
        base_head = H.git(self.proj, "rev-parse", "HEAD").stdout.strip()
        # Construct fake secret and email via runtime concatenation so tracked test files stay clean
        fake_sk = "sk-" + "ant-api03-TEST1234567890"
        fake_email = "someone" + "@corp-internal.co"
        with open(os.path.join(self.proj, "leak.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f'KEY = "{fake_sk}"\nEMAIL = "{fake_email}"\n')
        with open(os.path.join(self.proj, "test_sample.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(
                "import unittest\n\n"
                "class S(unittest.TestCase):\n"
                "    def test_ok(self):\n        self.assertEqual(1, 1)\n"
                "    def test_broken(self):\n        self.assertEqual(1, 2)\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            )
        H.git(self.proj, "add", "-A")
        H.git(self.proj, "commit", "-q", "-m", "Iteration 2: changes")

        # Record a last run and guard state
        gdir = os.path.join(self.data, "guard-runs")
        os.makedirs(gdir, exist_ok=True)
        with open(os.path.join(gdir, "88100.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 88100, "cwd": self.proj,
                "started_utc": "2026-12-11T11:00:00Z", "ended_utc": "2026-12-11T11:02:00Z",
                "state": "exited", "exit_code": 0, "run_id": "ap-run-1",
            }, fh)
        H.write_record(self.runs, {
            "schema": 1, "run_id": "ap-run-1", "pid": 88100, "cwd": self.proj,
            "state": "finished", "exit_code": 0, "ended_at": "2026-12-11T11:02:00Z",
        })
        H.run_ctl_inproc(["state", self.proj, "--last-run", "ap-run-1"], self.env)

        # Write report
        rep = os.path.join(self.proj, ".agent-runs", "antigravity-dev", "iteration2-report.md")
        os.makedirs(os.path.dirname(rep), exist_ok=True)
        with open(rep, "w", encoding="utf-8") as fh:
            fh.write("# Iteration 2 Report\n\nDone.\n")

        rc, d, so, se = H.run_ctl_inproc(
            ["audit-pack", self.proj, "--since", base_head, "--tests", "python -m unittest test_sample.py"],
            self.env,
        )
        self.assertEqual(rc, 0, (so, se))
        self.assertIn("SECRET_OR_PII_FOUND", d["alerts"])
        self.assertIn("TESTS_FAILED", d["alerts"])
        # Redacted: raw secret and email must NOT appear in stdout/stderr
        self.assertNotIn(fake_sk, so)
        self.assertNotIn(fake_sk, se)
        self.assertNotIn("someone@", so)
        self.assertNotIn("someone@", se)
        self.assertGreaterEqual(d["secret_scan_count"], 2)

        # Tests summary + failing test names
        self.assertFalse(d["tests"]["ok"])
        self.assertTrue(any("test_broken" in x for x in d["tests"]["failing_tests"]))
        self.assertTrue(d["tests"]["summary_lines"])
        self.assertTrue(os.path.isfile(d["tests"]["log_path"]))

        # Guard result of last run
        self.assertEqual(d["last_guard_result"]["run_id"], "ap-run-1")
        self.assertEqual(d["last_guard_result"]["guard_exit_code"], 0)
        self.assertFalse(d["last_guard_result"]["disagreement"])

        # Summary <= 30 lines
        self.assertLessEqual(len(se.strip().splitlines()), 30)
        self.assertLessEqual(len(d["summary"].splitlines()), 30)

        # Evidence bundle + SHA256SUMS verification
        ev_dir = d["evidence"]["dir"]
        self.assertTrue(ev_dir.endswith(os.path.join("evidence", "2")))
        sha_file = d["evidence"]["sha256sums"]
        self.assertTrue(os.path.isfile(sha_file))
        with open(sha_file, "r", encoding="utf-8") as fh:
            sha_lines = [l.strip() for l in fh if l.strip()]
        self.assertGreaterEqual(len(sha_lines), 7)
        for line in sha_lines:
            digest, fname = line.split("  ", 1)
            fpath = os.path.join(ev_dir, fname)
            self.assertTrue(os.path.isfile(fpath), fname)
            actual = hashlib.sha256(open(fpath, "rb").read()).hexdigest()
            self.assertEqual(digest, actual, fname)
        # Stored diff.patch must also redact secret
        diff_patch = open(os.path.join(ev_dir, "diff.patch"), encoding="utf-8").read()
        self.assertNotIn(fake_sk, diff_patch)


class SimulatedBriefAndRecordDispatchTests(unittest.TestCase):
    """SIMULATED: brief --task-file scaffolding and record-dispatch tracker/risk class tests."""

    def setUp(self):
        self.root = H.new_dir("o4-brief-dispatch")
        self.proj = H.make_project(with_config=True)
        self.data = os.path.join(self.root, "data")
        os.makedirs(self.data, exist_ok=True)
        self.env = H.ctl_env(self.data)
        H.run_ctl_inproc(["init-project", self.proj], self.env)

    def tearDown(self):
        H.rmtree(self.proj)
        H.rmtree(self.root)

    def test_brief_task_file_scaffolding_and_standalone_cwd(self):
        task_path = os.path.join(self.root, "task.md")
        with open(task_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("Implement feature X with unit tests.\n")

        # Run using CWD (no explicit project_dir arg) and --task-file
        rc, d, so, _ = H.run_ctl_inproc(
            ["brief", "--iteration", "3", "--task-file", task_path, "--time-budget", "30 minutes"],
            self.env, cwd=self.proj,
        )
        self.assertEqual(rc, 0, so)
        b = d["brief"]
        self.assertIn(self.proj, b)
        self.assertIn("outside it", b.lower())
        self.assertIn("never push", b.lower())
        self.assertIn("DEV-REPORT", b)
        self.assertIn("iteration3-report.md", b)
        self.assertIn("Commit early", b)
        self.assertIn("30 minutes", b)
        self.assertIn("Implement feature X with unit tests.", b)
        self.assertTrue(os.path.isfile(d["brief_path"]))

        # Missing task file returns rc 2
        rc_bad, d_bad, _, _ = H.run_ctl_inproc(
            ["brief", self.proj, "--iteration", "3", "--task-file", os.path.join(self.root, "nope.md")],
            self.env,
        )
        self.assertEqual(rc_bad, 2)
        self.assertFalse(d_bad["ok"])

    def test_record_dispatch_and_deterministic_risk_hints(self):
        # High-risk paths: installer, guard, hooks, security, concurrency
        for path in (
            "install.ps1",
            "plugins/antigravity-dev/guard/AgyGuard.cs",
            "plugins/antigravity-dev/hooks/hooks.json",
            "docs/SECURITY.md",
            "src/concurrency/worker_pool.py",
        ):
            rc, d, so, _ = H.run_ctl_inproc([
                "record-dispatch", self.proj,
                "--iteration", "1",
                "--run-id", "rd-high",
                "--model", "claude-opus-5-5-medium",
                "--reason", "security-critical path",
                "--paths", path,
            ], self.env)
            self.assertEqual(rc, 0, so)
            self.assertEqual(d["dispatch"]["risk_class"], "high", path)

        # Even if declared low, high-risk path prevents downgrade
        rc, d_esc, so, _ = H.run_ctl_inproc([
            "record-dispatch", self.proj,
            "--iteration", "2",
            "--run-id", "rd-esc",
            "--model", "gemini-4-hydrogen-medium",
            "--reason", "default ladder",
            "--risk", "low",
            "--paths", "plugins/antigravity-dev/hooks/hooks.json",
        ], self.env)
        self.assertEqual(rc, 0, so)
        self.assertEqual(d_esc["dispatch"]["risk_class"], "high")

        # Medium-risk normal code path, Low-risk docs path
        rc, d_med, _, _ = H.run_ctl_inproc([
            "record-dispatch", self.proj,
            "--iteration", "3",
            "--run-id", "rd-med",
            "--model", "gemini-4-hydrogen-medium",
            "--reason", "standard python module",
            "--paths", "src/math_utils.py",
        ], self.env)
        self.assertEqual(rc, 0)
        self.assertEqual(d_med["dispatch"]["risk_class"], "medium")

        rc, d_low, _, _ = H.run_ctl_inproc([
            "record-dispatch", self.proj,
            "--iteration", "4",
            "--run-id", "rd-low",
            "--model", "gemini-4-hydrogen-low",
            "--reason", "docs only",
            "--paths", "README.md",
        ], self.env)
        self.assertEqual(rc, 0)
        self.assertEqual(d_low["dispatch"]["risk_class"], "low")

        tracker_txt = open(d_low["tracker_path"], encoding="utf-8").read()
        self.assertIn("## Dispatches", tracker_txt)
        self.assertIn("rd-high", tracker_txt)
        self.assertIn("claude-opus-5-5-medium", tracker_txt)
        self.assertIn("security-critical path", tracker_txt)
        self.assertIn("docs only", tracker_txt)


class SimulatedSkillLoopTests(unittest.TestCase):
    """SIMULATED: verify SKILL.md and loop.md adopt the streamlined O4 routine without weakening audit/token rules."""

    def test_skill_and_loop_have_streamlined_routine_and_invariants(self):
        skill = open(
            os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "SKILL.md"),
            encoding="utf-8",
        ).read()
        loop = open(
            os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "references", "loop.md"),
            encoding="utf-8",
        ).read()
        combined = skill + "\n" + loop
        for needle in (
            "preflight-all",
            "brief",
            "wait-run",
            "audit-pack",
            "--tests",
            "record-dispatch",
            "reads diffs",
            "re-runs tests independently",
            "total = input + output",
            "thinking",
        ):
            self.assertIn(needle, combined, needle)


if __name__ == "__main__":
    unittest.main()
