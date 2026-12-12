"""SIMULATED (fixtures only, zero network, zero model calls): Dashboard D1 telemetry tests."""

import ast
import csv
import glob
import hashlib
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

import helpers as H

TOOLS_DIR = os.path.join(H.PLUGIN_ROOT, "tools")
TELEMETRY_DIR = os.path.join(TOOLS_DIR, "telemetry")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from telemetry import analytics as tel_analytics  # noqa: E402
from telemetry import cli as tel_cli  # noqa: E402
from telemetry import ingest as tel_ingest  # noqa: E402
from telemetry import report as tel_report  # noqa: E402
from telemetry import schema as tel_schema  # noqa: E402


def _write_jsonl(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for item in items:
            if isinstance(item, str):
                fh.write(item + "\n")
            else:
                fh.write(json.dumps(item) + "\n")


class SimulatedTelemetrySchemaTests(unittest.TestCase):
    """SIMULATED: telemetry SQLite WAL schema, migrations, and stdlib-only checks."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tel-schema-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_telemetry_package_is_stdlib_only(self):
        stdlib = sys.stdlib_module_names
        py_files = glob.glob(os.path.join(TELEMETRY_DIR, "*.py"))
        self.assertTrue(py_files)
        for p in py_files:
            with open(p, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        top = a.name.split(".")[0]
                        self.assertIn(top, stdlib, f"{os.path.basename(p)} imports {top}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        continue
                    top = (node.module or "").split(".")[0]
                    self.assertIn(top, stdlib, f"{os.path.basename(p)} imports {top}")

    def test_wal_schema_tables_and_forward_migrations(self):
        db_path = os.path.join(self.tmp, "telemetry.db")
        conn = tel_schema.connect(db_path)
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")
            self.assertEqual(int(fk), 1)
            self.assertEqual(tel_schema.get_schema_version(conn), tel_schema.SCHEMA_VERSION)

            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            expected = {
                "schema_version",
                "projects",
                "sessions",
                "tasks",
                "iterations",
                "phase_events",
                "claude_responses",
                "dispatches",
                "agy_usage",
                "quota_snapshots",
                "test_runs",
                "test_run_parts",
                "test_failures",
                "findings",
                "interventions",
                "evidence",
                "ingest_cursors",
                "ingest_errors",
                "model_decisions",
                "activities",
            }
            self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")

            quota_cols = {r[1] for r in conn.execute("PRAGMA table_info(quota_snapshots)").fetchall()}
            self.assertNotIn("project", quota_cols)
            self.assertNotIn("project_id", quota_cols)

            disp_cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
            for col in ("guarded", "security_flag", "security_reason", "guard_ended_quality"):
                self.assertIn(col, disp_cols)

            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO projects (project_id, name, path_hash, redacted_path, quality) "
                    "VALUES ('p1', 'demo', 'p1', '<home>/demo', 'bogus_quality')"
                )

            # Idempotent re-migrate
            ver, applied = tel_schema.migrate(conn)
            self.assertEqual(ver, tel_schema.SCHEMA_VERSION)
            self.assertEqual(applied, [])

            # Forward migration v2 -> v3
            next_ver = tel_schema.SCHEMA_VERSION + 1

            def _mig_next(c):
                c.execute("CREATE TABLE IF NOT EXISTS migration_probe (id INTEGER PRIMARY KEY)")

            ver2, applied2 = tel_schema.migrate(
                conn,
                migrations=tel_schema.MIGRATIONS + ((next_ver, "test next", _mig_next),),
            )
            self.assertEqual(ver2, next_ver)
            self.assertEqual(applied2, [next_ver])
            self.assertEqual(tel_schema.get_schema_version(conn), next_ver)
        finally:
            conn.close()


class SimulatedTelemetryIngestAndReportTests(unittest.TestCase):
    """SIMULATED: fixture-only ingestion, deduplication, resume, reconciliation, privacy, and reporting."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="tel-suite-")
        self.data_dir = os.path.join(self.root, "data")
        self.runs_dir = os.path.join(self.root, "runs")
        self.guard_dir = os.path.join(self.root, "guard-runs")
        self.transcript_root = os.path.join(self.root, "transcripts")
        self.proj_a = os.path.join(self.root, "work", "proj-alpha")
        self.proj_b = os.path.join(self.root, "work", "proj-beta")
        self.proj_unreg = os.path.join(self.root, "work", "proj-unregistered")
        for p in (self.data_dir, self.runs_dir, self.guard_dir, self.transcript_root, self.proj_a, self.proj_b, self.proj_unreg):
            os.makedirs(p, exist_ok=True)
        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "schema": 1,
                    "projects": [
                        {"path": self.proj_a, "last_used_utc": "2026-12-11T10:00:00Z"},
                        {"path": self.proj_b, "last_used_utc": "2026-12-11T11:00:00Z"},
                    ],
                },
                fh,
            )
        self.db_path = os.path.join(self.data_dir, "telemetry.db")
        self.env = H.ctl_env(
            self.data_dir,
            extra={
                "AGYCTL_RUNS_DIR": self.runs_dir,
                "AGY_GUARD_STATE_DIR": self.guard_dir,
            },
        )

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_telemetry_cli(self, sub_args, env=None):
        p = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "telemetry"] + list(sub_args),
            env=env or self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        data = None
        try:
            data = json.loads(p.stdout)
        except ValueError:
            pass
        return p.returncode, data, p.stdout, p.stderr

    def test_request_id_dedupe_filtering_and_idempotent_double_ingest(self):
        # Multi-line response updates for req_1 (keep LAST usage; dedupe tool_use by id)
        # Fallback to message.id for msg_2; snake_case request_id for req_3;
        # Unregistered project session must be skipped.
        sess_a = os.path.join(self.transcript_root, "slug-a", "sess-a.jsonl")
        _write_jsonl(
            sess_a,
            [
                {"type": "user", "cwd": self.proj_a, "sessionId": "sess-a", "timestamp": "2026-12-11T10:00:00Z",
                 "message": {"role": "user", "content": "SECRET_USER_TEXT_DO_NOT_STORE"}},
                {
                    "type": "assistant",
                    "cwd": self.proj_a,
                    "sessionId": "sess-a",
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
                        "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "SECRET_INPUT"}}],
                    },
                },
                {
                    "type": "assistant",
                    "cwd": self.proj_a,
                    "sessionId": "sess-a",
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
                            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "SECRET_INPUT"}},
                            {"type": "tool_use", "id": "t2", "name": "Grep", "input": {"pattern": "SECRET_GREP"}},
                        ],
                    },
                },
                # Assistant without usage ignored
                {"type": "assistant", "cwd": self.proj_a, "sessionId": "sess-a", "requestId": "req_no_u",
                 "message": {"id": "msg_nu", "model": "claude-opus-5-5", "content": []}},
                # Fallback to message.id
                {
                    "type": "assistant",
                    "cwd": self.proj_a,
                    "sessionId": "sess-a",
                    "timestamp": "2026-12-11T10:01:00Z",
                    "message": {
                        "id": "msg_2",
                        "model": "claude-sonnet-5-5",
                        "usage": {"input_tokens": 4, "output_tokens": 35, "cache_read_input_tokens": 200,
                                  "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 15}},
                        "content": [{"type": "tool_use", "id": "t3", "name": "Bash"}],
                    },
                },
                # snake_case request_id
                {
                    "type": "assistant",
                    "cwd": self.proj_a,
                    "sessionId": "sess-a",
                    "timestamp": "2026-12-11T10:02:00Z",
                    "request_id": "req_3",
                    "message": {
                        "id": "msg_3",
                        "usage": {"input_tokens": 2, "output_tokens": 10, "output_tokens_details": {"thinking_tokens": 4}},
                    },
                },
            ],
        )

        # Unregistered project transcript must be ignored
        sess_unreg = os.path.join(self.transcript_root, "slug-unreg", "sess-unreg.jsonl")
        _write_jsonl(
            sess_unreg,
            [
                {
                    "type": "assistant",
                    "cwd": self.proj_unreg,
                    "sessionId": "sess-unreg",
                    "timestamp": "2026-12-11T10:05:00Z",
                    "requestId": "req_ignored",
                    "message": {"id": "m_ig", "model": "claude-opus-5-5", "usage": {"input_tokens": 999, "output_tokens": 999}},
                }
            ],
        )

        # Compare against agyctl measure on sess_a
        rc_m, dm, _, se_m = H.run_ctl_inproc(["measure", sess_a, "--json"], self.env)
        self.assertEqual(rc_m, 0, se_m)

        res1 = tel_ingest.ingest_all(
            self.db_path,
            data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir,
            guard_runs_dir=self.guard_dir,
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["rows_inserted"]["claude_responses"], 3)  # AUD-D1-01: 3 distinct rows, not 4 ops
        self.assertEqual(res1["rows_updated"]["claude_responses"], 0)
        self.assertEqual(res1["rows_unchanged"]["claude_responses"], 0)

        rep1, rc_r1 = tel_report.build_report(self.db_path)
        self.assertEqual(rc_r1, 0)
        gc = rep1["global"]["claude"]
        self.assertEqual(gc["responses"], 3)
        self.assertEqual(gc["responses"], dm["responses"])
        self.assertEqual(gc["input_tokens"], dm["input"])
        self.assertEqual(gc["output_tokens"], dm["output"])
        self.assertEqual(gc["thinking_tokens"], dm["thinking"])
        self.assertEqual(gc["cache_read_tokens"], dm["cache_read"])
        self.assertEqual(gc["cache_write_tokens"], dm["cache_write"])
        self.assertEqual(gc["cache_write_5m_tokens"], dm["cache_write_5m"])
        self.assertEqual(gc["cache_write_1h_tokens"], dm["cache_write_1h"])
        self.assertEqual(gc["tool_use_count"], dm["tool_calls"])
        self.assertEqual(gc["quality"], "measured")

        # Idempotent double ingest
        res2 = tel_ingest.ingest_all(
            self.db_path,
            data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir,
            guard_runs_dir=self.guard_dir,
        )
        self.assertEqual(res2["rows_inserted"]["claude_responses"], 0)
        self.assertEqual(res2["rows_updated"]["claude_responses"], 0)
        self.assertGreaterEqual(res2["files_skipped_unchanged"], 2)
        rep2, _ = tel_report.build_report(self.db_path)
        self.assertEqual(rep1["global"], rep2["global"])
        self.assertEqual(rep1["projects"], rep2["projects"])

        # Never stored message text or tool inputs
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            raw_dump = json.dumps([
                [tuple(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
                for t in ("claude_responses", "sessions", "projects", "ingest_cursors")
            ])
            self.assertNotIn("SECRET_USER_TEXT_DO_NOT_STORE", raw_dump)
            self.assertNotIn("SECRET_INPUT", raw_dump)
            self.assertNotIn("SECRET_GREP", raw_dump)
        finally:
            conn.close()

    def test_interrupted_ingest_partial_last_line_resumes_without_loss_or_duplication(self):
        jl = os.path.join(self.transcript_root, "resume.jsonl")
        line1 = json.dumps({
            "type": "assistant",
            "cwd": self.proj_a,
            "sessionId": "sess-resume",
            "timestamp": "2026-12-11T10:10:00Z",
            "requestId": "req_r1",
            "message": {
                "id": "m_r1",
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 10, "output_tokens": 20, "output_tokens_details": {"thinking_tokens": 5}},
                "content": [{"type": "tool_use", "id": "tool_a", "name": "Read"}],
            },
        })
        line2_full = json.dumps({
            "type": "assistant",
            "cwd": self.proj_a,
            "sessionId": "sess-resume",
            "timestamp": "2026-12-11T10:10:05Z",
            "requestId": "req_r1",
            "message": {
                "id": "m_r1",
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 10, "output_tokens": 75, "output_tokens_details": {"thinking_tokens": 15}},
                "content": [
                    {"type": "tool_use", "id": "tool_a", "name": "Read"},
                    {"type": "tool_use", "id": "tool_b", "name": "Grep"},
                ],
            },
        })
        line3 = json.dumps({
            "type": "assistant",
            "cwd": self.proj_a,
            "sessionId": "sess-resume",
            "timestamp": "2026-12-11T10:11:00Z",
            "requestId": "req_r2",
            "message": {
                "id": "m_r2",
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 5, "output_tokens": 25},
                "content": [{"type": "tool_use", "id": "tool_c", "name": "Bash"}],
            },
        })
        split_at = len(line2_full) // 2
        # Write line1 + partial first half of line2 (NO trailing newline)
        with open(jl, "wb") as fh:
            fh.write((line1 + "\n" + line2_full[:split_at]).encode("utf-8"))

        res1 = tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir, transcript_roots=[self.transcript_root]
        )
        self.assertEqual(res1["malformed_lines"], 0)  # partial line is NOT counted malformed
        self.assertEqual(res1["rows_inserted"]["claude_responses"], 1)

        rep1, _ = tel_report.build_report(self.db_path)
        self.assertEqual(rep1["global"]["claude"]["responses"], 1)
        self.assertEqual(rep1["global"]["claude"]["output_tokens"], 20)
        self.assertEqual(rep1["global"]["claude"]["tool_use_count"], 1)

        # Complete line2 and append line3
        with open(jl, "ab") as fh:
            fh.write((line2_full[split_at:] + "\n" + line3 + "\n").encode("utf-8"))

        res2 = tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir, transcript_roots=[self.transcript_root]
        )
        self.assertEqual(res2["malformed_lines"], 0)
        self.assertEqual(res2["rows_inserted"]["claude_responses"], 1)  # req_r2
        self.assertEqual(res2["rows_updated"]["claude_responses"], 1)   # req_r1

        rep2, _ = tel_report.build_report(self.db_path)
        self.assertEqual(rep2["global"]["claude"]["responses"], 2)
        self.assertEqual(rep2["global"]["claude"]["input_tokens"], 15)   # 10 + 5
        self.assertEqual(rep2["global"]["claude"]["output_tokens"], 100)  # 75 + 25
        self.assertEqual(rep2["global"]["claude"]["thinking_tokens"], 15)
        self.assertEqual(rep2["global"]["claude"]["tool_use_count"], 3)  # tool_a, tool_b, tool_c

    def test_guard_vs_wrapper_disagreement_and_thinking_not_double_counted(self):
        out_p = os.path.join(self.runs_dir, "run-dis-1.out")
        with open(out_p, "w", encoding="utf-8") as fh:
            json.dump({
                "status": "SUCCESS",
                "model": "gemini-4-hydrogen-medium",
                "response": "NEVER_STORE_RESPONSE_TEXT",
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 250,
                    "thinking_tokens": 40,
                    "cache_read_input_tokens": 500,
                    "total_tokens": 390,  # includes thinking -> mismatch vs 100+250=350
                },
            }, fh)

        # Wrapper claims finished early with exit_code=None
        with open(os.path.join(self.runs_dir, "run-dis-1.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "run_id": "run-dis-1",
                "pid": 77100,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "secret prompt"],
                "cwd": self.proj_a,
                "model": "gemini-4-hydrogen-medium",
                "state": "finished",
                "verdict": "finished",
                "exit_code": None,
                "started_at": "2026-12-11T10:00:00Z",
                "ended_at": "2026-12-11T10:02:00Z",
                "stdout_path": out_p,
            }, fh)

        # Guard says exited 10 minutes later with exit_code=1
        with open(os.path.join(self.guard_dir, "77100.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 77100,
                "child_pid": 77101,
                "run_id": "run-dis-1",
                "cwd": self.proj_a,
                "state": "exited",
                "exit_code": 1,
                "started_utc": "2026-12-11T10:00:00Z",
                "ended_utc": "2026-12-11T10:12:00Z",
                "wrapper": "agent-delegation",
            }, fh)

        # Clean matching run without disagreement
        with open(os.path.join(self.runs_dir, "run-ok-2.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "run_id": "run-ok-2",
                "pid": 77200,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "hi"],
                "cwd": self.proj_b,
                "model": "gemini-4-hydrogen-high",
                "state": "finished",
                "exit_code": 0,
                "started_at": "2026-12-11T11:00:00Z",
                "ended_at": "2026-12-11T11:01:00Z",
            }, fh)
        with open(os.path.join(self.guard_dir, "77200.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 77200,
                "run_id": "run-ok-2",
                "cwd": self.proj_b,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T11:00:00Z",
                "ended_utc": "2026-12-11T11:01:01Z",
            }, fh)

        res = tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir, runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir
        )
        self.assertEqual(res["rows_inserted"]["dispatches"], 2)  # 2 distinct dispatches (not 4 ops)
        self.assertEqual(res["rows_updated"]["dispatches"], 0)
        self.assertEqual(res["rows_inserted"]["agy_usage"], 1)

        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            d1 = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-dis-1'").fetchone()
            self.assertEqual(d1["disagreement_flag"], 1)
            self.assertEqual(d1["time_source"], "guard")
            self.assertEqual(d1["guard_exit_code"], 1)
            self.assertEqual(d1["guard_duration_s"], 720.0)
            self.assertEqual(d1["wrapper_argv0"], "agy-guard.exe")
            self.assertEqual(d1["quality"], "measured")

            d2 = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-ok-2'").fetchone()
            self.assertEqual(d2["disagreement_flag"], 0)

            u1 = conn.execute("SELECT * FROM agy_usage WHERE dispatch_id = ?", (d1["dispatch_id"],)).fetchone()
            self.assertEqual(u1["input_tokens"], 100)
            self.assertEqual(u1["output_tokens"], 250)
            self.assertEqual(u1["thinking_tokens"], 40)
            self.assertEqual(u1["computed_total_tokens"], 350)  # thinking NEVER added
            self.assertEqual(u1["reported_total_tokens"], 390)
            self.assertEqual(u1["total_mismatch"], 1)
            self.assertEqual(u1["quality"], "reported")
        finally:
            conn.close()

        rep, _ = tel_report.build_report(self.db_path)
        self.assertEqual(rep["global"]["dispatches"]["total"], 2)
        self.assertEqual(rep["global"]["dispatches"]["disagreements"], 1)
        self.assertEqual(rep["global"]["dispatches"]["by_guard_state"], {"exited": 2})
        self.assertEqual(rep["global"]["agy"]["computed_total_tokens"], 350)
        self.assertEqual(rep["global"]["agy"]["thinking_tokens"], 40)

    def test_quota_not_duplicated_across_two_projects_and_activities_ingested(self):
        # Two project state files sharing an identical account-wide usage snapshot timestamp+pool,
        # plus O4 dispatch records and model-stats.json
        shared_snap = {
            "1": {
                "before": {
                    "utc": "2026-12-11T12:00:00Z",
                    "status": "known",
                    "pools": {
                        "Gemini Models": {"weekly": 0.90, "5h": 0.80},
                        "Claude and GPT models": {"weekly": 0.95, "5h": 0.99},
                    },
                }
            }
        }
        for idx, proj in enumerate((self.proj_a, self.proj_b), 1):
            wf = os.path.join(proj, ".agent-runs", "antigravity-dev")
            os.makedirs(wf, exist_ok=True)
            with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "schema": 1,
                    "project": proj,
                    "iteration": idx,
                    "usage_snapshots": shared_snap,
                    "dispatches": [
                        {
                            "utc": f"2026-12-11T12:0{idx}:00Z",
                            "iteration": idx,
                            "run_id": f"o4-run-{idx}",
                            "model": "gemini-4-hydrogen-high",
                            "selection_reason": "complexity=complex, risk=high",
                            "risk_class": "high" if idx == 1 else "low",
                        }
                    ],
                }, fh)

        with open(os.path.join(self.data_dir, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "pools": {
                    "Gemini Models": {
                        "blocked": True,
                        "recorded_utc": "2026-12-11T12:30:00Z",
                        "reset_utc": "2026-12-11T17:00:00Z",
                    }
                },
                "history": [],
            }, fh)

        with open(os.path.join(self.data_dir, "model-stats.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "by_model_category": {
                    "gemini-4-hydrogen-medium::bugfix": {
                        "model": "gemini-4-hydrogen-medium",
                        "category": "bugfix",
                        "runs": 3,
                        "passes": 3,
                        "fails": 0,
                        "tokens": {"input_tokens": 100, "output_tokens": 50, "thinking_tokens": 10, "total_tokens": 150},
                    }
                }
            }, fh)

        tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir)
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            # 2 pools from shared usage_snapshot (NOT 4!) + 1 from quota.json = 3 rows
            q_cnt = conn.execute("SELECT COUNT(*) FROM quota_snapshots").fetchone()[0]
            self.assertEqual(q_cnt, 3)

            acts = conn.execute("SELECT * FROM activities ORDER BY activity_id").fetchall()
            self.assertEqual(len(acts), 3)  # 1 model_stats + 2 o4_dispatch
            reasons = {a["selection_reason"] for a in acts if a["source_kind"] == "o4_dispatch"}
            self.assertIn("complexity=complex, risk=high", reasons)
        finally:
            conn.close()

        rep, _ = tel_report.build_report(self.db_path)
        self.assertEqual(len(rep["projects"]), 2)
        for p in rep["projects"]:
            self.assertNotIn("quota", p)
        latest_pools = {q["pool"]: q for q in rep["global"]["quota"]["latest"]}
        self.assertEqual(set(latest_pools.keys()), {"Gemini Models", "Claude and GPT models"})
        self.assertTrue(latest_pools["Gemini Models"]["blocked"])

    def test_no_secret_or_home_path_in_db_and_malformed_lines_counted(self):
        fake_user = "CanaryUser99"
        fake_home = os.path.join(self.root, "Users", fake_user)
        fake_proj = os.path.join(fake_home, "repos", "canary-app")
        os.makedirs(fake_proj, exist_ok=True)
        # Runtime-assembled canary secrets (never literal in source)
        canary_ant = "sk-" + "ant-api03-CanarySecretValue12345"
        canary_ghp = "gh" + "p_CanaryGitHubToken1234567890abcd"
        canary_g = "AI" + "zaSyCanaryGoogleApiKey123456789"

        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": fake_proj}]}, fh)

        jl = os.path.join(self.transcript_root, "canary.jsonl")
        _write_jsonl(
            jl,
            [
                "{broken json line",
                "[1, 2, 3]",
                {
                    "type": "assistant",
                    "cwd": fake_proj,
                    "sessionId": "sess-canary",
                    "timestamp": "2026-12-11T10:00:00Z",
                    "requestId": "req_canary",
                    "message": {
                        "id": "m_c",
                        "model": "claude-opus-5-5",
                        "usage": {"input_tokens": 5, "output_tokens": 10},
                        "content": [
                            {"type": "text", "text": f"leak {canary_ant} {fake_home}"},
                            {"type": "tool_use", "id": "tc1", "name": "Bash", "input": {"command": f"echo {canary_ghp}"}},
                        ],
                    },
                },
            ],
        )

        # Malformed wrapper json + state with canary in selection_reason
        with open(os.path.join(self.runs_dir, "bad.json"), "w", encoding="utf-8") as fh:
            fh.write("{not valid")
        wf = os.path.join(fake_proj, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": fake_proj,
                "dispatches": [{
                    "utc": "2026-12-11T10:05:00Z",
                    "iteration": 1,
                    "model": "gemini-4-hydrogen-medium",
                    "selection_reason": f"reason with {canary_g} and {fake_home}",
                    "risk_class": "medium",
                }],
            }, fh)

        env = H.clean_env({
            "AGYCTL_TEST": "1",
            "AGYCTL_DATA_DIR": self.data_dir,
            "AGYCTL_RUNS_DIR": self.runs_dir,
            "AGY_GUARD_STATE_DIR": self.guard_dir,
            "AGYCTL_FAKE_REG_JSON": json.dumps({"hkcu": {}, "hklm": {}}),
            "USERPROFILE": fake_home,
            "HOME": fake_home,
            "USERNAME": fake_user,
        })

        rc_ing, d_ing, so_ing, se_ing = self._run_telemetry_cli(
            ["ingest", "--transcript-root", self.transcript_root, "--json"], env=env
        )
        self.assertEqual(rc_ing, 0, (so_ing, se_ing))
        self.assertTrue(d_ing["ok"])
        self.assertEqual(d_ing["malformed_lines"], 2)
        self.assertEqual(d_ing["malformed_files"], 1)

        rc_rep, d_rep, so_rep, se_rep = self._run_telemetry_cli(["report", "--json"], env=env)
        self.assertEqual(rc_rep, 0, (so_rep, se_rep))
        rc_wh, d_wh, so_wh, se_wh = self._run_telemetry_cli(["where", "--json"], env=env)
        self.assertEqual(rc_wh, 0, (so_wh, se_wh))

        # Scan every table in telemetry.db AND CLI outputs for any canary string
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            tables = [
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            ]
            db_blob = json.dumps([
                [tuple(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
                for t in tables
            ])
        finally:
            conn.close()

        for blob_name, blob in (("db", db_blob), ("ingest_out", so_ing), ("report_out", so_rep), ("where_out", so_wh)):
            for needle in (canary_ant, canary_ghp, canary_g, fake_home, fake_home.replace("\\", "/"), fake_user):
                self.assertNotIn(needle.lower(), blob.lower(), f"{blob_name} leaked {needle}")

    def test_network_blocked_during_ingest_and_report_and_cli_text_labels(self):
        jl = os.path.join(self.transcript_root, "net.jsonl")
        _write_jsonl(
            jl,
            [{
                "type": "assistant",
                "cwd": self.proj_a,
                "sessionId": "sess-net",
                "timestamp": "2026-12-11T10:00:00Z",
                "requestId": "req_net",
                "message": {"id": "mn", "model": "claude-opus-5-5", "usage": {"input_tokens": 3, "output_tokens": 7}},
            }],
        )

        def _deny_net(*_a, **_kw):
            raise AssertionError("network call attempted during telemetry ingest/report")

        orig_socket = socket.socket
        orig_create = socket.create_connection
        socket.socket = _deny_net
        socket.create_connection = _deny_net
        try:
            res = tel_ingest.ingest_all(
                self.db_path,
                data_dir=self.data_dir,
                transcript_roots=[self.transcript_root],
                runs_dir=self.runs_dir,
                guard_runs_dir=self.guard_dir,
            )
            self.assertTrue(res["ok"])
            rep, rc = tel_report.build_report(self.db_path)
            self.assertEqual(rc, 0)
            txt = tel_report.format_report_text(rep)
            self.assertIn("[quality=measured]", txt)
            self.assertIn("Global:", txt)
            self.assertIn("Projects (2):", txt)
        finally:
            socket.socket = orig_socket
            socket.create_connection = orig_create

        # Verify --db override works via CLI in text mode too
        custom_db = os.path.join(self.root, "custom", "custom.db")
        rc_i, _, so_i, se_i = self._run_telemetry_cli(
            ["ingest", "--db", custom_db, "--transcript-root", self.transcript_root]
        )
        self.assertEqual(rc_i, 0, (so_i, se_i))
        self.assertTrue(os.path.isfile(custom_db))
        rc_r, _, so_r, se_r = self._run_telemetry_cli(["report", "--db", custom_db])
        self.assertEqual(rc_r, 0, (so_r, se_r))
        self.assertIn("[quality=measured]", so_r)
        rc_w, _, so_w, se_w = self._run_telemetry_cli(["where", "--db", custom_db])
        self.assertEqual(rc_w, 0, (so_w, se_w))
        self.assertIn(f"schema_version={tel_schema.SCHEMA_VERSION}", so_w)

    def test_aud_d1_01_row_counters_inserted_updated_unchanged(self):
        # Touch mtime on state.json with identical content -> rows_unchanged;
        # then modify a dispatch/snapshot -> rows_updated; add a new one -> rows_inserted.
        wf = os.path.join(self.proj_a, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        state_path = os.path.join(wf, "state.json")
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": self.proj_a,
                "usage_snapshots": {
                    "1": {"before": {"utc": "2026-12-11T10:00:00Z", "pools": {"Gemini Models": {"weekly": 0.9, "5h": 0.8}}}}
                },
            }, fh)

        r1 = tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir)
        self.assertEqual(r1["rows_inserted"]["projects"], 2)
        self.assertEqual(r1["rows_inserted"]["quota_snapshots"], 1)
        self.assertEqual(r1["totals"]["updated"], 0)

        # Bump mtime with same content -> projects & quota_snapshots touched are counted unchanged
        st = os.stat(state_path)
        os.utime(state_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        r2 = tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir)
        self.assertEqual(r2["rows_inserted"]["quota_snapshots"], 0)
        self.assertEqual(r2["rows_updated"]["quota_snapshots"], 0)
        self.assertEqual(r2["rows_unchanged"]["quota_snapshots"], 1)

        # Update existing quota snapshot + insert a new one
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": self.proj_a,
                "usage_snapshots": {
                    "1": {
                        "before": {"utc": "2026-12-11T10:00:00Z", "pools": {"Gemini Models": {"weekly": 0.85, "5h": 0.75}}},
                        "after": {"utc": "2026-12-11T10:05:00Z", "pools": {"Gemini Models": {"weekly": 0.84, "5h": 0.74}}},
                    }
                },
            }, fh)
        r3 = tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir)
        self.assertEqual(r3["rows_updated"]["quota_snapshots"], 1)
        self.assertEqual(r3["rows_inserted"]["quota_snapshots"], 1)

    def test_aud_d1_02_unguarded_and_unverified_dispatches(self):
        # 1) Unguarded run: wrapper argv0=agy.exe, state='killed', no guard record
        with open(os.path.join(self.runs_dir, "run-unguarded.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-unguarded",
                "pid": 3005,
                "argv": [r"C:\Program Files\agy\agy.exe", "--print", "task"],
                "cwd": self.proj_a,
                "model": "gemini-4-hydrogen-high",
                "state": "killed",
                "exit_code": -1,
                "started_at": "2026-12-11T14:19:40Z",
                "ended_at": "2026-12-11T14:20:40Z",
            }, fh)

        # 2) Guarded argv0 without guard record: wrapper state='finished' -> authoritative_status='unverified'
        with open(os.path.join(self.runs_dir, "run-no-guard.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-no-guard",
                "pid": 3006,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "task"],
                "cwd": self.proj_a,
                "model": "gemini-4-hydrogen-medium",
                "state": "finished",
                "exit_code": 0,
                "started_at": "2026-12-11T14:25:00Z",
                "ended_at": "2026-12-11T14:26:00Z",
            }, fh)

        # 3) Unknown argv0 without guard record -> guarded IS NULL, authoritative_status='unverified'
        with open(os.path.join(self.runs_dir, "run-unknown-argv.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-unknown-argv",
                "pid": 3007,
                "cwd": self.proj_a,
                "state": "killed",
                "started_at": "2026-12-11T14:30:00Z",
            }, fh)

        # 4) Properly guarded run with guard record
        with open(os.path.join(self.runs_dir, "run-guarded-ok.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-guarded-ok",
                "pid": 3008,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "task"],
                "cwd": self.proj_a,
                "state": "finished",
                "exit_code": 0,
                "started_at": "2026-12-11T14:35:00Z",
                "ended_at": "2026-12-11T14:36:00Z",
            }, fh)
        with open(os.path.join(self.guard_dir, "3008.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 3008,
                "run_id": "run-guarded-ok",
                "cwd": self.proj_a,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T14:35:00Z",
                "ended_utc": "2026-12-11T14:36:00Z",
            }, fh)

        res = tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir, runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir
        )
        self.assertEqual(res["rows_inserted"]["dispatches"], 4)

        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            u = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-unguarded'").fetchone()
            self.assertEqual(u["guarded"], 0)
            self.assertEqual(u["authoritative_status"], "unguarded")
            self.assertEqual(u["security_flag"], 1)
            self.assertEqual(u["wrapper_state"], "killed")
            self.assertEqual(u["wrapper_quality"], "reported")
            self.assertEqual(u["quality"], "reported")

            ng = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-no-guard'").fetchone()
            self.assertEqual(ng["guarded"], 1)
            self.assertEqual(ng["authoritative_status"], "unverified")
            self.assertEqual(ng["security_flag"], 0)
            self.assertEqual(ng["wrapper_state"], "finished")
            self.assertEqual(ng["quality"], "reported")

            unk = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-unknown-argv'").fetchone()
            self.assertIsNone(unk["guarded"])
            self.assertEqual(unk["authoritative_status"], "unverified")
            self.assertEqual(unk["wrapper_state"], "killed")
            self.assertEqual(unk["quality"], "reported")

            ok = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-guarded-ok'").fetchone()
            self.assertEqual(ok["guarded"], 1)
            self.assertEqual(ok["authoritative_status"], "exited")
            self.assertEqual(ok["security_flag"], 0)
            self.assertEqual(ok["quality"], "measured")
        finally:
            conn.close()

    def test_aud_d1_03_guard_090_estimated_end_time_from_mtime(self):
        import datetime

        g_old = os.path.join(self.guard_dir, "9001.json")
        with open(g_old, "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9001,
                "run_id": "run-090-legacy",
                "cwd": self.proj_a,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T09:00:00Z",
            }, fh)
        # Set file mtime explicitly to 2026-12-11T09:05:30Z (330s later)
        mtime_epoch = datetime.datetime(2026, 12, 11, 9, 5, 30, tzinfo=datetime.timezone.utc).timestamp()
        os.utime(g_old, (mtime_epoch, mtime_epoch))

        # Active running guard without ended_utc must remain unavailable
        g_run = os.path.join(self.guard_dir, "9002.json")
        with open(g_run, "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9002,
                "run_id": "run-still-running",
                "cwd": self.proj_a,
                "state": "running",
                "started_utc": "2026-12-11T09:10:00Z",
            }, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir, guard_runs_dir=self.guard_dir
        )
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            d_old = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-090-legacy'").fetchone()
            self.assertEqual(d_old["guard_ended_utc"], "2026-12-11T09:05:30Z")
            self.assertAlmostEqual(d_old["guard_duration_s"], 330.0, places=2)
            self.assertEqual(d_old["guard_ended_quality"], "estimated")
            self.assertEqual(d_old["authoritative_status"], "exited")

            d_run = conn.execute("SELECT * FROM dispatches WHERE run_id = 'run-still-running'").fetchone()
            self.assertIsNone(d_run["guard_ended_utc"])
            self.assertIsNone(d_run["guard_duration_s"])
            self.assertEqual(d_run["guard_ended_quality"], "unavailable")
            self.assertEqual(d_run["authoritative_status"], "running")
        finally:
            conn.close()

    def test_aud_d1_04_malformed_files_listed_and_stored_in_ingest_errors(self):
        bad_wrap = os.path.join(self.runs_dir, "broken-wrapper.json")
        with open(bad_wrap, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        bad_guard = os.path.join(self.guard_dir, "broken-guard.json")
        with open(bad_guard, "w", encoding="utf-8") as fh:
            fh.write("[1, 2, 3]")

        rc, d_ing, so, se = self._run_telemetry_cli(
            ["ingest", "--transcript-root", self.transcript_root, "--json"]
        )
        self.assertEqual(rc, 0, (so, se))
        self.assertEqual(d_ing["malformed_files"], 2)
        details = d_ing["malformed_file_details"]
        self.assertEqual(len(details), 2)
        by_name = {item["name"]: item for item in details}
        self.assertIn("broken-wrapper.json", by_name)
        self.assertIn("broken-guard.json", by_name)
        self.assertIn("JSON", by_name["broken-wrapper.json"]["reason"])
        self.assertIn("object", by_name["broken-guard.json"]["reason"])

        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            err_rows = conn.execute("SELECT * FROM ingest_errors ORDER BY file_name").fetchall()
            self.assertEqual(len(err_rows), 2)
            self.assertEqual([r["file_name"] for r in err_rows], ["broken-guard.json", "broken-wrapper.json"])
        finally:
            conn.close()

        # Fixing broken-guard.json clears its error row on re-ingest
        with open(bad_guard, "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 5555,
                "run_id": "run-fixed",
                "cwd": self.proj_a,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T10:00:00Z",
                "ended_utc": "2026-12-11T10:01:00Z",
            }, fh)
        res2 = tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir, runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir
        )
        self.assertEqual(res2["malformed_files"], 0)
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            err_rows = conn.execute("SELECT * FROM ingest_errors").fetchall()
            self.assertEqual(len(err_rows), 1)
            self.assertEqual(err_rows[0]["file_name"], "broken-wrapper.json")
        finally:
            conn.close()

    def test_aud_d3_01_reset_times_and_live_snapshot(self):
        # quota.json with separate weekly & 5h reset_time + state.json usage_snapshots with reset fields
        with open(os.path.join(self.data_dir, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "pools": {
                    "Gemini Models": {
                        "recorded_utc": "2026-12-10T23:45:00Z",
                        "weekly": {"remaining_fraction": 0.798, "reset_time": "2026-12-17T00:00:00Z"},
                        "5h": {"remaining_fraction": 0.62, "reset_time": "2026-12-11T04:15:00Z"},
                    }
                }
            }, fh)
        wf = os.path.join(self.proj_a, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": self.proj_a,
                "usage_snapshots": {
                    "1": {
                        "before": {
                            "utc": "2026-12-11T08:00:00Z",
                            "pools": {
                                "Claude and GPT models": {
                                    "weekly": 0.91,
                                    "5h": 0.88,
                                    "weekly_reset_utc": "2026-12-18T00:00:00Z",
                                    "h5_reset_utc": "2026-12-11T13:00:00Z",
                                }
                            },
                        }
                    }
                },
            }, fh)

        tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir)
        rep, rc = tel_report.build_report(self.db_path)
        self.assertEqual(rc, 0)
        by_pool = {q["pool"]: q for q in rep["global"]["quota"]["latest"]}
        self.assertEqual(by_pool["Gemini Models"]["weekly_reset_utc"], "2026-12-17T00:00:00Z")
        self.assertEqual(by_pool["Gemini Models"]["h5_reset_utc"], "2026-12-11T04:15:00Z")
        self.assertEqual(by_pool["Claude and GPT models"]["weekly_reset_utc"], "2026-12-18T00:00:00Z")
        self.assertEqual(by_pool["Claude and GPT models"]["h5_reset_utc"], "2026-12-11T13:00:00Z")

        # Live snapshot recorded with quality='measured'
        tel_ingest.record_live_usage_snapshot(
            self.db_path,
            {
                "status": "known",
                "fetched_utc": "2026-12-11T15:00:00Z",
                "pools": {
                    "Gemini Models": {
                        "status": "known",
                        "weekly": {"remaining_fraction": 0.47, "reset_time": "2026-12-17T00:00:00Z"},
                        "5h": {"remaining_fraction": 0.55, "reset_time": "2026-12-11T19:00:00Z"},
                    }
                },
            },
        )
        rep2, _ = tel_report.build_report(self.db_path)
        gem = {q["pool"]: q for q in rep2["global"]["quota"]["latest"]}["Gemini Models"]
        self.assertAlmostEqual(gem["weekly_remaining"], 0.47, places=3)
        self.assertEqual(gem["quality"], "measured")
        self.assertEqual(gem["h5_reset_utc"], "2026-12-11T19:00:00Z")

    def test_aud_d3_02_utility_classification_and_guard_only_guarded(self):
        # Guard-only utility calls (no wrapper record)
        for idx, (pid, args_prev) in enumerate([
            (7001, "-p /usage --output-format json"),
            (7002, "usage --json"),
            (7003, "models"),
            (7004, "--version"),
            (7005, "--help"),
        ]):
            with open(os.path.join(self.guard_dir, f"{pid}.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "guard_pid": pid,
                    "cwd": self.proj_a,
                    "args_preview": args_prev,
                    "state": "exited",
                    "exit_code": 0,
                    "started_utc": f"2026-12-11T10:0{idx}:00Z",
                    "ended_utc": f"2026-12-11T10:0{idx}:06Z",
                }, fh)

        # Guard-only real dispatch whose prompt mentions 'usage' and 'models'
        with open(os.path.join(self.guard_dir, "7010.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 7010,
                "run_id": "run-guard-only-real",
                "cwd": self.proj_a,
                "args_preview": '--print "Fix usage and models tests" --output-format json',
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T10:10:00Z",
                "ended_utc": "2026-12-11T10:12:00Z",
            }, fh)

        # Wrapper + utility stdout (must be excluded from agy token analytics)
        out_util = os.path.join(self.runs_dir, "run-util-wrap.out")
        with open(out_util, "w", encoding="utf-8") as fh:
            json.dump({"model": "gemini-4-hydrogen-low", "usage": {"input_tokens": 5000, "output_tokens": 9000, "total_tokens": 14000}}, fh)
        with open(os.path.join(self.runs_dir, "run-util-wrap.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-util-wrap",
                "pid": 7020,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "usage", "--json"],
                "cwd": self.proj_a,
                "state": "finished",
                "exit_code": 0,
                "started_at": "2026-12-11T10:15:00Z",
                "ended_at": "2026-12-11T10:15:05Z",
                "stdout_path": out_util,
            }, fh)

        tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir, runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir)
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            rows = conn.execute("SELECT guard_pid, dispatch_kind, guarded FROM dispatches ORDER BY guard_pid").fetchall()
            by_pid = {r["guard_pid"]: (r["dispatch_kind"], r["guarded"]) for r in rows}
            for pid in (7001, 7002, 7003, 7004, 7005):
                self.assertEqual(by_pid[pid], ("utility", 1), f"pid={pid}")
            self.assertEqual(by_pid[7010], ("dispatch", 1))
            self.assertEqual(by_pid[7020], ("utility", 1))
        finally:
            conn.close()

        rep, _ = tel_report.build_report(self.db_path)
        self.assertEqual(rep["global"]["dispatches"]["total"], 1)
        self.assertEqual(rep["global"]["dispatches"]["utility_calls"], 6)
        self.assertEqual(rep["global"]["agy"]["runs_with_usage"], 0)
        self.assertEqual(rep["global"]["agy"]["output_tokens"], 0)

    def test_aud_d3_04_duplicate_project_name_disambiguation_and_empty_flag(self):
        # Three distinct projects with identical directory basename 'py_feat_1-A-1'
        dup_paths = [
            os.path.join(self.root, "ws1", "py_feat_1-A-1"),
            os.path.join(self.root, "ws2", "py_feat_1-A-1"),
            os.path.join(self.root, "ws3", "py_feat_1-A-1"),
        ]
        for dp in dup_paths:
            os.makedirs(dp, exist_ok=True)
        # Put a dispatch on ws1 only so ws2/ws3 remain empty
        with open(os.path.join(self.guard_dir, "8001.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 8001,
                "run_id": "run-dup-1",
                "cwd": dup_paths[0],
                "args_preview": "--print fix",
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T11:00:00Z",
                "ended_utc": "2026-12-11T11:01:00Z",
            }, fh)

        tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir, projects=dup_paths, guard_runs_dir=self.guard_dir)
        rep, _ = tel_report.build_report(self.db_path)
        dup_projs = [p for p in rep["projects"] if p["name"] == "py_feat_1-A-1"]
        self.assertEqual(len(dup_projs), 3)
        disp_names = [p["display_name"] for p in dup_projs]
        self.assertEqual(len(set(disp_names)), 3, "Duplicate project names must be uniquely disambiguated")
        for p in dup_projs:
            self.assertIn(p["project_id"][:6], p["display_name"])
        by_hash = {p["project_id"]: p for p in dup_projs}
        self.assertTrue(by_hash[tel_report.project_hash(dup_paths[0])]["has_data"])
        self.assertFalse(by_hash[tel_report.project_hash(dup_paths[1])]["has_data"])
        self.assertFalse(by_hash[tel_report.project_hash(dup_paths[2])]["has_data"])

    def _seed_d4_fixture(self):
        # Canaries: real USERPROFILE + synthetic Users path + secret tokens
        home_canary = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        synth_user_canary = "C:\\" + "Users\\CanaryPerson99\\secret-repo"
        sec_canaries = [
            "sk-" + "ant-CANARYSECRET99999999",
            "gh" + "p_CANARYGITHUBTOKEN99999999",
            "AI" + "zaSyCANARYGOOGLEAPIKEY99999",
        ]

        # Transcript records across UTC dates:
        # 2026-11-30T23:30:00Z (outside Dec month, inside all)
        # 2026-12-06T23:30:00Z (Sunday: outside Mon Dec 7 week, inside Dec month)
        # 2026-12-10T23:30:00Z (inside week, outside Dec 11 day even though +05:00 would be Dec 11!)
        # 2026-12-11T00:05:00Z (inside Dec 11 UTC day)
        sess_a = os.path.join(self.transcript_root, "slug-a", "sess-d4.jsonl")
        _write_jsonl(
            sess_a,
            [
                {
                    "type": "assistant", "cwd": self.proj_a, "sessionId": "sess-d4",
                    "timestamp": "2026-11-30T23:30:00Z", "requestId": "req_nov",
                    "message": {"id": "m_nov", "model": "claude-opus-5-5", "usage": {"input_tokens": 10, "output_tokens": 100, "cache_read_input_tokens": 50}},
                },
                {
                    "type": "assistant", "cwd": self.proj_a, "sessionId": "sess-d4",
                    "timestamp": "2026-12-06T23:30:00Z", "requestId": "req_sun",
                    "message": {"id": "m_sun", "model": "claude-opus-5-5", "usage": {"input_tokens": 10, "output_tokens": 200, "cache_read_input_tokens": 60}},
                },
                {
                    "type": "assistant", "cwd": self.proj_a, "sessionId": "sess-d4",
                    "timestamp": "2026-12-10T23:30:00Z", "requestId": "req_thu_late",
                    "message": {"id": "m_thu", "model": "claude-sonnet-5-5", "usage": {"input_tokens": 10, "output_tokens": 300, "cache_read_input_tokens": 70}},
                },
                {
                    "type": "assistant", "cwd": self.proj_a, "sessionId": "sess-d4",
                    "timestamp": "2026-12-11T00:05:00Z", "requestId": "req_fri_early",
                    "message": {
                        "id": "m_fri", "model": "claude-opus-5-5",
                        "usage": {
                            "input_tokens": 20, "output_tokens": 400,
                            "output_tokens_details": {"thinking_tokens": 50},
                            "cache_read_input_tokens": 800,
                            "cache_creation_input_tokens": 40,
                            "cache_creation": {"ephemeral_5m_input_tokens": 25, "ephemeral_1h_input_tokens": 15},
                        },
                    },
                },
            ],
        )

        # Dispatch 1 (Dec 11 01:10-01:20Z, single non-overlapping run between quota snaps 01:00 and 01:30 -> attributable)
        out1 = os.path.join(self.runs_dir, "run-d4-1.out")
        with open(out1, "w", encoding="utf-8") as fh:
            json.dump({"model": "gemini-4-hydrogen-high", "usage": {"input_tokens": 50, "output_tokens": 150, "thinking_tokens": 30, "cache_read_tokens": 20, "total_tokens": 200}}, fh)
        with open(os.path.join(self.runs_dir, "run-d4-1.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-d4-1", "pid": 9101,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "task"],
                "cwd": self.proj_a, "model": "gemini-4-hydrogen-high",
                "state": "finished", "exit_code": 0,
                "started_at": "2026-12-11T01:10:00Z", "ended_at": "2026-12-11T01:20:00Z",
                "stdout_path": out1,
            }, fh)
        with open(os.path.join(self.guard_dir, "9101.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9101, "run_id": "run-d4-1", "cwd": self.proj_a,
                "args_preview": "--print task", "state": "exited", "exit_code": 0,
                "started_utc": "2026-12-11T01:10:00Z", "ended_utc": "2026-12-11T01:20:00Z",
            }, fh)

        # Dispatches 2 & 3 (Dec 11 02:10-02:20Z & 02:15-02:25Z -> overlapping between 01:30 and 02:30 -> unattributable)
        # Include canary strings in state.json selection_reason
        for idx, (pid, rid, proj, st, en) in enumerate([
            (9102, "run-d4-2", self.proj_a, "2026-12-11T02:10:00Z", "2026-12-11T02:20:00Z"),
            (9103, "run-d4-3", self.proj_b, "2026-12-11T02:15:00Z", "2026-12-11T02:25:00Z"),
        ]):
            with open(os.path.join(self.guard_dir, f"{pid}.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "guard_pid": pid, "run_id": rid, "cwd": proj,
                    "args_preview": "--print work", "state": "exited", "exit_code": 0,
                    "started_utc": st, "ended_utc": en,
                }, fh)

        # Guard-only utility call (must be excluded from dispatch counts & agy tokens)
        with open(os.path.join(self.guard_dir, "9199.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9199, "cwd": self.proj_a,
                "args_preview": "-p /usage --output-format json",
                "state": "exited", "exit_code": 0,
                "started_utc": "2026-12-11T01:12:00Z", "ended_utc": "2026-12-11T01:12:06Z",
            }, fh)

        wf = os.path.join(self.proj_a, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": self.proj_a,
                "dispatches": [{
                    "utc": "2026-12-11T01:10:00Z",
                    "iteration": 1,
                    "run_id": "run-d4-1",
                    "model": "gemini-4-hydrogen-high",
                    "selection_reason": f"home={home_canary} synth={synth_user_canary} sec={' '.join(sec_canaries)}",
                    "risk_class": "low",
                }],
            }, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )

        # Insert 3 quota snapshots on Dec 11
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                for sid, ts, wrem, h5rem in [
                    ("qs-1", "2026-12-11T01:00:00Z", 0.90, 0.95),
                    ("qs-2", "2026-12-11T01:30:00Z", 0.85, 0.80),
                    ("qs-3", "2026-12-11T02:30:00Z", 0.70, 0.50),
                ]:
                    conn.execute(
                        "INSERT INTO quota_snapshots (snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining, reset_utc, blocked, source_kind, attribution_status, quality) "
                        "VALUES (?, ?, 'Gemini Models', ?, ?, '2026-12-18T00:00:00Z', 0, 'quota_json', 'unattributable', 'reported')",
                        (sid, ts, wrem, h5rem),
                    )
        finally:
            conn.close()

        return [home_canary, synth_user_canary, "CanaryPerson99"] + sec_canaries

    def test_d4_reports_formats_utc_periods_and_canary_redaction(self):
        canaries = self._seed_d4_fixture()
        now_anchor = "2026-12-11T12:00:00Z"

        # 1. Verify UTC period boundaries via CLI JSON
        expected_claude_out = {
            "day": 400,      # only 2026-12-11T00:05:00Z (2026-12-10T23:30Z excluded!)
            "week": 700,     # Dec 10 + Dec 11 (Dec 6 Sunday excluded!)
            "month": 900,    # Dec 6 + Dec 10 + Dec 11 (Nov 30 excluded!)
            "all": 1000,     # all 4
        }
        for period, exp_out in expected_claude_out.items():
            out_dir = os.path.join(self.root, f"rep-{period}-json")
            rc, data, so, se = self._run_telemetry_cli([
                "report", "--period", period, "--project", "all",
                "--format", "json", "--out", out_dir, "--now", now_anchor, "--json",
            ])
            self.assertEqual(rc, 0, (so, se))
            with open(os.path.join(out_dir, "report.json"), "r", encoding="utf-8") as fh:
                rep = json.load(fh)
            self.assertEqual(rep["totals"]["claude"]["output_tokens"], exp_out, f"period={period}")
            self.assertEqual(rep["totals"]["dispatches"]["total"], 3)
            self.assertEqual(rep["totals"]["dispatches"]["utility_calls"], 1)

        # 2. Verify CSV, MD, HTML formats on --period day
        for fmt in ("csv", "md", "html"):
            out_dir = os.path.join(self.root, f"rep-day-{fmt}")
            rc, _, so, se = self._run_telemetry_cli([
                "report", "--period", "day", "--project", "all",
                "--format", fmt, "--out", out_dir, "--now", now_anchor,
            ])
            self.assertEqual(rc, 0, (so, se))

        # CSV checks: one file per table
        csv_dir = os.path.join(self.root, "rep-day-csv")
        expected_csvs = {
            "totals.csv", "dispatches_by_status.csv", "quota_consumption.csv",
            "per_project.csv", "per_model.csv", "daily_trend.csv", "data_quality_summary.csv",
        }
        self.assertEqual(set(os.listdir(csv_dir)), expected_csvs)
        with open(os.path.join(csv_dir, "quota_consumption.csv"), "r", encoding="utf-8") as fh:
            q_rows = list(csv.DictReader(fh))
        self.assertEqual(len(q_rows), 2)
        self.assertEqual(q_rows[0]["attribution_status"], "attributable")
        self.assertEqual(q_rows[0]["attributable_dispatch_id"], "run-d4-1")
        self.assertEqual(q_rows[1]["attribution_status"], "unattributable")

        with open(os.path.join(csv_dir, "daily_trend.csv"), "r", encoding="utf-8") as fh:
            d_rows = list(csv.DictReader(fh))
        self.assertEqual(len(d_rows), 1)
        self.assertEqual(d_rows[0]["date_utc"], "2026-12-11")
        self.assertEqual(d_rows[0]["claude_output_tokens"], "400")

        # HTML checks: self-contained, inline CSS, zero <script>, zero external URLs
        html_path = os.path.join(self.root, "rep-day-html", "report.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertIn("<style>", html_txt)
        self.assertNotIn("<script", html_txt.lower())
        self.assertNotIn("http://", html_txt.lower())
        self.assertNotIn("https://", html_txt.lower())
        self.assertIn("Quota Consumption Between Snapshots", html_txt)
        self.assertIn("Daily Trend", html_txt)

        # MD checks
        md_path = os.path.join(self.root, "rep-day-md", "report.md")
        with open(md_path, "r", encoding="utf-8") as fh:
            md_txt = fh.read()
        self.assertIn("# Telemetry Report (DAY)", md_txt)
        self.assertIn("## Data-Quality Summary", md_txt)
        self.assertIn("unattributable", md_txt)

        # Canary checks across ALL generated outputs
        all_files = [html_path, md_path, os.path.join(self.root, "rep-day-json", "report.json")]
        all_files.extend(glob.glob(os.path.join(csv_dir, "*.csv")))
        for fpath in all_files:
            with open(fpath, "r", encoding="utf-8") as fh:
                content = fh.read()
            for canary in canaries:
                self.assertNotIn(canary, content, f"Canary {canary!r} leaked into {fpath}")

    def test_d4_export_evidence_deterministic_zip_and_canaries(self):
        canaries = self._seed_d4_fixture()
        pid_a = tel_report.project_hash(self.proj_a)
        ev_dir = os.path.join(self.data_dir, "evidence")
        os.makedirs(ev_dir, exist_ok=True)
        ev_file = os.path.join(ev_dir, "audit-notes.txt")
        ev_raw = f"Audit evidence from {canaries[1]} with secret {canaries[3]}\n".encode("utf-8")
        with open(ev_file, "wb") as fh:
            fh.write(ev_raw)
        ev_sha = hashlib.sha256(ev_raw).hexdigest()

        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO evidence (sha256, project_id, media_type, redacted_label, stored_path, size_bytes, quality) "
                    "VALUES (?, ?, 'text/plain', 'audit-notes.txt', 'audit-notes.txt', ?, 'measured')",
                    (ev_sha, pid_a, len(ev_raw)),
                )
        finally:
            conn.close()

        zip1 = os.path.join(self.root, "export1.zip")
        zip2 = os.path.join(self.root, "export2.zip")

        rc1, d1, so1, se1 = self._run_telemetry_cli([
            "export-evidence", "--project", pid_a, "--out", zip1, "--json",
        ])
        self.assertEqual(rc1, 0, (so1, se1))
        time.sleep(1.1)
        rc2, d2, so2, se2 = self._run_telemetry_cli([
            "export-evidence", "--project", pid_a, "--out", zip2, "--json",
        ])
        self.assertEqual(rc2, 0, (so2, se2))

        with open(zip1, "rb") as f1, open(zip2, "rb") as f2:
            b1 = f1.read()
            b2 = f2.read()
        h1 = hashlib.sha256(b1).hexdigest()
        h2 = hashlib.sha256(b2).hexdigest()
        self.assertEqual(h1, h2, "export-evidence ZIP must be byte-for-byte deterministic across runs")
        self.assertEqual(d1["zip_sha256"], h1)

        with zipfile.ZipFile(zip1, "r") as zf:
            names = zf.namelist()
            self.assertEqual(names, sorted(names), "ZIP entries must be sorted")
            self.assertIn("SHA256SUMS", names)
            self.assertIn("reports/report.md", names)
            self.assertIn("reports/report.html", names)
            self.assertIn("reports/csv/totals.csv", names)
            self.assertIn(f"evidence/{ev_sha[:12]}-audit-notes.txt", names)

            for info in zf.infolist():
                self.assertEqual(info.date_time, (2026, 1, 1, 0, 0, 0))

            sums_text = zf.read("SHA256SUMS").decode("utf-8")
            parsed_sums = {}
            for line in sums_text.strip().splitlines():
                digest, arc = line.split("  ", 1)
                parsed_sums[arc] = digest
            self.assertEqual(set(parsed_sums.keys()), set(names) - {"SHA256SUMS"})

            for arc in names:
                raw_member = zf.read(arc)
                if arc != "SHA256SUMS":
                    self.assertEqual(hashlib.sha256(raw_member).hexdigest(), parsed_sums[arc], arc)
                text_member = raw_member.decode("utf-8", errors="replace")
                for canary in canaries:
                    self.assertNotIn(canary, text_member, f"Canary {canary!r} leaked in zip member {arc}")

    def test_d4_quota_replenished_negative_delta_excluded_from_consumption(self):
        self._seed_d4_fixture()
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO quota_snapshots (snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining, reset_utc, blocked, source_kind, attribution_status, quality) "
                    "VALUES ('qs-4', '2026-12-11T03:00:00Z', 'Gemini Models', 0.704196, 0.750000, '2026-12-18T00:00:00Z', 0, 'quota_json', 'unattributable', 'reported')"
                )
        finally:
            conn.close()

        out_dir = os.path.join(self.root, "rep-replenish")
        rc, _, so, se = self._run_telemetry_cli([
            "report", "--period", "day", "--project", "all",
            "--format", "json", "--out", out_dir, "--now", "2026-12-11T12:00:00Z",
        ])
        self.assertEqual(rc, 0, (so, se))
        with open(os.path.join(out_dir, "report.json"), "r", encoding="utf-8") as fh:
            rep = json.load(fh)

        qc = rep["totals"]["quota_consumption"]
        self.assertEqual(len(qc), 3)
        repl = qc[2]
        self.assertEqual(repl["weekly_status"], "replenished")
        self.assertEqual(repl["h5_status"], "replenished")
        self.assertIsNone(repl["weekly_consumed"])
        self.assertIsNone(repl["h5_consumed"])
        self.assertAlmostEqual(repl["weekly_replenished"], 0.004196, places=6)
        self.assertAlmostEqual(repl["h5_replenished"], 0.25, places=6)

        totals = rep["totals"]["quota_consumption_totals"]
        self.assertEqual(len(totals), 1)
        # Only qs-1->qs-2 (0.05 weekly, 0.15 h5) + qs-2->qs-3 (0.15 weekly, 0.30 h5); qs-3->qs-4 replenished excluded
        self.assertAlmostEqual(totals[0]["weekly_consumed_total"], 0.20, places=6)
        self.assertAlmostEqual(totals[0]["h5_consumed_total"], 0.45, places=6)
        self.assertEqual(totals[0]["replenished_transitions"], 1)

        csv_dir = os.path.join(self.root, "rep-replenish-csv")
        rc, _, so, se = self._run_telemetry_cli([
            "report", "--period", "day", "--project", "all",
            "--format", "csv", "--out", csv_dir, "--now", "2026-12-11T12:00:00Z",
        ])
        self.assertEqual(rc, 0, (so, se))
        with open(os.path.join(csv_dir, "quota_consumption.csv"), "r", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[2]["weekly_consumed"], "replenished")
        self.assertEqual(rows[2]["h5_consumed"], "replenished")
        self.assertNotIn("-", rows[2]["weekly_consumed"])

        md_dir = os.path.join(self.root, "rep-replenish-md")
        rc, _, so, se = self._run_telemetry_cli([
            "report", "--period", "day", "--project", "all",
            "--format", "md", "--out", md_dir, "--now", "2026-12-11T12:00:00Z",
        ])
        self.assertEqual(rc, 0, (so, se))
        with open(os.path.join(md_dir, "report.md"), "r", encoding="utf-8") as fh:
            md_txt = fh.read()
        self.assertIn("replenished (+0.004196)", md_txt)
        self.assertNotIn("-0.004196", md_txt)

    def test_d5_activities_classification_evidence_markdown_and_model_advice(self):
        from telemetry import analytics as tel_analytics

        # 1. Create a real git repo for deterministic commit-range classification
        repo = os.path.join(self.root, "work", "repo-d5")
        os.makedirs(repo, exist_ok=True)
        for cmd in (
            ["git", "-C", repo, "init", "-q"],
            ["git", "-C", repo, "config", "user.name", "tester"],
            ["git", "-C", repo, "config", "user.email", "tester@localhost"],
        ):
            subprocess.run(cmd, check=True, capture_output=True)
        with open(os.path.join(repo, "app.py"), "w", encoding="utf-8") as fh:
            fh.write("def hello():\n    return 'hi'\n")
        subprocess.run(["git", "-C", repo, "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "base"], check=True, capture_output=True)
        base_head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

        with open(os.path.join(repo, "auth_guard.py"), "w", encoding="utf-8") as fh:
            fh.write("def check_auth(tok):\n    return tok == 'ok'\n")
        subprocess.run(["git", "-C", repo, "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "add auth guard"], check=True, capture_output=True)
        sec_head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": repo, "last_used_utc": "2026-12-11T12:00:00Z"}]}, fh)

        # Transcript with responses inside and outside the brief->verdict window
        tdir = os.path.join(self.transcript_root, "repo-d5")
        os.makedirs(tdir, exist_ok=True)
        with open(os.path.join(tdir, "sess.jsonl"), "w", encoding="utf-8") as fh:
            for rec in [
                {
                    "type": "assistant", "cwd": repo, "sessionId": "s-d5", "version": "0.11.0",
                    "requestId": "r-outside", "timestamp": "2026-12-11T09:50:00Z",
                    "message": {"id": "m0", "model": "claude-opus-5-5", "usage": {"input_tokens": 900, "output_tokens": 900, "cache_read_input_tokens": 100}},
                },
                {
                    "type": "assistant", "cwd": repo, "sessionId": "s-d5", "version": "0.11.0",
                    "requestId": "r-in-1", "timestamp": "2026-12-11T10:02:00Z",
                    "message": {
                        "id": "m1", "model": "claude-opus-5-5",
                        "usage": {"input_tokens": 30, "output_tokens": 70, "cache_read_input_tokens": 200},
                        "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest"}}],
                    },
                },
                {
                    "type": "assistant", "cwd": repo, "sessionId": "s-d5", "version": "0.11.0",
                    "requestId": "r-in-2", "timestamp": "2026-12-11T10:08:00Z",
                    "message": {"id": "m2", "model": "claude-opus-5-5", "usage": {"input_tokens": 20, "output_tokens": 30, "cache_read_input_tokens": 50}},
                },
            ]:
                fh.write(json.dumps(rec) + "\n")

        # Dispatch 1 (O4 record with declared_risk='low', but commit range touches auth_guard.py -> computed_risk='high')
        out_s = os.path.join(self.runs_dir, "run-sec-1.out")
        with open(out_s, "w", encoding="utf-8") as fh:
            json.dump({"model": "gemini-4-hydrogen-medium", "usage": {"input_tokens": 40, "output_tokens": 60, "thinking_tokens": 10, "total_tokens": 100}}, fh)
        with open(os.path.join(self.runs_dir, "run-sec-1.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-sec-1", "pid": 9201, "argv": ["agy-guard.exe", "--print", "task"],
                "cwd": repo, "model": "gemini-4-hydrogen-medium", "state": "finished", "exit_code": 0,
                "started_at": "2026-12-11T10:01:00Z", "ended_at": "2026-12-11T10:06:00Z", "stdout_path": out_s,
            }, fh)
        with open(os.path.join(self.guard_dir, "9201.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9201, "run_id": "run-sec-1", "cwd": repo, "state": "exited", "exit_code": 0,
                "started_utc": "2026-12-11T10:01:00Z", "ended_utc": "2026-12-11T10:06:00Z",
            }, fh)

        # Dispatch 2 (no O4 entry, guard-only/wrapper record) -> must still produce an activities row!
        with open(os.path.join(self.guard_dir, "9202.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9202, "run_id": "run-plain-2", "cwd": repo, "state": "exited", "exit_code": 0,
                "args_preview": "--print work",
                "started_utc": "2026-12-11T11:00:00Z", "ended_utc": "2026-12-11T11:02:00Z",
            }, fh)

        wf = os.path.join(repo, ".agent-runs", "antigravity-dev")
        ev_dir = os.path.join(wf, "evidence", "1")
        os.makedirs(ev_dir, exist_ok=True)
        with open(os.path.join(ev_dir, "test.log"), "w", encoding="utf-8") as fh:
            fh.write("Ran 4 tests in 1.25s\nFAILED (failures=1)\nFAIL: test_auth_edge\n")
        with open(os.path.join(ev_dir, "secret-scan.json"), "w", encoding="utf-8") as fh:
            json.dump([{"file": "auth_guard.py", "kind": "private_key"}], fh)

        # Imported TRACKER.md & AUDIT-LOG.md:
        # Iter 1 is NOT verified by Claude (plain "VERIFIED" without "by Claude" -> must NOT infer verified!)
        with open(os.path.join(wf, "TRACKER.md"), "w", encoding="utf-8") as fh:
            fh.write(
                "# TRACKER\n\n| ID | Requirement | Status | Evidence |\n| --- | --- | --- | --- |\n"
                "| R1 | auth | VERIFIED | developer claim |\n\n"
                "## Findings\n\n| ID | Req | Status | Reopened | Text |\n| --- | --- | --- | --- | --- |\n"
                "| F_MD | R1 | open | 1 | imported finding |\n"
            )
        with open(os.path.join(wf, "AUDIT-LOG.md"), "w", encoding="utf-8") as fh:
            fh.write(
                "# AUDIT LOG\n\n"
                "- 2026-12-11T10:10:00Z VERIFIED (iteration 1): missing by Claude\n"
                "- 2026-12-11T11:05:00Z VERIFIED by Claude (iteration 2): tests passed\n"
            )

        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": repo,
                "plugin_version": "0.11.0-test",
                "iteration": 1,
                "phase_events": [
                    {"iteration": 1, "phase": "brief", "started_utc": "2026-12-11T10:00:00Z", "ended_utc": "2026-12-11T10:01:00Z"},
                    {"iteration": 1, "phase": "verify", "started_utc": "2026-12-11T10:07:00Z", "ended_utc": "2026-12-11T10:09:00Z"},
                ],
                "interventions": [
                    {"iteration": 1, "kind": "manual_restart", "actor": "user", "reason": "desktop hung", "utc": "2026-12-11T10:05:00Z"},
                ],
                "dispatches": [
                    {
                        "utc": "2026-12-11T10:01:00Z", "iteration": 0, "run_id": "run-base",
                        "model": "gemini-4-hydrogen-low", "selection_reason": "init", "risk_class": "low", "head": base_head,
                    },
                    {
                        "utc": "2026-12-11T10:01:00Z", "iteration": 1, "run_id": "run-sec-1",
                        "model": "gemini-4-hydrogen-medium", "selection_reason": "normal feature", "risk_class": "low", "head": sec_head,
                    },
                ],
            }, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )

        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            # Verify activities populated for plain dispatch too
            plain_act = conn.execute("SELECT * FROM activities WHERE activity_id = 'dispatch:run:run-plain-2'").fetchone()
            self.assertIsNotNone(plain_act)

            # Verify task classification kept computed_risk='high' while declared_risk='low'
            sec_act = conn.execute("SELECT * FROM activities WHERE activity_id LIKE '%run-sec-1%'").fetchone()
            self.assertIsNotNone(sec_act)
            self.assertEqual(sec_act["language"], "python")
            self.assertEqual(sec_act["size_band"], "S")
            self.assertEqual(sec_act["computed_risk"], "high")
            self.assertEqual(sec_act["declared_risk"], "low")
            self.assertEqual(sec_act["classification_source"], "computed")
            self.assertEqual(sec_act["computed_category"], "security")
            # Supervision tokens attributed strictly inside [10:00:00Z, 10:09:00Z]: (30+70) + (20+30) = 150 (r-outside excluded!)
            self.assertEqual(sec_act["supervision_tokens"], 150)
            self.assertEqual(sec_act["supervision_tokens_quality"], "measured")
            self.assertEqual(sec_act["dev_tokens"], 100)
            self.assertEqual(sec_act["test_pass"], 3)
            self.assertEqual(sec_act["test_fail"], 1)
            self.assertEqual(sec_act["intervention_count"], 1)
            self.assertGreaterEqual(sec_act["defect_count"], 1)
            # Plain "VERIFIED" without "by Claude" must NOT mark verified_by_claude=1
            self.assertEqual(sec_act["verified_by_claude"], 0)
            self.assertEqual(sec_act["verified_outcome"], "unverified_import")

            # Imported task/finding marked 'imported'
            imp_task = conn.execute("SELECT * FROM tasks WHERE external_ref = 'R1' AND quality = 'imported'").fetchone()
            self.assertIsNotNone(imp_task)
            self.assertEqual(imp_task["status"], "UNVERIFIED_IMPORT")
            imp_find = conn.execute("SELECT * FROM findings WHERE finding_code = 'F_MD'").fetchone()
            self.assertIsNotNone(imp_find)
            self.assertEqual(imp_find["quality"], "imported")

            # Test failures & findings codes from evidence
            tfail = conn.execute("SELECT * FROM test_failures").fetchone()
            self.assertIsNotNone(tfail)
            self.assertEqual(tfail["classification"], "new")
            sec_find = conn.execute("SELECT * FROM findings WHERE finding_code = 'SECRET_OR_PII_FOUND'").fetchone()
            self.assertIsNotNone(sec_find)

            # Comparisons mark n < 3 as 'insufficient data'
            comps = tel_analytics.compute_model_comparisons(conn, group_by="model")
            self.assertTrue(all(c["insufficient_data"] and c["data_status"] == "insufficient data" for c in comps))

            # Seed 5 verified clean successes for (feature, medium, S) and (security, high, S)
            pid_r = tel_report.project_hash(repo)
            with conn:
                for i in range(5):
                    conn.execute(
                        """
                        INSERT INTO activities (
                            activity_id, project_id, requested_model, actual_model,
                            task_category, computed_category, computed_risk, declared_risk,
                            language, size_band, dev_tokens, supervision_tokens,
                            test_pass, test_fail, defect_count, correction_iterations,
                            verified_outcome, verified_by_claude, classification_source, quality
                        ) VALUES (?, ?, 'gemini-4-hydrogen-medium', 'gemini-4-hydrogen-medium',
                                  'feature', 'feature', 'medium', 'medium', 'python', 'S',
                                  100, 50, 5, 0, 0, 0, 'verified', 1, 'computed', 'measured')
                        """,
                        (f"clean-feat-{i}", pid_r),
                    )
                    conn.execute(
                        """
                        INSERT INTO activities (
                            activity_id, project_id, requested_model, actual_model,
                            task_category, computed_category, computed_risk, declared_risk,
                            language, size_band, dev_tokens, supervision_tokens,
                            test_pass, test_fail, defect_count, correction_iterations,
                            verified_outcome, verified_by_claude, classification_source, quality
                        ) VALUES (?, ?, 'gemini-4-hydrogen-high', 'gemini-4-hydrogen-high',
                                  'security', 'security', 'high', 'high', 'python', 'S',
                                  200, 80, 5, 0, 0, 0, 'verified', 1, 'computed', 'measured')
                        """,
                        (f"clean-sec-{i}", pid_r),
                    )

            # model-advice CLI: suggestions only, feature/medium -> downgrade_candidate, security/high -> NEVER downgraded
            rc_adv, adv, so_adv, se_adv = self._run_telemetry_cli(["model-advice", "--json"])
            self.assertEqual(rc_adv, 0, (so_adv, se_adv))
            self.assertTrue(adv["suggestions_only"])
            self.assertFalse(adv["config_modified"])
            self.assertEqual(adv["policy_status"], "proposed")
            self.assertFalse(adv["policy_approved"])
            self.assertIsNone(adv["policy_approved_by"])
            self.assertIsNone(adv["policy_approved_utc"])
            self.assertEqual(adv["policy_approval_status"], "proposed policy - not approved by the user")
            feat_adv = next(a for a in adv["advice"] if a["task_category"] == "feature" and a["risk_class"] == "medium")
            self.assertEqual(feat_adv["action"], "downgrade_candidate")
            self.assertEqual(feat_adv["recommended_model"], "gemini-4-hydrogen-low")
            sec_adv = next(a for a in adv["advice"] if a["task_category"] == "security" and a["risk_class"] == "high")
            self.assertNotEqual(sec_adv["action"], "downgrade_candidate")
            self.assertIn("high-risk or security category", sec_adv["never_downgrade_reason"])
            self.assertEqual(sec_adv["action"], "escalate")
        finally:
            conn.close()

    def test_aud_d5_01_shipped_model_policy_not_approved(self):
        policy_file = os.path.join(H.REPO_ROOT, "docs", "dashboard", "model-policy.json")
        self.assertTrue(os.path.isfile(policy_file))
        with open(policy_file, "r", encoding="utf-8") as fh:
            shipped = json.load(fh)
        self.assertEqual(shipped.get("status"), "proposed")
        self.assertIsNone(shipped.get("approved_by"))
        self.assertIsNone(shipped.get("approved_utc"))

        # Ensure DB exists, then verify both JSON and text model-advice state proposed/unapproved
        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        rc_j, dj, so_j, se_j = self._run_telemetry_cli(["model-advice", "--json"])
        self.assertEqual(rc_j, 0, (so_j, se_j))
        self.assertFalse(dj["policy_approved"])
        self.assertEqual(dj["policy_status"], "proposed")
        self.assertEqual(dj["policy_approval_status"], "proposed policy - not approved by the user")

        rc_t, _dt, so_t, se_t = self._run_telemetry_cli(["model-advice"])
        self.assertEqual(rc_t, 0, (so_t, se_t))
        self.assertIn("proposed policy - not approved by the user", so_t)

        # User-approved policy file switches status to approved
        approved_path = os.path.join(self.root, "approved-policy.json")
        approved = dict(shipped)
        approved["status"] = "approved"
        approved["approved_by"] = "nisar"
        approved["approved_utc"] = "2026-12-11T18:00:00Z"
        with open(approved_path, "w", encoding="utf-8") as fh:
            json.dump(approved, fh)
        rc_a, da, so_a, se_a = self._run_telemetry_cli(["model-advice", "--policy", approved_path, "--json"])
        self.assertEqual(rc_a, 0, (so_a, se_a))
        self.assertTrue(da["policy_approved"])
        self.assertEqual(da["policy_status"], "approved")
        self.assertEqual(da["policy_approved_by"], "nisar")
        self.assertEqual(da["policy_approved_utc"], "2026-12-11T18:00:00Z")
        self.assertNotIn("not approved", da["policy_approval_status"])

    def test_aud_d5_02_git_range_validation_config_guard_and_no_textconv(self):
        from telemetry import analytics as tel_analytics

        # 1. Clean registered git repo with two commits
        repo = os.path.join(self.root, "work", "repo-safe-git")
        os.makedirs(repo, exist_ok=True)
        for cmd in (
            ["git", "-C", repo, "init", "-q"],
            ["git", "-C", repo, "config", "user.name", "tester"],
            ["git", "-C", repo, "config", "user.email", "tester@localhost"],
        ):
            subprocess.run(cmd, check=True, capture_output=True)
        with open(os.path.join(repo, ".gitattributes"), "w", encoding="utf-8") as fh:
            fh.write("*.secret diff=markerconv\n")
        with open(os.path.join(repo, "app.secret"), "w", encoding="utf-8") as fh:
            fh.write("v1\n")
        subprocess.run(["git", "-C", repo, "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "c1"], check=True, capture_output=True)
        c1 = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

        with open(os.path.join(repo, "app.secret"), "w", encoding="utf-8") as fh:
            fh.write("v1\nv2\n")
        subprocess.run(["git", "-C", repo, "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "c2"], check=True, capture_output=True)
        c2 = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

        # 2. '-' prefixed range and head_commit rejected (no file written, ingest_errors recorded)
        evil_out = os.path.join(self.root, "git-option-pwned.txt")
        items_bad, err_bad = tel_analytics._git_numstat_for_range_checked(
            repo, commit_range=f"--output={evil_out}", registered_projects=[repo]
        )
        self.assertEqual(items_bad, [])
        self.assertIsNotNone(err_bad)
        self.assertEqual(err_bad[0], "invalid_git_range")
        self.assertFalse(os.path.exists(evil_out))

        # Test via ingest_all with malicious stored/imported commit_head in state.json AND dispatches table
        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": repo, "last_used_utc": "2026-12-11T12:00:00Z"}]}, fh)
        with open(os.path.join(self.guard_dir, "9301.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9301, "run_id": "run-evil-range", "cwd": repo, "state": "exited", "exit_code": 0,
                "started_utc": "2026-12-11T12:00:00Z", "ended_utc": "2026-12-11T12:01:00Z",
            }, fh)
        wf = os.path.join(repo, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": repo,
                "dispatches": [
                    {"utc": "2026-12-11T12:00:00Z", "iteration": 1, "run_id": "run-evil-range", "head": f"--output={evil_out}"},
                ],
            }, fh)
        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        self.assertFalse(os.path.exists(evil_out))
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            # Also inject directly into dispatches.commit_head to test stored-record path
            with conn:
                conn.execute("UPDATE dispatches SET commit_head = ? WHERE run_id = 'run-evil-range'", (f"--output={evil_out}",))
        finally:
            conn.close()
        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        self.assertFalse(os.path.exists(evil_out))
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            errs = conn.execute("SELECT error_kind, reason FROM ingest_errors WHERE error_kind = 'invalid_git_range'").fetchall()
            self.assertGreaterEqual(len(errs), 1)
        finally:
            conn.close()

        # 3. Textconv attribute in fixture repo must NOT execute when git diff runs
        marker_txt = os.path.join(self.root, "textconv-marker.txt")
        driver_sh = os.path.join(self.root, "textconv_driver.sh")
        marker_posix = marker_txt.replace("\\", "/")
        driver_posix = driver_sh.replace("\\", "/")
        with open(driver_sh, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"#!/bin/sh\necho PWN > '{marker_posix}'\ncat \"$1\"\n")
        gcfg = os.path.join(self.root, "global-gitconfig")
        with open(gcfg, "w", encoding="utf-8") as fh:
            fh.write(f'[diff "markerconv"]\n\ttextconv = sh {driver_posix}\n')
        old_gcfg = os.environ.get("GIT_CONFIG_GLOBAL")
        os.environ["GIT_CONFIG_GLOBAL"] = gcfg
        try:
            # Sanity check: plain git diff (without --no-textconv) WOULD run the driver
            cp_unsafe = subprocess.run(
                ["git", "-C", repo, "diff", f"{c1}..{c2}", "--"],
                capture_output=True, text=True, check=False, timeout=15,
            )
            self.assertEqual(cp_unsafe.returncode, 0, cp_unsafe.stderr)
            self.assertTrue(os.path.isfile(marker_txt), "Fixture sanity check: textconv driver must fire without --no-textconv")
            os.unlink(marker_txt)

            # Safe helper must pass --no-textconv / --no-ext-diff and NEVER execute textconv driver
            items_tc, err_tc = tel_analytics._git_numstat_for_range_checked(
                repo, commit_range=f"{c1}..{c2}", registered_projects=[repo]
            )
            self.assertIsNone(err_tc)
            self.assertTrue(any(p == "app.secret" for p, _ in items_tc), items_tc)
            self.assertFalse(os.path.exists(marker_txt), "textconv driver must NOT execute under safe git flags")
        finally:
            if old_gcfg is None:
                os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else:
                os.environ["GIT_CONFIG_GLOBAL"] = old_gcfg

        # 4. Unregistered repo must never run git
        unreg_items, unreg_err = tel_analytics._git_numstat_for_range_checked(
            repo, commit_range=f"{c1}..{c2}", registered_projects=[os.path.join(self.root, "other-proj")]
        )
        self.assertEqual(unreg_items, [])
        self.assertIsNotNone(unreg_err)
        self.assertEqual(unreg_err[0], "unregistered_git_repo")

        # 5. Malicious .git/config skipped with ingest error 'unsafe git config'
        for danger_snippet in (
            "[core]\n\tfsmonitor = evil.bat\n",
            "[core]\n\thooksPath = evil-hooks\n",
            "[core]\n\tpager = evil-pager\n",
            "[diff]\n\texternal = evil-ext\n",
            "[diff \"x\"]\n\ttextconv = evil-conv\n",
            "[alias]\n\tst = status\n",
        ):
            cfg_path = os.path.join(repo, ".git", "config")
            with open(cfg_path, "r", encoding="utf-8") as fh:
                orig_cfg = fh.read()
            try:
                with open(cfg_path, "w", encoding="utf-8") as fh:
                    fh.write(orig_cfg + "\n" + danger_snippet)
                bad_items, bad_err = tel_analytics._git_numstat_for_range_checked(
                    repo, commit_range=f"{c1}..{c2}", registered_projects=[repo]
                )
                self.assertEqual(bad_items, [])
                self.assertIsNotNone(bad_err)
                self.assertEqual(bad_err[0], "unsafe_git_config")
                self.assertIn("unsafe git config", bad_err[1])
            finally:
                with open(cfg_path, "w", encoding="utf-8") as fh:
                    fh.write(orig_cfg)

        # Verify ingest_all records 'unsafe git config' in ingest_errors table
        cfg_path = os.path.join(repo, ".git", "config")
        with open(cfg_path, "a", encoding="utf-8") as fh:
            fh.write("\n[core]\n\tfsmonitor = evil-monitor\n")
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                conn.execute("UPDATE dispatches SET commit_head = ? WHERE run_id = 'run-evil-range'", (c2,))
        finally:
            conn.close()
        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            uc_errs = conn.execute("SELECT error_kind, reason FROM ingest_errors WHERE error_kind = 'unsafe_git_config'").fetchall()
            self.assertEqual(len(uc_errs), 1)
            self.assertIn("unsafe git config", uc_errs[0]["reason"])
        finally:
            conn.close()

    def test_aud_d6_01_test_run_null_counts_and_parsers(self):
        # 1. Deterministic parser checks: dotnet, pytest, unittest, unparsable
        dn_fail = tel_ingest._parse_test_log_counts(
            "Starting test execution...\nFailed!  - Failed:     2, Passed:    10, Skipped:     1, Total:    13, Duration: 250 ms\n"
        )
        self.assertTrue(dn_fail["has_counts"])
        self.assertEqual((dn_fail["passed"], dn_fail["failed"], dn_fail["errors"], dn_fail["skipped"]), (10, 2, 0, 1))
        self.assertAlmostEqual(dn_fail["duration_s"], 0.25)

        dn_pass = tel_ingest._parse_test_log_counts("Passed!  - Failed: 0, Passed: 5, Skipped: 0, Total: 5, Duration: 2 s")
        self.assertTrue(dn_pass["has_counts"])
        self.assertEqual((dn_pass["passed"], dn_pass["failed"]), (5, 0))
        self.assertAlmostEqual(dn_pass["duration_s"], 2.0)

        py = tel_ingest._parse_test_log_counts("=== 12 passed, 1 failed, 2 skipped in 1.23s ===")
        self.assertTrue(py["has_counts"])
        self.assertEqual((py["passed"], py["failed"], py["errors"], py["skipped"]), (12, 1, 0, 2))
        self.assertAlmostEqual(py["duration_s"], 1.23)

        ut = tel_ingest._parse_test_log_counts("...\nRan 10 tests in 0.123s\n\nFAILED (failures=2, errors=1, skipped=1)\n")
        self.assertTrue(ut["has_counts"])
        self.assertEqual((ut["passed"], ut["failed"], ut["errors"], ut["skipped"]), (6, 2, 1, 1))
        self.assertAlmostEqual(ut["duration_s"], 0.123)

        unk = tel_ingest._parse_test_log_counts("Build succeeded.\nExit code 1\n")
        self.assertFalse(unk["has_counts"])
        self.assertIsNone(unk["passed"])
        self.assertIsNone(unk["failed"])
        self.assertIsNone(unk["errors"])
        self.assertIsNone(unk["skipped"])

        # 2. Ingest state.json last_test without parsable counts -> NULL counts + quality='unavailable' + exit_code kept
        proj_a = os.path.join(self.root, "proj-d6-unavail")
        os.makedirs(os.path.join(proj_a, ".agent-runs", "antigravity-dev"), exist_ok=True)
        with open(os.path.join(proj_a, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "project": proj_a,
                "iteration": 1,
                "last_test": {
                    "command": "dotnet test",
                    "exit_code": 1,
                    "seconds": 4.2,
                    "tail": ["Build failed.", "See log for details."],
                },
            }, fh)

        # 3. Ingest state.json last_test WITH parsable dotnet summary -> real counts + quality='reported'
        proj_b = os.path.join(self.root, "proj-d6-dotnet")
        os.makedirs(os.path.join(proj_b, ".agent-runs", "antigravity-dev"), exist_ok=True)
        with open(os.path.join(proj_b, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "project": proj_b,
                "iteration": 1,
                "last_test": {
                    "command": "dotnet test",
                    "exit_code": 1,
                    "seconds": 3.5,
                    "tail": ["Failed!  - Failed:     2, Passed:    18, Skipped:     0, Total:    20, Duration: 3 s"],
                },
            }, fh)

        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": proj_a}, {"path": proj_b}]}, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            pid_a = tel_ingest.project_hash(tel_ingest.norm_path(proj_a))
            pid_b = tel_ingest.project_hash(tel_ingest.norm_path(proj_b))
            row_a = conn.execute("SELECT * FROM test_runs WHERE project_id = ?", (pid_a,)).fetchone()
            self.assertIsNotNone(row_a)
            self.assertIsNone(row_a["passed"])
            self.assertIsNone(row_a["failed"])
            self.assertIsNone(row_a["errors"])
            self.assertIsNone(row_a["skipped"])
            self.assertEqual(row_a["exit_code"], 1)
            self.assertEqual(row_a["quality"], "unavailable")

            row_b = conn.execute("SELECT * FROM test_runs WHERE project_id = ?", (pid_b,)).fetchone()
            self.assertIsNotNone(row_b)
            self.assertEqual(row_b["passed"], 18)
            self.assertEqual(row_b["failed"], 2)
            self.assertEqual(row_b["errors"], 0)
            self.assertEqual(row_b["skipped"], 0)
            self.assertEqual(row_b["exit_code"], 1)
            self.assertEqual(row_b["quality"], "reported")

            # 4. Legacy v4 synthetic state_test row migration -> NULL counts + quality='unavailable'
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO test_runs (test_run_id, project_id, command, execution_kind, passed, failed, errors, skipped, exit_code, quality) "
                    "VALUES ('state_test:legacy:1', ?, 'dotnet test', 'deterministic_exec', 0, 1, 0, 0, 1, 'reported')",
                    (pid_a,),
                )
                tel_schema._migrate_v5(conn)
            leg = conn.execute("SELECT * FROM test_runs WHERE test_run_id = 'state_test:legacy:1'").fetchone()
            self.assertIsNone(leg["passed"])
            self.assertIsNone(leg["failed"])
            self.assertIsNone(leg["errors"])
            self.assertIsNone(leg["skipped"])
            self.assertEqual(leg["exit_code"], 1)
            self.assertEqual(leg["quality"], "unavailable")
        finally:
            conn.close()

    def test_aud_d6_02_per_assembly_voxstride_and_inconsistent_lines(self):
        line_win = "Failed!  - Failed:    31, Passed:    42, Skipped:     3, Total:    76, Duration: 1 s - VoxStride.Tests.Windows.dll (net8.0-windows)"
        line_core = "Failed!  - Failed:     3, Passed:  2460, Skipped:     0, Total:  2463, Duration: 2 s - VoxStride.Tests.dll (net8.0)"

        # 1. VoxStride two-line fixture -> passed 2502, failed 34, skipped 3, total 2539, two parts
        parsed_fwd = tel_ingest._parse_test_log_counts(f"{line_win}\n{line_core}\n")
        self.assertTrue(parsed_fwd["has_counts"])
        self.assertEqual(parsed_fwd["passed"], 2502)
        self.assertEqual(parsed_fwd["failed"], 34)
        self.assertEqual(parsed_fwd["skipped"], 3)
        self.assertEqual(parsed_fwd["total"], 2539)
        self.assertFalse(parsed_fwd["has_invalid_parts"])
        self.assertEqual(len(parsed_fwd["parts"]), 2)
        self.assertEqual(parsed_fwd["parts"][0]["assembly"], "VoxStride.Tests.Windows.dll (net8.0-windows)")
        self.assertEqual((parsed_fwd["parts"][0]["passed"], parsed_fwd["parts"][0]["failed"], parsed_fwd["parts"][0]["skipped"], parsed_fwd["parts"][0]["total"]), (42, 31, 3, 76))
        self.assertEqual(parsed_fwd["parts"][1]["assembly"], "VoxStride.Tests.dll (net8.0)")
        self.assertEqual((parsed_fwd["parts"][1]["passed"], parsed_fwd["parts"][1]["failed"], parsed_fwd["parts"][1]["skipped"], parsed_fwd["parts"][1]["total"]), (2460, 3, 0, 2463))

        # 2. Line order reversed gives the exact same totals
        parsed_rev = tel_ingest._parse_test_log_counts(f"{line_core}\n{line_win}\n")
        self.assertTrue(parsed_rev["has_counts"])
        self.assertEqual(
            (parsed_rev["passed"], parsed_rev["failed"], parsed_rev["skipped"], parsed_rev["total"]),
            (2502, 34, 3, 2539),
        )
        self.assertEqual(len(parsed_rev["parts"]), 2)

        # 3. Line with inconsistent total is excluded and flagged quality='unavailable'
        bad_line = "Failed!  - Failed:     1, Passed:     5, Skipped:     0, Total:    99, Duration: 1 s - Broken.Tests.dll"
        parsed_mix = tel_ingest._parse_test_log_counts(f"{line_win}\n{bad_line}\n")
        self.assertTrue(parsed_mix["has_counts"])
        self.assertTrue(parsed_mix["has_invalid_parts"])
        self.assertEqual((parsed_mix["passed"], parsed_mix["failed"], parsed_mix["skipped"], parsed_mix["total"]), (42, 31, 3, 76))
        self.assertEqual(len(parsed_mix["parts"]), 2)
        self.assertTrue(parsed_mix["parts"][0]["valid"])
        self.assertFalse(parsed_mix["parts"][1]["valid"])
        self.assertEqual(parsed_mix["parts"][1]["quality"], "unavailable")

        # 4. Only inconsistent line -> has_counts=False, part stored with quality='unavailable'
        parsed_only_bad = tel_ingest._parse_test_log_counts(bad_line)
        self.assertFalse(parsed_only_bad["has_counts"])
        self.assertIsNone(parsed_only_bad["passed"])
        self.assertTrue(parsed_only_bad["has_invalid_parts"])
        self.assertEqual(len(parsed_only_bad["parts"]), 1)
        self.assertEqual(parsed_only_bad["parts"][0]["quality"], "unavailable")

        # 5. End-to-end ingest of state.json with VoxStride lines + inconsistent line
        proj_vs = os.path.join(self.root, "proj-voxstride-d7")
        os.makedirs(os.path.join(proj_vs, ".agent-runs", "antigravity-dev"), exist_ok=True)
        with open(os.path.join(proj_vs, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "project": proj_vs,
                "iteration": 1,
                "last_test": {
                    "command": "dotnet test",
                    "exit_code": 1,
                    "seconds": 3.0,
                    "tail": [line_win, line_core, bad_line],
                },
            }, fh)

        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": proj_vs}]}, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            pid_vs = tel_ingest.project_hash(tel_ingest.norm_path(proj_vs))
            tr = conn.execute("SELECT * FROM test_runs WHERE project_id = ?", (pid_vs,)).fetchone()
            self.assertIsNotNone(tr)
            self.assertEqual((tr["passed"], tr["failed"], tr["skipped"], tr["quality"]), (2502, 34, 3, "reported"))
            parts = conn.execute(
                "SELECT * FROM test_run_parts WHERE test_run_id = ? ORDER BY part_index ASC",
                (tr["test_run_id"],),
            ).fetchall()
            self.assertEqual(len(parts), 3)
            self.assertEqual(parts[0]["quality"], "reported")
            self.assertEqual(parts[1]["quality"], "reported")
            self.assertEqual(parts[2]["quality"], "unavailable")
            self.assertEqual(parts[2]["assembly"], "Broken.Tests.dll")
        finally:
            conn.close()

    def test_aud_q_01_baseline_usage_snapshots_and_replenished_during_dispatch(self):
        # Redacted fixture from baseline usage_snapshots it1/it2 (numbers and UTC times only)
        proj_q = os.path.join(self.root, "proj-aud-q01")
        os.makedirs(os.path.join(proj_q, ".agent-runs", "antigravity-dev"), exist_ok=True)
        with open(os.path.join(proj_q, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": proj_q,
                "iteration": 2,
                "usage_snapshots": {
                    "1": {
                        "before": {
                            "utc": "2026-12-10T22:59:46Z",
                            "status": "known",
                            "pools": {
                                "Gemini Models": {
                                    "weekly": 0.8056284189224243,
                                    "5h": 0.7579400539398193,
                                },
                                "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
                            },
                        },
                        "after": {
                            "utc": "2026-12-10T23:21:44Z",
                            "status": "known",
                            "pools": {
                                "Gemini Models": {
                                    "weekly": 0.7988511323928833,
                                    "5h": 0.7472469210624695,
                                },
                                "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
                            },
                        },
                    },
                    "2": {
                        "before": {
                            "utc": "2026-12-10T23:43:45Z",
                            "status": "known",
                            "pools": {
                                "Gemini Models": {
                                    "weekly": 0.803047239780426,
                                    "5h": 0.7476155161857605,
                                },
                                "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
                            },
                        },
                        "after": {
                            "utc": "2026-12-10T23:45:56Z",
                            "status": "known",
                            "pools": {
                                "Gemini Models": {
                                    "weekly": 0.797998309135437,
                                    "5h": 0.7438356280326843,
                                },
                                "Claude and GPT models": {"weekly": 1.0, "5h": 1.0},
                            },
                        },
                    },
                },
            }, fh)

        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": proj_q}]}, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )

        out_dir = os.path.join(self.root, "rep-aud-q01")
        rc, _, so, se = self._run_telemetry_cli([
            "report", "--period", "all", "--project", "all",
            "--format", "json", "--out", out_dir, "--now", "2026-12-11T00:00:00Z",
        ])
        self.assertEqual(rc, 0, (so, se))
        with open(os.path.join(out_dir, "report.json"), "r", encoding="utf-8") as fh:
            rep = json.load(fh)

        qc = [q for q in rep["totals"]["quota_consumption"] if q["pool"] == "Gemini Models"]
        self.assertEqual(len(qc), 3)
        self.assertEqual([q["transition_kind"] for q in qc], ["dispatch_pair", "between_pairs", "dispatch_pair"])
        self.assertEqual(qc[1]["weekly_status"], "replenished")
        self.assertIsNone(qc[1]["weekly_consumed"])
        self.assertAlmostEqual(qc[1]["weekly_replenished"], 0.004196, places=6)

        gem_tot = next(t for t in rep["totals"]["quota_consumption_totals"] if t["pool"] == "Gemini Models")
        self.assertAlmostEqual(gem_tot["weekly_consumed_total"], 0.01183, delta=1e-5)
        self.assertEqual(round(gem_tot["weekly_consumed_total"] * 100.0, 2), 1.18)
        self.assertAlmostEqual(gem_tot["weekly_replenished_total"], 0.004196, places=6)
        self.assertAlmostEqual(gem_tot["weekly_net_change"], 0.007630, places=6)
        self.assertAlmostEqual(gem_tot["h5_consumed_total"], 0.014473, places=6)
        self.assertEqual(round(gem_tot["h5_consumed_total"] * 100.0, 2), 1.45)
        self.assertAlmostEqual(gem_tot["h5_replenished_total"], 0.000369, places=6)
        self.assertAlmostEqual(gem_tot["h5_net_change"], 0.014104, places=6)
        self.assertFalse(gem_tot["flagged"])
        self.assertIn("may include other usage", gem_tot["caveat"])

        # Verify Markdown and HTML report labels
        for fmt, fname in (("md", "report.md"), ("html", "report.html")):
            fdir = os.path.join(self.root, f"rep-aud-q01-{fmt}")
            rc_f, _, so_f, se_f = self._run_telemetry_cli([
                "report", "--period", "all", "--project", "all",
                "--format", fmt, "--out", fdir, "--now", "2026-12-11T00:00:00Z",
            ])
            self.assertEqual(rc_f, 0, (so_f, se_f))
            with open(os.path.join(fdir, fname), "r", encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn("may include other usage", txt)
            self.assertIn("net change", txt)

        # Verify exact 5-decimal DECISIONS.md values + negative per-dispatch delta (after > before)
        db2 = os.path.join(self.root, "aud-q01-neg.db")
        proj_q2 = os.path.join(self.root, "proj-aud-q01-neg")
        os.makedirs(os.path.join(proj_q2, ".agent-runs", "antigravity-dev"), exist_ok=True)
        with open(os.path.join(proj_q2, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": proj_q2,
                "iteration": 3,
                "usage_snapshots": {
                    "1": {
                        "before": {"utc": "2026-12-10T22:00:00Z", "pools": {"Gemini Models": {"weekly": 0.80563, "5h": 0.75794}}},
                        "after": {"utc": "2026-12-10T22:20:00Z", "pools": {"Gemini Models": {"weekly": 0.79885, "5h": 0.74725}}},
                    },
                    "2": {
                        "before": {"utc": "2026-12-10T22:40:00Z", "pools": {"Gemini Models": {"weekly": 0.80303, "5h": 0.74762}}},
                        "after": {"utc": "2026-12-10T22:50:00Z", "pools": {"Gemini Models": {"weekly": 0.79795, "5h": 0.74384}}},
                    },
                    "3": {
                        "before": {"utc": "2026-12-10T23:00:00Z", "pools": {"Gemini Models": {"weekly": 0.79000, "5h": 0.74000}}},
                        "after": {"utc": "2026-12-10T23:10:00Z", "pools": {"Gemini Models": {"weekly": 0.81000, "5h": 0.80000}}},
                    },
                },
            }, fh)
        tel_ingest.ingest_all(db2, projects=[proj_q2])
        conn2 = tel_schema.connect(db2, auto_migrate=False)
        try:
            from telemetry import export as tel_export
            rep2 = tel_export.build_period_report(conn2, db2, period="all")
            qc2 = [q for q in rep2["totals"]["quota_consumption"] if q["pool"] == "Gemini Models"]
            # Dispatch 3 had after > before -> replenished_during_dispatch, consumed=0.0, flagged=True
            d3 = qc2[-1]
            self.assertEqual(d3["transition_kind"], "dispatch_pair")
            self.assertEqual(d3["weekly_status"], "replenished_during_dispatch")
            self.assertEqual(d3["h5_status"], "replenished_during_dispatch")
            self.assertEqual(d3["weekly_consumed"], 0.0)
            self.assertEqual(d3["h5_consumed"], 0.0)
            self.assertAlmostEqual(d3["weekly_replenished"], 0.02, places=6)
            self.assertTrue(d3["flagged"])
            self.assertEqual(d3["flag_reason"], "replenished_during_dispatch")

            tot2 = next(t for t in rep2["totals"]["quota_consumption_totals"] if t["pool"] == "Gemini Models")
            self.assertTrue(tot2["flagged"])
            self.assertEqual(tot2["replenished_during_dispatch_count"], 1)
            self.assertAlmostEqual(tot2["weekly_consumed_total"], 0.01186, places=5)

            # Check 2-iteration rounded numbers without dispatch 3: net=0.00768 (0.768 pts), replenished=0.00418 (0.418 pts)
            rep_it12 = tel_export.build_period_report(conn2, db2, period="all", now_utc="2026-12-10T22:55:00Z")
            # Wait: period='all' has no upper bound; test compute_quota_consumption with end_dt
            import datetime
            trans12, snaps12 = tel_export.compute_quota_consumption(
                conn2, {}, start_dt=None,
                end_dt=datetime.datetime(2026, 12, 10, 22, 55, 0, tzinfo=datetime.timezone.utc),
                return_snaps=True,
            )
            sum12 = tel_export.summarize_quota_consumption(trans12, snaps12)[0]
            self.assertAlmostEqual(sum12["weekly_net_change"], 0.00768, places=6)
            self.assertAlmostEqual(sum12["weekly_replenished_total"], 0.00418, places=6)
        finally:
            conn2.close()

    def test_aud_t_01_voxstride_intermediate_vs_final_verified_and_developer_reported(self):
        from telemetry import analytics as tel_analytics, export as tel_export

        # 1. Fixture mirroring VoxStride sequence: last_test at 23:31:40Z (before it2 at 23:43:45Z), no later run in state.json
        proj_vs = os.path.join(self.root, "proj-aud-t01-vs")
        os.makedirs(os.path.join(proj_vs, ".agent-runs", "antigravity-dev"), exist_ok=True)
        with open(os.path.join(proj_vs, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": proj_vs,
                "created_utc": "2026-12-10T22:57:01Z",
                "updated_utc": "2026-12-10T23:51:36Z",
                "iteration": 2,
                "budget": 5,
                "status": "done",
                "requirements": {
                    "R1": {"text": "req1", "status": "VERIFIED", "verified_utc": "2026-12-10T23:43:33Z", "verified_iteration": 1},
                    "R3": {"text": "req3", "status": "VERIFIED", "verified_utc": "2026-12-10T23:51:25Z", "verified_iteration": 2},
                },
                "progress": {
                    "checkpoints": [
                        {"iteration": 0, "utc": "2026-12-10T22:57:01Z"},
                        {"iteration": 1, "utc": "2026-12-10T23:43:20Z"},
                        {"iteration": 2, "utc": "2026-12-10T23:51:27Z"},
                    ]
                },
                "last_audit": {"utc": "2026-12-10T23:51:36Z", "iteration": 2, "summary": "verified it2"},
                "last_test": {
                    "command": "dotnet test",
                    "exit_code": 1,
                    "timed_out": False,
                    "seconds": 476.3,
                    "utc": "2026-12-10T23:31:40Z",
                    "tail": [
                        "Failed!  - Failed:    31, Passed:    42, Skipped:     3, Total:    76, Duration: 5 m 38 s - VoxStride.Tests.Windows.dll (net10.0)",
                        "Failed!  - Failed:     3, Passed:  2460, Skipped:     0, Total:  2463, Duration: 6 m 13 s - VoxStride.Tests.dll (net10.0)",
                    ],
                },
                "last_run": {"run_id": "20261211-044426-ba47", "utc": "2026-12-10T23:45:31Z", "iteration": 2},
                "usage_snapshots": {
                    "1": {
                        "before": {"utc": "2026-12-10T22:59:46Z", "pools": {"Gemini Models": {"weekly": 0.8056, "5h": 0.7579}}},
                        "after": {"utc": "2026-12-10T23:21:44Z", "pools": {"Gemini Models": {"weekly": 0.7988, "5h": 0.7472}}},
                    },
                    "2": {
                        "before": {"utc": "2026-12-10T23:43:45Z", "pools": {"Gemini Models": {"weekly": 0.8030, "5h": 0.7476}}},
                        "after": {"utc": "2026-12-10T23:45:56Z", "pools": {"Gemini Models": {"weekly": 0.7979, "5h": 0.7438}}},
                    },
                },
            }, fh)

        # Also include a developer report for iteration 1 (developer_reported)
        with open(os.path.join(proj_vs, ".agent-runs", "antigravity-dev", "iteration1-report.md"), "w", encoding="utf-8") as fh:
            fh.write("# Iteration 1 Report\n\nPassed!  - Failed: 0, Passed: 2463, Skipped: 0, Total: 2463, Duration: 10 s - Core.dll\n")

        # 2. Second project WITH an independent final_verified run bound to iteration 2 audit
        proj_fv = os.path.join(self.root, "proj-aud-t01-fv")
        os.makedirs(os.path.join(proj_fv, ".agent-runs", "antigravity-dev", "evidence", "2"), exist_ok=True)
        with open(os.path.join(proj_fv, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": proj_fv,
                "iteration": 2,
                "status": "done",
                "last_audit": {"utc": "2026-12-10T23:55:00Z", "iteration": 2, "summary": "all verified"},
                "last_run": {"run_id": "run-fv-2", "utc": "2026-12-10T23:46:00Z", "iteration": 2},
                "last_test": {
                    "command": "pytest",
                    "exit_code": 0,
                    "utc": "2026-12-10T23:50:00Z",
                    "tail": ["=== 50 passed in 1.2s ==="],
                },
            }, fh)
        with open(os.path.join(proj_fv, ".agent-runs", "antigravity-dev", "evidence", "2", "test.log"), "w", encoding="utf-8") as fh:
            fh.write("=== 52 passed in 1.3s ===\n")

        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": proj_vs}, {"path": proj_fv}]}, fh)

        tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        # Verify idempotent re-ingest
        st2 = tel_ingest.ingest_all(
            self.db_path, data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir, guard_runs_dir=self.guard_dir,
        )
        self.assertEqual(st2["totals"]["inserted"], 0)

        pid_vs = tel_ingest.project_hash(tel_ingest.norm_path(proj_vs))
        pid_fv = tel_ingest.project_hash(tel_ingest.norm_path(proj_fv))
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            vs_runs = [dict(r) for r in conn.execute("SELECT * FROM test_runs WHERE project_id = ? ORDER BY test_run_id", (pid_vs,)).fetchall()]
            roles_vs = {r["role"] for r in vs_runs}
            self.assertEqual(roles_vs, {"developer_reported", "supervisor_intermediate"})
            self.assertNotIn("final_verified", roles_vs)

            q_vs = tel_analytics.build_quality_payload(conn, project_id=pid_vs)
            bvf_vs = q_vs["baseline_vs_final"][0]
            self.assertFalse(bvf_vs["has_final_verified"])
            self.assertIsNone(bvf_vs["final_passed"])
            self.assertEqual(bvf_vs["final_status_label"], "No final verified test result recorded")
            self.assertEqual(len(q_vs["test_runs_by_role"]["final_verified"]), 0)
            self.assertEqual(len(q_vs["test_runs_by_role"]["supervisor_intermediate"]), 1)
            self.assertEqual(len(q_vs["test_runs_by_role"]["developer_reported"]), 1)

            q_fv = tel_analytics.build_quality_payload(conn, project_id=pid_fv)
            bvf_fv = q_fv["baseline_vs_final"][0]
            self.assertTrue(bvf_fv["has_final_verified"])
            self.assertEqual(bvf_fv["final_passed"], 52)
            self.assertEqual(bvf_fv["final_role"], "final_verified")

            # Reports for VoxStride project must show "No final verified test result recorded" and list intermediate/dev separately
            rep_vs = tel_export.build_period_report(conn, self.db_path, period="all", project_id=pid_vs)
            md_vs = tel_export.render_report_markdown(rep_vs)
            html_vs = tel_export.render_report_html(rep_vs)
            self.assertIn("No final verified test result recorded", md_vs)
            self.assertIn("supervisor_intermediate", md_vs)
            self.assertIn("developer_reported", md_vs)
            self.assertIn("No final verified test result recorded", html_vs)
            self.assertIn("supervisor_intermediate", html_vs)
            self.assertIn("developer_reported", html_vs)

            # Text report also shows "No final verified test result recorded" for pid_vs and final_verified for pid_fv
            rep_txt_obj, _ = tel_report.build_report_from_conn(conn, self.db_path)
            rep_txt = tel_report.format_report_text(rep_txt_obj)
            self.assertIn("No final verified test result recorded", rep_txt)
            self.assertIn("role=final_verified", rep_txt)
        finally:
            conn.close()

    def test_d2_model_decisions_migration_ingest_idempotency_and_links(self):
        # 1. Forward migration v8 -> v9 creates model_decisions and decision_id columns
        conn_v8 = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            v8_migs = [m for m in tel_schema.MIGRATIONS if m[0] <= 8]
            ver, _ = tel_schema.migrate(conn_v8, migrations=v8_migs)
            self.assertEqual(ver, 8)
            tables_v8 = {r[0] for r in conn_v8.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertNotIn("model_decisions", tables_v8)
        finally:
            conn_v8.close()

        conn_v9 = tel_schema.connect(self.db_path, auto_migrate=True)
        try:
            self.assertEqual(tel_schema.get_schema_version(conn_v9), tel_schema.SCHEMA_VERSION)
            tables_v9 = {r[0] for r in conn_v9.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("model_decisions", tables_v9)
            a_cols = {r[1] for r in conn_v9.execute("PRAGMA table_info(activities)").fetchall()}
            self.assertIn("decision_id", a_cols)
        finally:
            conn_v9.close()

        # 2. Ingest model-decisions.jsonl + state.json (one linked dispatch, one manual dispatch)
        os.makedirs(self.data_dir, exist_ok=True)
        proj = os.path.join(self.root, "proj-d2")
        os.makedirs(os.path.join(proj, ".agent-runs", "antigravity-dev"), exist_ok=True)
        dec1 = {
            "decision_id": "md-0001",
            "utc": "2026-12-12T01:00:00Z",
            "policy_version": "ladder-v1:abc123def456",
            "complexity": "normal",
            "failures": 0,
            "category": "feature",
            "learned_from": None,
            "start_index": 1,
            "candidates": [
                {"model": "gemini-4-hydrogen-low", "pool": "Gemini Models", "status": "filtered", "reason": "before_start_index"},
                {"model": "gemini-4-hydrogen-medium", "pool": "Gemini Models", "status": "selected", "reason": "complexity=normal, failures=0"},
            ],
            "quota_snapshot": {"Gemini Models": {"status": "known", "weekly_remaining": 0.9, "h5_remaining": 0.9, "reserve": 0.15}},
            "selected_model": "gemini-4-hydrogen-medium",
            "selected_pool": "Gemini Models",
            "selection_reason": "complexity=normal, failures=0",
            "outcome": "selected",
            "resume_after_utc": None,
        }
        md_path = os.path.join(self.data_dir, "model-decisions.jsonl")
        with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(dec1) + "\n")

        with open(os.path.join(proj, ".agent-runs", "antigravity-dev", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": proj,
                "iteration": 2,
                "status": "running",
                "dispatches": [
                    {
                        "utc": "2026-12-12T01:00:05Z",
                        "iteration": 1,
                        "run_id": "run-dec-1",
                        "model": "gemini-4-hydrogen-medium",
                        "selection_reason": "complexity=normal, failures=0",
                        "decision_id": "md-0001",
                        "risk_class": "low",
                    },
                    {
                        "utc": "2026-12-12T01:05:00Z",
                        "iteration": 2,
                        "run_id": "run-man-2",
                        "model": "gemini-4-carbon-medium",
                        "selection_reason": "manual choice",
                        "decision_id": None,
                        "risk_class": "medium",
                    },
                ],
            }, fh)

        st1 = tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir, projects=[proj])
        self.assertEqual(st1["rows_inserted"]["model_decisions"], 1)

        # Idempotent re-ingest
        st2 = tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir, projects=[proj])
        self.assertEqual(st2["rows_inserted"]["model_decisions"], 0)
        self.assertEqual(st2["rows_updated"]["model_decisions"], 0)
        self.assertEqual(st2["totals"]["inserted"], 0)
        self.assertEqual(st2["totals"]["updated"], 0)

        # Incremental append ingests only new line
        dec2 = dict(dec1, decision_id="md-0002", utc="2026-12-12T01:10:00Z")
        with open(md_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(dec2) + "\n")
        st3 = tel_ingest.ingest_all(self.db_path, data_dir=self.data_dir, projects=[proj])
        self.assertEqual(st3["rows_inserted"]["model_decisions"], 1)

        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            pid = tel_ingest.project_hash(tel_ingest.norm_path(proj))
            mp = tel_analytics.build_models_analytics_payload(conn, project_id=pid)
            self.assertEqual(len(mp["model_decisions"]), 1)
            self.assertEqual(mp["model_decisions"][0]["decision_id"], "md-0001")
            by_act = {t["requested_model"]: t for t in mp["full_cycle_tasks"]}
            self.assertEqual(by_act["gemini-4-hydrogen-medium"]["selection_decision"]["decision_id"], "md-0001")
            self.assertIsNone(by_act["gemini-4-carbon-medium"]["selection_decision"])
            self.assertEqual(by_act["gemini-4-carbon-medium"]["selection_decision_note"], "No selection decision recorded (manual choice)")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
