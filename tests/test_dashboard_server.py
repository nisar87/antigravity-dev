"""SIMULATED (fixtures only, real 127.0.0.1 HTTP server in-process, non-loopback network blocked): Dashboard D2 server & security tests."""

import contextlib
import glob
import hashlib
import http.client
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
import threading
import time
import unittest
import urllib.parse
import zipfile

import helpers as H

TOOLS_DIR = os.path.join(H.PLUGIN_ROOT, "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from telemetry import schema as tel_schema  # noqa: E402
from telemetry import server as tel_server  # noqa: E402


@contextlib.contextmanager
def _guard_non_loopback_sockets():
    """Block any non-loopback socket.connect calls during tests."""
    orig_connect = socket.socket.connect
    orig_create_conn = socket.create_connection

    def _guarded_connect(sock_self, address):
        if isinstance(address, tuple) and address:
            host = str(address[0])
            if host not in ("127.0.0.1", "localhost", "::1"):
                raise AssertionError(f"Non-loopback network connection blocked: {address!r}")
        return orig_connect(sock_self, address)

    def _guarded_create_connection(address, *args, **kwargs):
        host = str(address[0]) if address else ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"Non-loopback create_connection blocked: {address!r}")
        return orig_create_conn(address, *args, **kwargs)

    socket.socket.connect = _guarded_connect
    socket.create_connection = _guarded_create_connection
    try:
        yield
    finally:
        socket.socket.connect = orig_connect
        socket.create_connection = orig_create_conn


class SimulatedDashboardServerSecurityTests(unittest.TestCase):
    """SIMULATED: in-process 127.0.0.1 HTTP security, read-only DB, API, and idle shutdown tests."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="tel-dash-")
        self.data_dir = os.path.join(self.root, "data")
        self.runs_dir = os.path.join(self.root, "runs")
        self.guard_dir = os.path.join(self.root, "guard-runs")
        self.transcript_root = os.path.join(self.root, "transcripts")
        self.evidence_dir = os.path.join(self.data_dir, "evidence")
        self.proj_dir = os.path.join(self.root, "work", "demo-proj")
        for p in (
            self.data_dir,
            self.runs_dir,
            self.guard_dir,
            self.transcript_root,
            self.evidence_dir,
            self.proj_dir,
        ):
            os.makedirs(p, exist_ok=True)

        self.db_path = os.path.join(self.data_dir, "telemetry.db")
        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": self.proj_dir, "last_used_utc": "2026-12-11T12:00:00Z"}]}, fh)

        # Fixture transcript
        jl = os.path.join(self.transcript_root, "slug", "sess-1.jsonl")
        os.makedirs(os.path.dirname(jl), exist_ok=True)
        with open(jl, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "type": "assistant",
                "cwd": self.proj_dir,
                "sessionId": "sess-1",
                "timestamp": "2026-12-11T12:00:01Z",
                "requestId": "req_dash_1",
                "message": {
                    "id": "m_1",
                    "model": "claude-opus-5-5",
                    "usage": {"input_tokens": 12, "output_tokens": 48, "cache_read_input_tokens": 200},
                },
            }) + "\n")

        # Fixture hostile strings in selection_reason (<script>, javascript:, unicode bidi RLO)
        self.hostile_text = "<script>alert(1)</script> javascript:alert(2) \u202eevil_bidi"
        wf = os.path.join(self.proj_dir, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": self.proj_dir,
                "iteration": 1,
                "dispatches": [{
                    "utc": "2026-12-11T12:01:00Z",
                    "iteration": 1,
                    "run_id": "run-hostile-1",
                    "model": "gemini-4-hydrogen-medium",
                    "selection_reason": self.hostile_text,
                    "risk_class": "low",
                }],
            }, fh)

        # Fixture wrapper + guard + agy stdout + malformed file
        out_p = os.path.join(self.runs_dir, "run-hostile-1.out")
        with open(out_p, "w", encoding="utf-8") as fh:
            json.dump({
                "model": "gemini-4-hydrogen-medium",
                "usage": {"input_tokens": 20, "output_tokens": 30, "thinking_tokens": 5, "total_tokens": 50},
            }, fh)
        with open(os.path.join(self.runs_dir, "run-hostile-1.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-hostile-1",
                "pid": 4401,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "hi"],
                "cwd": self.proj_dir,
                "model": "gemini-4-hydrogen-medium",
                "state": "finished",
                "exit_code": 0,
                "started_at": "2026-12-11T12:01:00Z",
                "ended_at": "2026-12-11T12:02:00Z",
                "stdout_path": out_p,
            }, fh)
        with open(os.path.join(self.guard_dir, "4401.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 4401,
                "run_id": "run-hostile-1",
                "cwd": self.proj_dir,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-11T12:01:00Z",
                "ended_utc": "2026-12-11T12:02:05Z",
            }, fh)
        with open(os.path.join(self.runs_dir, "bad-fixture.json"), "w", encoding="utf-8") as fh:
            fh.write("{malformed")

        with open(os.path.join(self.data_dir, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "pools": {
                    "Gemini Models": {
                        "recorded_utc": "2026-12-11T12:03:00Z",
                        "weekly": {"remaining_fraction": 0.91},
                        "5h": {"remaining_fraction": 0.88},
                    }
                }
            }, fh)

        # Evidence fixtures: one valid inside evidence_dir, one outside evidence_dir
        ev_inside = os.path.join(self.evidence_dir, "sample.json")
        ev_bytes = b'{"ok":true,"note":"inside evidence"}\n'
        with open(ev_inside, "wb") as fh:
            fh.write(ev_bytes)
        self.valid_ev_sha = hashlib.sha256(ev_bytes).hexdigest()

        ev_outside = os.path.join(self.root, "secret-outside.txt")
        ev_out_bytes = b"OUTSIDE_EVIDENCE_SECRET"
        with open(ev_outside, "wb") as fh:
            fh.write(ev_out_bytes)
        self.outside_ev_sha = hashlib.sha256(ev_out_bytes).hexdigest()
        self.outside_ev_path = ev_outside

        self.cfg = tel_server.DashboardConfig(
            db_path=self.db_path,
            data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir,
            guard_runs_dir=self.guard_dir,
            evidence_dir=self.evidence_dir,
            host="127.0.0.1",
            port=0,
            idle_timeout_s=120.0,
            refresh_cooldown_s=1.0,
        )
        self.srv = tel_server.create_dashboard_server(self.cfg, run_ingest=True)

        # Insert evidence rows into telemetry.db after schema migration
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO evidence (sha256, media_type, redacted_label, stored_path, size_bytes, quality) "
                    "VALUES (?, 'application/json', 'sample.json', 'sample.json', ?, 'measured')",
                    (self.valid_ev_sha, len(ev_bytes)),
                )
                conn.execute(
                    "INSERT INTO evidence (sha256, media_type, redacted_label, stored_path, size_bytes, quality) "
                    "VALUES (?, 'text/plain', 'escape.txt', ?, ?, 'measured')",
                    (self.outside_ev_sha, self.outside_ev_path, len(ev_out_bytes)),
                )
        finally:
            conn.close()

        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()
        self.port = self.srv.server_port

    def tearDown(self):
        self.srv.stop()
        self.thread.join(timeout=3.0)
        shutil.rmtree(self.root, ignore_errors=True)

    def _raw_req(self, method, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            hdrs = dict(headers or {})
            if "Host" not in hdrs:
                hdrs["Host"] = f"127.0.0.1:{self.port}"
            conn.request(method, path, headers=hdrs)
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def _authenticate(self):
        parsed = urllib.parse.urlsplit(self.srv.launch_url)
        status, hdrs, _ = self._raw_req("GET", f"{parsed.path}?{parsed.query}")
        self.assertEqual(status, 302)
        loc = hdrs.get("Location") or hdrs.get("location")
        self.assertEqual(loc, "/")
        self.assertNotIn("token=", loc)
        set_cookie = hdrs.get("Set-Cookie") or hdrs.get("set-cookie") or ""
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        cookie_pair = set_cookie.split(";", 1)[0].strip()
        self.assertTrue(cookie_pair.startswith("agydash_sid="))
        return cookie_pair

    def test_auth_token_exchange_headers_methods_and_host_origin_checks(self):
        with _guard_non_loopback_sockets():
            # 1. No token and no cookie -> 401
            st, hdrs, _ = self._raw_req("GET", "/")
            self.assertIn(st, (401, 403))
            st_api, _, _ = self._raw_req("GET", "/api/overview")
            self.assertIn(st_api, (401, 403))

            # Verify security headers even on error responses
            hdrs_low = {k.lower(): v for k, v in hdrs.items()}
            self.assertEqual(hdrs_low.get("content-security-policy"), tel_server.CSP_HEADER)
            self.assertEqual(hdrs_low.get("x-content-type-options"), "nosniff")
            self.assertEqual(hdrs_low.get("referrer-policy"), "no-referrer")
            self.assertEqual(hdrs_low.get("cache-control"), "no-store")

            # 2. Wrong token -> 401
            st_bad_tok, _, _ = self._raw_req("GET", "/?token=wrong-token-value")
            self.assertIn(st_bad_tok, (401, 403))

            # 3. Valid one-time token exchange -> 302 redirect to token-free URL + HttpOnly SameSite=Strict cookie
            cookie = self._authenticate()

            # 4. Reusing the one-time token without cookie -> 401
            parsed = urllib.parse.urlsplit(self.srv.launch_url)
            st_reuse, _, _ = self._raw_req("GET", f"{parsed.path}?{parsed.query}")
            self.assertIn(st_reuse, (401, 403))

            # 5. Authenticated GET / and HEAD / succeed with strict CSP
            st_home, h_home, b_home = self._raw_req("GET", "/", headers={"Cookie": cookie})
            self.assertEqual(st_home, 200)
            h_home_low = {k.lower(): v for k, v in h_home.items()}
            self.assertEqual(h_home_low.get("content-security-policy"), tel_server.CSP_HEADER)
            self.assertEqual(h_home_low.get("x-content-type-options"), "nosniff")
            self.assertEqual(h_home_low.get("referrer-policy"), "no-referrer")
            self.assertEqual(h_home_low.get("cache-control"), "no-store")
            self.assertIn(b'src="/static/app.js"', b_home)
            self.assertNotIn(b"innerHTML", b_home)

            st_head, _, b_head = self._raw_req("HEAD", "/api/overview", headers={"Cookie": cookie})
            self.assertEqual(st_head, 200)
            self.assertEqual(b_head, b"")

            # Static JS uses textContent only, never innerHTML
            st_js, _, b_js = self._raw_req("GET", "/static/app.js", headers={"Cookie": cookie})
            self.assertEqual(st_js, 200)
            self.assertIn(b"textContent", b_js)
            self.assertNotIn(b"innerHTML", b_js)
            self.assertNotIn(b"outerHTML", b_js)
            self.assertNotIn(b"document.write", b_js)

            # 6. Wrong Host header (DNS rebinding) rejected with 403
            for bad_host in (f"evil.com:{self.port}", f"127.0.0.1.evil.com:{self.port}", "127.0.0.1", ""):
                st_h, _, _ = self._raw_req("GET", "/api/overview", headers={"Host": bad_host, "Cookie": cookie})
                self.assertEqual(st_h, 403, f"Host {bad_host!r} was not rejected")

            # localhost:<port> is accepted
            st_lh, _, _ = self._raw_req("GET", "/api/overview", headers={"Host": f"localhost:{self.port}", "Cookie": cookie})
            self.assertEqual(st_lh, 200)

            # 7. Cross Origin / Referer rejected with 403
            for bad_origin in ("https://evil.com", f"http://evil.com:{self.port}", "null"):
                st_o, _, _ = self._raw_req("GET", "/api/overview", headers={"Origin": bad_origin, "Cookie": cookie})
                self.assertEqual(st_o, 403, f"Origin {bad_origin!r} was not rejected")
            st_ref, _, _ = self._raw_req("GET", "/api/overview", headers={"Referer": "https://evil.com/phish", "Cookie": cookie})
            self.assertEqual(st_ref, 403)

            # 8. POST / PUT / DELETE / PATCH / OPTIONS -> 405
            for m in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
                st_m, _, _ = self._raw_req(m, "/api/overview", headers={"Cookie": cookie})
                self.assertEqual(st_m, 405, f"Method {m} did not return 405")

    def test_traversal_evidence_hostile_strings_readonly_db_and_apis(self):
        with _guard_non_loopback_sockets():
            cookie = self._authenticate()

            # 1. Path traversal attempts never read files
            for trav in (
                "/static/../../etc/passwd",
                "/static/%2e%2e/server.py",
                "/static/..\\server.py",
                "/C:\\Windows\\win.ini",
                "/api/evidence/../../secret-outside.txt",
                "/etc/passwd",
            ):
                st_t, _, b_t = self._raw_req("GET", trav, headers={"Cookie": cookie})
                self.assertIn(st_t, (403, 404), f"Traversal {trav!r} returned {st_t}")
                self.assertNotIn(b"OUTSIDE_EVIDENCE_SECRET", b_t)
                self.assertNotIn(b"DashboardHTTPServer", b_t)

            # 2. Evidence unknown hash -> 404; outside evidence_dir -> 403; valid -> 200
            st_unk, _, _ = self._raw_req("GET", "/api/evidence/" + ("0" * 64), headers={"Cookie": cookie})
            self.assertEqual(st_unk, 404)

            st_out, _, b_out = self._raw_req("GET", f"/api/evidence/{self.outside_ev_sha}", headers={"Cookie": cookie})
            self.assertEqual(st_out, 403)
            self.assertNotIn(b"OUTSIDE_EVIDENCE_SECRET", b_out)

            st_ok, _, b_ok = self._raw_req("GET", f"/api/evidence/{self.valid_ev_sha}", headers={"Cookie": cookie})
            self.assertEqual(st_ok, 200)
            self.assertIn(b"inside evidence", b_ok)

            # 3. Hostile strings returned JSON-escaped (no raw <script> or raw UTF-8 bidi RLO)
            st_d, _, b_d = self._raw_req("GET", "/api/dispatches", headers={"Cookie": cookie})
            self.assertEqual(st_d, 200)
            self.assertNotIn(b"<script>", b_d)
            self.assertNotIn("\u202e".encode("utf-8"), b_d)
            self.assertIn(b"\\u003cscript\\u003e", b_d)
            self.assertIn(b"\\u202e", b_d)
            d_json = json.loads(b_d.decode("utf-8"))
            self.assertEqual(d_json["dispatches"][0]["selection_reason"], self.hostile_text)

            # 4. All API endpoints return JSON with quality labels
            st_ov, _, b_ov = self._raw_req("GET", "/api/overview", headers={"Cookie": cookie})
            self.assertEqual(st_ov, 200)
            ov = json.loads(b_ov)
            self.assertTrue(ov["ok"])
            self.assertEqual(ov["global"]["claude"]["quality"], "measured")
            self.assertEqual(ov["global"]["agy"]["quality"], "reported")

            st_pr, _, b_pr = self._raw_req("GET", "/api/projects", headers={"Cookie": cookie})
            self.assertEqual(st_pr, 200)
            pr = json.loads(b_pr)
            pid = pr["projects"][0]["project_id"]

            st_p1, _, b_p1 = self._raw_req("GET", f"/api/project/{pid}", headers={"Cookie": cookie})
            self.assertEqual(st_p1, 200)
            self.assertEqual(json.loads(b_p1)["project"]["project_id"], pid)

            st_dp, _, b_dp = self._raw_req("GET", f"/api/dispatches?project={pid}", headers={"Cookie": cookie})
            self.assertEqual(st_dp, 200)
            self.assertEqual(json.loads(b_dp)["count"], 1)

            for grp in ("project", "model", "phase", "iteration"):
                st_tok, _, b_tok = self._raw_req("GET", f"/api/tokens?group={grp}", headers={"Cookie": cookie})
                self.assertEqual(st_tok, 200, grp)
                tok_j = json.loads(b_tok)
                self.assertEqual(tok_j["group"], grp)
                self.assertIn("quality", tok_j)

            st_q, _, b_q = self._raw_req("GET", "/api/quota", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            qj = json.loads(b_q)
            self.assertEqual(qj["snapshots_total"], 1)
            for snap in qj["snapshots"]:
                self.assertNotIn("project", snap)

            st_e, _, b_e = self._raw_req("GET", "/api/ingest-errors", headers={"Cookie": cookie})
            self.assertEqual(st_e, 200)
            ej = json.loads(b_e)
            self.assertEqual(ej["count"], 1)
            self.assertEqual(ej["errors"][0]["file_name"], "bad-fixture.json")

            # 5. Refresh rate-limited immediately after startup ingest, then succeeds after cooldown
            st_r1, _, _ = self._raw_req("GET", "/api/refresh", headers={"Cookie": cookie})
            self.assertEqual(st_r1, 429)
            time.sleep(1.1)
            st_r2, _, b_r2 = self._raw_req("GET", "/api/refresh", headers={"Cookie": cookie})
            self.assertEqual(st_r2, 200)
            self.assertTrue(json.loads(b_r2)["ok"])

            # 6. DB read-only mode cannot write, and non-loopback socket.connect is blocked
            ro_conn = tel_schema.open_readonly(self.db_path)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    ro_conn.execute("DELETE FROM projects")
            finally:
                ro_conn.close()

            with self.assertRaises(AssertionError):
                socket.create_connection(("93.184.216.34", 80), timeout=1)

    def test_idle_shutdown_and_refuse_non_loopback_bind(self):
        # Binding address cannot be changed to 0.0.0.0 (config + CLI)
        with self.assertRaises(ValueError):
            tel_server.DashboardConfig(db_path=self.db_path, host="0.0.0.0")

        env = H.ctl_env(
            self.data_dir,
            extra={
                "AGYCTL_RUNS_DIR": self.runs_dir,
                "AGY_GUARD_STATE_DIR": self.guard_dir,
            },
        )
        p = subprocess.run(
            [sys.executable, "-B", H.AGYCTL, "dashboard", "--host", "0.0.0.0", "--no-browser"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("127.0.0.1", p.stdout + p.stderr)

        # Idle auto-shutdown with short test timeout
        short_cfg = tel_server.DashboardConfig(
            db_path=self.db_path,
            data_dir=self.data_dir,
            host="127.0.0.1",
            port=0,
            idle_timeout_s=0.35,
        )
        short_srv = tel_server.create_dashboard_server(short_cfg, run_ingest=False)
        short_srv.start_idle_watchdog()
        done = threading.Event()

        def _run():
            try:
                short_srv.serve_forever(poll_interval=0.05)
            finally:
                short_srv.server_close()
                done.set()

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        self.assertTrue(done.wait(timeout=5.0), "Dashboard server did not auto-shutdown after idle timeout")
        t.join(timeout=2.0)


class SimulatedDashboardD3ViewAndSafetyTests(unittest.TestCase):
    """SIMULATED (fixtures only, real 127.0.0.1 HTTP server in-process): D3 static safety & view API tests."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="tel-d3-")
        self.data_dir = os.path.join(self.root, "data")
        self.runs_dir = os.path.join(self.root, "runs")
        self.guard_dir = os.path.join(self.root, "guard-runs")
        self.transcript_root = os.path.join(self.root, "transcripts")
        self.proj_one = os.path.join(self.root, "work", "proj-one")
        self.proj_empty = os.path.join(self.root, "work", "proj-empty")
        for p in (self.data_dir, self.runs_dir, self.guard_dir, self.transcript_root, self.proj_one, self.proj_empty):
            os.makedirs(p, exist_ok=True)

        self.db_path = os.path.join(self.data_dir, "telemetry.db")
        with open(os.path.join(self.data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "schema": 1,
                    "projects": [
                        {"path": self.proj_one, "last_used_utc": "2026-12-11T14:00:00Z"},
                        {"path": self.proj_empty, "last_used_utc": "2026-12-11T13:00:00Z"},
                    ],
                },
                fh,
            )

        # Transcript with thinking + cache_write_5m/1h
        jl = os.path.join(self.transcript_root, "slug", "sess-d3.jsonl")
        os.makedirs(os.path.dirname(jl), exist_ok=True)
        with open(jl, "w", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "type": "assistant",
                        "cwd": self.proj_one,
                        "sessionId": "sess-d3",
                        "timestamp": "2026-12-11T14:01:00Z",
                        "requestId": "req_d3_1",
                        "message": {
                            "id": "m_d3_1",
                            "model": "claude-opus-5-5",
                            "usage": {
                                "input_tokens": 50,
                                "output_tokens": 200,
                                "thinking_tokens": 60,
                                "cache_read_input_tokens": 400,
                                "cache_creation_input_tokens": 80,
                                "cache_creation": {
                                    "ephemeral_5m_input_tokens": 50,
                                    "ephemeral_1h_input_tokens": 30,
                                },
                            },
                        },
                    }
                )
                + "\n"
            )

        # Running dispatch (guard_state='running', wrapper prematurely 'finished')
        with open(os.path.join(self.runs_dir, "run-live-1.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "run_id": "run-live-1",
                    "pid": 5501,
                    "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "work"],
                    "cwd": self.proj_one,
                    "model": "gemini-4-hydrogen-high",
                    "state": "finished",
                    "exit_code": 0,
                    "started_at": "2026-12-11T14:05:00Z",
                    "ended_at": "2026-12-11T14:05:10Z",
                },
                fh,
            )
        with open(os.path.join(self.guard_dir, "5501.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "guard_pid": 5501,
                    "run_id": "run-live-1",
                    "cwd": self.proj_one,
                    "state": "running",
                    "started_utc": "2026-12-11T14:05:00Z",
                },
                fh,
            )

        # Unguarded dispatch (security_flag=1) + agy_usage with separate thinking
        out_p = os.path.join(self.runs_dir, "run-ung-2.out")
        with open(out_p, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "model": "gemini-4-hydrogen-medium",
                    "usage": {
                        "input_tokens": 30,
                        "output_tokens": 120,
                        "thinking_tokens": 40,
                        "cache_read_tokens": 10,
                        "total_tokens": 150,
                    },
                },
                fh,
            )
        with open(os.path.join(self.runs_dir, "run-ung-2.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "run_id": "run-ung-2",
                    "pid": 5502,
                    "argv": [r"C:\bin\agy.exe", "--print", "work"],
                    "cwd": self.proj_one,
                    "model": "gemini-4-hydrogen-medium",
                    "state": "finished",
                    "exit_code": 0,
                    "started_at": "2026-12-11T14:02:00Z",
                    "ended_at": "2026-12-11T14:03:00Z",
                    "stdout_path": out_p,
                },
                fh,
            )

        # Malformed file for ingest-errors view
        with open(os.path.join(self.runs_dir, "broken-d3.json"), "w", encoding="utf-8") as fh:
            fh.write("{not-valid-json")

        # Quota fixture
        with open(os.path.join(self.data_dir, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "pools": {
                        "Gemini Models": {
                            "recorded_utc": "2026-12-11T14:04:00Z",
                            "weekly": {"remaining_fraction": 0.72, "reset_time": "2026-12-18T00:00:00Z"},
                            "5h": {"remaining_fraction": 0.0, "reset_time": "2026-12-11T19:00:00Z"},
                            "blocked": True,
                        }
                    }
                },
                fh,
            )

        self.cfg = tel_server.DashboardConfig(
            db_path=self.db_path,
            data_dir=self.data_dir,
            transcript_roots=[self.transcript_root],
            runs_dir=self.runs_dir,
            guard_runs_dir=self.guard_dir,
            host="127.0.0.1",
            port=0,
            idle_timeout_s=120.0,
            refresh_cooldown_s=1.0,
        )
        self.srv = tel_server.create_dashboard_server(self.cfg, run_ingest=True)

        # Seed additional quota snapshot, test_runs, findings, interventions for proj_one
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            proj_row = conn.execute("SELECT project_id FROM projects WHERE name = 'proj-one'").fetchone()
            self.pid_one = proj_row["project_id"]
            proj_empty_row = conn.execute("SELECT project_id FROM projects WHERE name = 'proj-empty'").fetchone()
            self.pid_empty = proj_empty_row["project_id"]
            with conn:
                conn.execute(
                    "INSERT INTO quota_snapshots (snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining, reset_utc, blocked, source_kind, attribution_status, quality) "
                    "VALUES ('snap-hist-0', '2026-12-11T13:00:00Z', 'Gemini Models', 0.85, 0.65, '2026-12-18T00:00:00Z', 0, 'quota_json', 'unattributable', 'reported')"
                )
                conn.execute(
                    "INSERT INTO iterations (iteration_id, project_id, iter_num, started_utc, outcome, quality) "
                    "VALUES ('iter-d3-1', ?, 1, '2026-12-11T14:00:00Z', 'verified', 'measured')",
                    (self.pid_one,),
                )
                conn.execute(
                    "INSERT INTO test_runs (test_run_id, iteration_id, project_id, command, execution_kind, passed, failed, errors, skipped, duration_s, exit_code, quality) "
                    "VALUES ('tr-d3-1', 'iter-d3-1', ?, 'python -B tests/run_tests.py --fast', 'deterministic_exec', 10, 0, 0, 1, 4.2, 0, 'measured')",
                    (self.pid_one,),
                )
                conn.execute(
                    "INSERT INTO findings (finding_id, iteration_id, project_id, severity, category, origin, status, file_ref, quality) "
                    "VALUES ('F-D3-1', 'iter-d3-1', ?, 'medium', 'security', 'audit', 'open', 'server.py', 'declared')",
                    (self.pid_one,),
                )
                conn.execute(
                    "INSERT INTO interventions (intervention_id, project_id, iteration_id, kind, actor, reason, timestamp_utc, quality) "
                    "VALUES ('int-d3-1', ?, 'iter-d3-1', 'approval', 'supervisor', 'pending review', '2026-12-11T14:04:30Z', 'declared')",
                    (self.pid_one,),
                )
        finally:
            conn.close()

        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()
        self.port = self.srv.server_port

    def tearDown(self):
        self.srv.stop()
        self.thread.join(timeout=3.0)
        shutil.rmtree(self.root, ignore_errors=True)

    def _raw_req(self, method, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            hdrs = dict(headers or {})
            if "Host" not in hdrs:
                hdrs["Host"] = f"127.0.0.1:{self.port}"
            conn.request(method, path, headers=hdrs)
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def _authenticate(self):
        parsed = urllib.parse.urlsplit(self.srv.launch_url)
        status, hdrs, _ = self._raw_req("GET", f"{parsed.path}?{parsed.query}")
        self.assertEqual(status, 302)
        set_cookie = hdrs.get("Set-Cookie") or hdrs.get("set-cookie") or ""
        return set_cookie.split(";", 1)[0].strip()

    def test_static_js_and_served_html_safety_and_design_system(self):
        with _guard_non_loopback_sockets():
            cookie = self._authenticate()

            # 1. Served HTML has no inline <script>, no style= attributes, no inline event handlers, no external CDN URLs
            st_html, _, b_html = self._raw_req("GET", "/", headers={"Cookie": cookie})
            self.assertEqual(st_html, 200)
            html = b_html.decode("utf-8")

            # Every <script> must have src="/static/..." and empty inline body
            scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, flags=re.I | re.S)
            self.assertTrue(scripts, "Expected module script tag in served HTML")
            for attrs, body in scripts:
                self.assertIn('src="/static/', attrs)
                self.assertEqual(body.strip(), "", "Inline <script> body must be empty")

            # No inline style attributes or inline event handlers in HTML
            self.assertIsNone(re.search(r"\bstyle\s*=", html, flags=re.I), "Served HTML must not have style= attributes")
            self.assertIsNone(re.search(r"\bon[a-z]+\s*=", html, flags=re.I), "Served HTML must not have inline event handlers")
            self.assertNotIn("http://", html.lower())
            self.assertNotIn("https://", html.lower())

            for route_hash in ("#overview", "#projects", "#project", "#live", "#tokens", "#models", "#efficiency", "#quality", "#quota", "#dispatches", "#reports", "#ingest-errors"):
                self.assertIn(route_hash, html)
            for ctrl_id in ("project-select", "theme-toggle", "refresh-btn", "last-ingest"):
                self.assertIn(ctrl_id, html)

            # 2. Every static JS asset (served via allowlist AND on disk) passes strict DOM safety rules
            static_dir = os.path.join(TOOLS_DIR, "telemetry", "static")
            disk_js = sorted(glob.glob(os.path.join(static_dir, "*.js")))
            self.assertTrue(disk_js)
            served_js_paths = [p for p in tel_server._STATIC_ASSETS if p.endswith(".js")]
            self.assertEqual(len(served_js_paths), len(disk_js))

            forbidden_patterns = [
                (r"\binnerHTML\b", "innerHTML"),
                (r"\bouterHTML\b", "outerHTML"),
                (r"\binsertAdjacentHTML\b", "insertAdjacentHTML"),
                (r"document\.write\b", "document.write"),
                (r"\beval\s*\(", "eval()"),
                (r"\bnew\s+Function\b", "new Function"),
                (r"\bon(?:click|load|error|change|input|submit|focus|blur|keydown|keyup|mouseover)\s*=", "inline event handler"),
            ]

            for url_path in served_js_paths:
                st_j, _, b_j = self._raw_req("GET", url_path, headers={"Cookie": cookie})
                self.assertEqual(st_j, 200, url_path)
                js_text = b_j.decode("utf-8")
                for pat, label in forbidden_patterns:
                    self.assertIsNone(re.search(pat, js_text), f"{url_path} contains forbidden {label}")
                js_urls_stripped = js_text.lower().replace("http://www.w3.org/2000/svg", "")
                self.assertNotIn("http://", js_urls_stripped)
                self.assertNotIn("https://", js_urls_stripped)

            # 3. Design system CSS checks
            st_css, _, b_css = self._raw_req("GET", "/static/style.css", headers={"Cookie": cookie})
            self.assertEqual(st_css, 200)
            css = b_css.decode("utf-8")
            for needle in (
                ":root",
                "prefers-color-scheme: dark",
                '[data-theme="dark"]',
                "prefers-reduced-motion",
                ":focus-visible",
                "--space-2: 8px",
                "overflow-x: auto",
            ):
                self.assertIn(needle, css)
            self.assertNotIn("http://", css.lower())
            self.assertNotIn("https://", css.lower())

    def test_fixture_db_endpoints_for_all_views(self):
        with _guard_non_loopback_sockets():
            cookie = self._authenticate()

            # Overview
            st, _, body = self._raw_req("GET", "/api/overview", headers={"Cookie": cookie})
            self.assertEqual(st, 200)
            ov = json.loads(body)
            self.assertTrue(ov["ok"])
            self.assertIsNotNone(ov.get("last_ingest_utc"))
            self.assertEqual(ov.get("last_ingest_quality"), "measured")
            self.assertEqual(ov["global"]["claude"]["output_tokens"], 200)
            self.assertEqual(ov["global"]["claude"]["thinking_tokens"], 60)
            self.assertEqual(ov["global"]["claude"]["cache_read_tokens"], 400)
            self.assertEqual(ov["global"]["agy"]["output_tokens"], 120)
            self.assertEqual(ov["global"]["agy"]["thinking_tokens"], 40)
            self.assertEqual(ov["global"]["dispatches"]["security_flags"], 1)
            self.assertEqual(ov["global"]["dispatches"]["disagreements"], 1)

            # Projects
            st_pr, _, b_pr = self._raw_req("GET", "/api/projects", headers={"Cookie": cookie})
            self.assertEqual(st_pr, 200)
            pr = json.loads(b_pr)
            self.assertEqual(pr["count"], 2)

            # Project detail (populated + empty project)
            st_p1, _, b_p1 = self._raw_req("GET", f"/api/project/{self.pid_one}", headers={"Cookie": cookie})
            self.assertEqual(st_p1, 200)
            p1 = json.loads(b_p1)["project"]
            self.assertEqual(len(p1["sessions"]), 1)
            self.assertEqual(len(p1["dispatches_list"]), 2)
            self.assertEqual(len(p1["test_runs"]), 1)
            self.assertEqual(len(p1["findings"]), 1)
            self.assertEqual(len(p1["interventions"]), 1)

            st_p2, _, b_p2 = self._raw_req("GET", f"/api/project/{self.pid_empty}", headers={"Cookie": cookie})
            self.assertEqual(st_p2, 200)
            p2 = json.loads(b_p2)["project"]
            self.assertEqual(p2["sessions"], [])
            self.assertEqual(p2["dispatches_list"], [])
            self.assertEqual(p2["test_runs"], [])
            self.assertEqual(p2["findings"], [])

            # Live
            st_lv, _, b_lv = self._raw_req("GET", f"/api/live?project={self.pid_one}", headers={"Cookie": cookie})
            self.assertEqual(st_lv, 200)
            lv = json.loads(b_lv)
            self.assertTrue(lv["ok"])
            self.assertTrue(lv["server_utc"])
            self.assertEqual(len(lv["running_dispatches"]), 1)
            run_d = lv["running_dispatches"][0]
            self.assertEqual(run_d["run_id"], "run-live-1")
            self.assertEqual(run_d["requested_model"], "gemini-4-hydrogen-high")
            self.assertEqual(run_d["guard_state"], "running")
            self.assertEqual(run_d["wrapper_state"], "finished")
            self.assertEqual(run_d["guarded"], 1)
            self.assertEqual(len(lv["blocked_pools"]), 1)
            self.assertEqual(len(lv["pending_approvals"]), 1)
            self.assertEqual(len(lv["open_findings"]), 1)
            self.assertEqual(len(lv["ingest_errors"]), 1)

            # Tokens (Claude vs agy separated, thinking never added, cache_write unavailable on agy)
            st_tk, _, b_tk = self._raw_req("GET", f"/api/tokens?group=project&project={self.pid_one}", headers={"Cookie": cookie})
            self.assertEqual(st_tk, 200)
            tk = json.loads(b_tk)
            sources = {it["source"]: it for it in tk["items"]}
            self.assertEqual(sources["claude"]["output_tokens"], 200)
            self.assertEqual(sources["claude"]["thinking_tokens"], 60)
            self.assertEqual(sources["claude"]["cache_write_tokens"], 80)
            self.assertEqual(sources["claude"]["cache_write_quality"], "measured")
            self.assertEqual(sources["agy"]["output_tokens"], 120)
            self.assertEqual(sources["agy"]["thinking_tokens"], 40)
            self.assertIsNone(sources["agy"]["cache_write_tokens"])
            self.assertEqual(sources["agy"]["cache_write_quality"], "unavailable")

            # Quota (account-wide, multiple snapshots, no project column)
            st_q, _, b_q = self._raw_req("GET", "/api/quota", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            qj = json.loads(b_q)
            self.assertEqual(qj["snapshots_total"], 2)
            self.assertEqual(len(qj["snapshots"]), 2)
            for s in qj["snapshots"]:
                self.assertNotIn("project", s)
                self.assertNotIn("project_id", s)

            # Dispatches
            st_dp, _, b_dp = self._raw_req("GET", "/api/dispatches", headers={"Cookie": cookie})
            self.assertEqual(st_dp, 200)
            dpj = json.loads(b_dp)
            self.assertEqual(dpj["count"], 2)
            by_run = {d["run_id"]: d for d in dpj["dispatches"]}
            self.assertEqual(by_run["run-ung-2"]["guarded"], 0)
            self.assertEqual(by_run["run-ung-2"]["security_flag"], 1)
            self.assertEqual(by_run["run-live-1"]["disagreement_flag"], 1)

            # Ingest errors
            st_er, _, b_er = self._raw_req("GET", "/api/ingest-errors", headers={"Cookie": cookie})
            self.assertEqual(st_er, 200)
            erj = json.loads(b_er)
            self.assertEqual(erj["count"], 1)
            self.assertEqual(erj["errors"][0]["file_name"], "broken-d3.json")

    def test_d3_audit_fixes_api_and_static_checks(self):
        with _guard_non_loopback_sockets():
            cookie = self._authenticate()

            # Add guard-only utility call + guard-only real dispatch + duplicate project names
            with open(os.path.join(self.guard_dir, "5599.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "guard_pid": 5599,
                    "cwd": self.proj_one,
                    "args_preview": "-p /usage --output-format json",
                    "state": "exited",
                    "exit_code": 0,
                    "started_utc": "2026-12-11T14:06:00Z",
                    "ended_utc": "2026-12-11T14:06:07Z",
                }, fh)
            dup_a = os.path.join(self.root, "dupA", "same-name")
            dup_b = os.path.join(self.root, "dupB", "same-name")
            os.makedirs(dup_a, exist_ok=True)
            os.makedirs(dup_b, exist_ok=True)
            with open(os.path.join(self.guard_dir, "5598.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "guard_pid": 5598,
                    "run_id": "run-guard-only-dup",
                    "cwd": dup_a,
                    "args_preview": "--print implement feature",
                    "state": "exited",
                    "exit_code": 0,
                    "started_utc": "2026-12-11T14:07:00Z",
                    "ended_utc": "2026-12-11T14:07:30Z",
                }, fh)
            self.cfg.projects.extend([dup_a, dup_b])

            # Test failing fetch_usage via /api/refresh?quota=1: must show error and NEVER fabricate
            self.cfg.usage_fetcher = lambda: {"status": "unknown", "error": "simulated usage CLI failure", "attempts": 2}
            time.sleep(1.1)
            st_rf, _, b_rf = self._raw_req("GET", "/api/refresh?quota=1", headers={"Cookie": cookie})
            self.assertEqual(st_rf, 200)
            rf = json.loads(b_rf)
            self.assertFalse(rf["quota_refresh"]["ok"])
            self.assertIn("simulated usage CLI failure", rf["quota_refresh"]["error"])

            # Verify no fabricated snapshot was added
            st_q0, _, b_q0 = self._raw_req("GET", "/api/quota", headers={"Cookie": cookie})
            self.assertEqual(st_q0, 200)
            self.assertEqual(json.loads(b_q0)["snapshots_total"], 2)

            # Test successful fetch_usage via /api/refresh?quota=1: records quality='measured' with reset times
            self.cfg.usage_fetcher = lambda: {
                "status": "known",
                "fetched_utc": "2026-12-11T14:20:00Z",
                "pools": {
                    "Gemini Models": {
                        "status": "known",
                        "weekly": {"remaining_fraction": 0.47, "reset_time": "2026-12-18T00:00:00Z"},
                        "5h": {"remaining_fraction": 0.55, "reset_time": "2026-12-11T19:20:00Z"},
                    }
                },
            }
            time.sleep(1.1)
            st_r2, _, b_r2 = self._raw_req("GET", "/api/refresh?quota=1", headers={"Cookie": cookie})
            self.assertEqual(st_r2, 200)
            r2 = json.loads(b_r2)
            self.assertTrue(r2["quota_refresh"]["ok"])
            self.assertEqual(r2["quota_refresh"]["quality"], "measured")

            st_q1, _, b_q1 = self._raw_req("GET", "/api/quota", headers={"Cookie": cookie})
            q1 = json.loads(b_q1)
            self.assertEqual(q1["snapshots_total"], 3)
            self.assertEqual(q1["latest"][0]["quality"], "measured")
            self.assertEqual(q1["latest"][0]["weekly_reset_utc"], "2026-12-18T00:00:00Z")
            self.assertEqual(q1["latest"][0]["h5_reset_utc"], "2026-12-11T19:20:00Z")
            self.assertTrue(q1["server_utc"])

            # Dispatches API: utility excluded from overview dispatch total, guard-only has guarded=1
            st_ov, _, b_ov = self._raw_req("GET", "/api/overview", headers={"Cookie": cookie})
            ov = json.loads(b_ov)
            self.assertEqual(ov["global"]["dispatches"]["total"], 3)
            self.assertEqual(ov["global"]["dispatches"]["utility_calls"], 1)

            st_du, _, b_du = self._raw_req("GET", "/api/dispatches?kind=utility", headers={"Cookie": cookie})
            du = json.loads(b_du)
            self.assertEqual(du["count"], 1)
            self.assertEqual(du["dispatches"][0]["dispatch_kind"], "utility")
            self.assertEqual(du["dispatches"][0]["guarded"], 1)

            # Duplicate project names disambiguated and empty flag present
            st_pr, _, b_pr = self._raw_req("GET", "/api/projects", headers={"Cookie": cookie})
            pr = json.loads(b_pr)
            same_projs = [p for p in pr["projects"] if p["name"] == "same-name"]
            self.assertEqual(len(same_projs), 2)
            self.assertNotEqual(same_projs[0]["display_name"], same_projs[1]["display_name"])
            empty_proj = next(p for p in pr["projects"] if p["name"] == "proj-empty")
            self.assertFalse(empty_proj["has_data"])

            # Static HTML/JS checks for D3 fixes
            html = self._raw_req("GET", "/", headers={"Cookie": cookie})[2].decode("utf-8")
            self.assertIn("show-empty-projects", html)
            views_js = self._raw_req("GET", "/static/views.js", headers={"Cookie": cookie})[2].decode("utf-8")
            charts_js = self._raw_req("GET", "/static/charts.js", headers={"Cookie": cookie})[2].decode("utf-8")
            comp_js = self._raw_req("GET", "/static/components.js", headers={"Cookie": cookie})[2].decode("utf-8")
            self.assertIn("Output Tokens by Project", views_js)
            self.assertIn("Cache Read Tokens by Project", views_js)
            self.assertIn("Utility calls", views_js)
            self.assertIn("Refresh Quota", views_js)
            self.assertIn("rotate(-30", charts_js)
            self.assertIn("maxChars = rotateLabels ? 44 : 20", charts_js)
            self.assertIn("fullLabel", charts_js)
            self.assertIn("stale (>1h)", comp_js)

    def test_d4_reports_api_downloads_and_temp_cleanup(self):
        temp_dir = self.srv.report_temp_dir
        self.assertTrue(os.path.isdir(temp_dir))

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()

            # Insert a project-scoped evidence file inside evidence_dir
            ev_dir = self.cfg.evidence_dir
            os.makedirs(ev_dir, exist_ok=True)
            ev_path = os.path.join(ev_dir, "proj-one-ev.json")
            ev_bytes = b'{"verified":true}\n'
            with open(ev_path, "wb") as fh:
                fh.write(ev_bytes)
            ev_sha = hashlib.sha256(ev_bytes).hexdigest()
            conn = tel_schema.connect(self.db_path, auto_migrate=False)
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO evidence (sha256, project_id, media_type, redacted_label, stored_path, size_bytes, quality) "
                        "VALUES (?, ?, 'application/json', 'proj-one-ev.json', 'proj-one-ev.json', ?, 'measured')",
                        (ev_sha, self.pid_one, len(ev_bytes)),
                    )
            finally:
                conn.close()

            # GET-only enforcement
            st_post, _, _ = self._raw_req("POST", "/api/reports", headers={"Cookie": cookie})
            self.assertEqual(st_post, 405)

            # Invalid period / unknown project rejected
            st_badp, _, _ = self._raw_req("GET", "/api/reports?period=year", headers={"Cookie": cookie})
            self.assertEqual(st_badp, 400)
            st_unk, _, _ = self._raw_req("GET", "/api/reports?project=deadbeef1234", headers={"Cookie": cookie})
            self.assertEqual(st_unk, 404)

            # Generate report + opaque download links for pid_one
            st_rep, _, b_rep = self._raw_req("GET", f"/api/reports?period=all&project={self.pid_one}", headers={"Cookie": cookie})
            self.assertEqual(st_rep, 200)
            rj = json.loads(b_rep)
            self.assertTrue(rj["ok"])
            self.assertIsNone(rj["evidence_error"])
            dl_by_fmt = {d["filename"]: d for d in rj["downloads"]}
            self.assertIn("report.md", dl_by_fmt)
            self.assertIn("report.html", dl_by_fmt)
            self.assertIn("totals.csv", dl_by_fmt)
            zip_name = f"evidence-{self.pid_one[:8]}.zip"
            self.assertIn(zip_name, dl_by_fmt)

            # Download HTML (no <script>), MD, CSV, and ZIP
            st_h, _, b_h = self._raw_req("GET", dl_by_fmt["report.html"]["url"], headers={"Cookie": cookie})
            self.assertEqual(st_h, 200)
            self.assertNotIn(b"<script", b_h.lower())

            st_z, _, b_z = self._raw_req("GET", dl_by_fmt[zip_name]["url"], headers={"Cookie": cookie})
            self.assertEqual(st_z, 200)
            with zipfile.ZipFile(io.BytesIO(b_z), "r") as zf:
                self.assertIn("SHA256SUMS", zf.namelist())
                self.assertIn(f"evidence/{ev_sha[:12]}-proj-one-ev.json", zf.namelist())

            # Unknown opaque id and traversal refused
            st_nf, _, _ = self._raw_req("GET", "/api/reports/download/nonexistent_opaque_id_123", headers={"Cookie": cookie})
            self.assertEqual(st_nf, 404)
            st_tr, _, _ = self._raw_req("GET", "/api/reports/download/%2e%2e/secret", headers={"Cookie": cookie})
            self.assertEqual(st_tr, 403)

        # Shutdown must delete report temp folder
        self.srv.stop()
        self.assertFalse(os.path.exists(temp_dir), "Report temp folder must be deleted on server shutdown")

    def test_d5_models_efficiency_and_quality_endpoints_and_rules(self):
        # Seed rich telemetry triggering all 9 efficiency rules, quality baseline/final, and model comparisons
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                # 14 responses in one session/iteration window:
                # - repeated identical command hash (3x) -> EFF-02
                # - high cache reads (> 130k avg) -> EFF-04
                # - idle gap (2200s) -> EFF-09
                # - 4 short polling responses during dispatch window -> EFF-03
                # - >12 responses in iteration window -> EFF-01
                conn.execute(
                    "INSERT OR REPLACE INTO iterations (iteration_id, project_id, iter_num, started_utc, outcome, correction_count, quality) "
                    "VALUES ('iter-d5-eff', ?, 2, '2026-12-11T15:00:00Z', 'corrected', 2, 'measured')",
                    (self.pid_one,),
                )
                conn.execute(
                    "INSERT INTO dispatches (dispatch_id, project_id, iteration_id, run_id, requested_model, actual_model, "
                    "guard_state, guard_started_utc, guard_ended_utc, guard_exit_code, guard_duration_s, guard_quality, "
                    "wrapper_argv0, wrapper_state, wrapper_exit_code, disagreement_flag, disagreement_reason, guarded, security_flag, "
                    "authoritative_status, time_source, dispatch_kind, quality) "
                    "VALUES ('disp-d5-poll', ?, 'iter-d5-eff', 'run-d5-poll', 'gemini-4-hydrogen-medium', 'gemini-4-hydrogen-medium', "
                    "'exited', '2026-12-11T15:00:10Z', '2026-12-11T15:05:00Z', 0, 290.0, 'measured', "
                    "'agy-guard.exe', 'finished', 0, 0, NULL, 1, 0, 'exited', 'guard', 'dispatch', 'measured')",
                    (self.pid_one,),
                )
                # 4 utility calls on pid_one -> utility ratio > 0.35 (EFF-08)
                for u_i in range(4):
                    conn.execute(
                        "INSERT INTO dispatches (dispatch_id, project_id, run_id, guard_state, guard_started_utc, guard_ended_utc, "
                        "guarded, security_flag, authoritative_status, time_source, dispatch_kind, quality) "
                        "VALUES (?, ?, ?, 'exited', '2026-12-11T15:06:00Z', '2026-12-11T15:06:05Z', 1, 0, 'exited', 'guard', 'utility', 'measured')",
                        (f"util-d5-{u_i}", self.pid_one, f"run-util-d5-{u_i}"),
                    )
                conn.execute(
                    "INSERT INTO activities (activity_id, project_id, iteration_id, dispatch_id, requested_model, actual_model, "
                    "computed_category, computed_risk, declared_risk, language, size_band, dev_tokens, supervision_tokens, "
                    "supervision_responses, brief_utc, verdict_utc, test_pass, test_fail, defect_count, correction_iterations, "
                    "verified_outcome, verified_by_claude, classification_source, quality) "
                    "VALUES ('act-d5-1', ?, 'iter-d5-eff', 'disp-d5-poll', 'gemini-4-hydrogen-medium', 'gemini-4-hydrogen-medium', "
                    "'feature', 'medium', 'medium', 'python', 'S', 500, 1200, 14, '2026-12-11T15:00:00Z', '2026-12-11T15:45:00Z', "
                    "10, 1, 1, 2, 'verified', 1, 'computed', 'measured')",
                    (self.pid_one,),
                )
                conn.execute(
                    "INSERT INTO sessions (session_id, project_id, started_utc, ended_utc, plugin_version, quality) "
                    "VALUES ('sess-d5-eff', ?, '2026-12-11T15:00:00Z', '2026-12-11T15:45:00Z', '0.11.0', 'measured')",
                    (self.pid_one,),
                )
                cmd_hash_json = json.dumps(["deadbeef12345678"])
                resp_specs = [
                    ("r-d5-0", "2026-12-11T15:00:20Z", 20, 150000, cmd_hash_json, 1),
                    ("r-d5-1", "2026-12-11T15:00:40Z", 25, 150000, cmd_hash_json, 1),
                    ("r-d5-2", "2026-12-11T15:01:00Z", 30, 150000, cmd_hash_json, 1),
                    ("r-d5-3", "2026-12-11T15:01:20Z", 15, 150000, "[]", 1),
                ]
                for i in range(4, 14):
                    ts = f"2026-12-11T15:{10 + i:02d}:00Z" if i < 13 else "2026-12-11T15:59:00Z"
                    resp_specs.append((f"r-d5-{i}", ts, 100, 150000, "[]", 0))
                for rid, ts, out_t, cr_t, ch_j, htu in resp_specs:
                    conn.execute(
                        "INSERT INTO claude_responses (request_id, session_id, project_id, timestamp_utc, model, "
                        "input_tokens, output_tokens, thinking_tokens, cache_read_tokens, command_hashes_json, has_tool_use, quality) "
                        "VALUES (?, 'sess-d5-eff', ?, ?, 'claude-opus-5-5', 10, ?, 0, ?, ?, ?, 'measured')",
                        (rid, self.pid_one, ts, out_t, cr_t, ch_j, htu),
                    )
                conn.execute(
                    "INSERT INTO test_runs (test_run_id, iteration_id, project_id, command, execution_kind, passed, failed, errors, skipped, duration_s, exit_code, role, quality) "
                    "VALUES ('tr-d5-2', 'iter-d5-eff', ?, 'pytest', 'deterministic_exec', 12, 1, 0, 0, 2.5, 1, 'final_verified', 'measured')",
                    (self.pid_one,),
                )
                conn.execute(
                    "INSERT INTO test_failures (failure_id, test_run_id, test_name, classification, summary, quality) "
                    "VALUES ('tf-d5-1', 'tr-d5-2', 'test_edge', 'new', 'AssertionError', 'measured')"
                )
        finally:
            conn.close()

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()

            st_m, _, b_m = self._raw_req("GET", "/api/models", headers={"Cookie": cookie})
            self.assertEqual(st_m, 200)
            jm = json.loads(b_m)
            self.assertTrue(jm["ok"])
            self.assertTrue(jm["suggestions_only"])
            self.assertIn("comparisons", jm)
            self.assertIn("model", jm["comparisons"])
            self.assertIn("language", jm["comparisons"])
            self.assertIn("category", jm["comparisons"])
            self.assertIn("project", jm["comparisons"])
            self.assertIn("plugin_version", jm["comparisons"])
            self.assertTrue(any(c["insufficient_data"] for c in jm["comparisons"]["model"]))

            st_e, _, b_e = self._raw_req("GET", f"/api/efficiency?project={self.pid_one}", headers={"Cookie": cookie})
            self.assertEqual(st_e, 200)
            je = json.loads(b_e)
            self.assertTrue(je["ok"])
            self.assertEqual(len(je["rules_catalog"]), 9)
            triggered = {f["rule_id"] for f in je["findings"]}
            # All 9 efficiency rules triggered on seeded fixture
            for rule_id in ("EFF-01", "EFF-02", "EFF-03", "EFF-04", "EFF-05", "EFF-06", "EFF-07", "EFF-08", "EFF-09"):
                self.assertIn(rule_id, triggered, f"Expected {rule_id} in {triggered}")
            for f in je["findings"]:
                self.assertTrue(f["evidence_route"].startswith("#"))
                self.assertTrue(f["threshold"])

            st_q, _, b_q = self._raw_req("GET", f"/api/quality?project={self.pid_one}", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            jq = json.loads(b_q)
            self.assertTrue(jq["ok"])
            self.assertEqual(len(jq["baseline_vs_final"]), 1)
            self.assertEqual(jq["baseline_vs_final"][0]["baseline_passed"], 10)
            self.assertEqual(jq["baseline_vs_final"][0]["final_passed"], 12)
            self.assertEqual(jq["test_failures_summary"]["new"], 1)
            self.assertGreaterEqual(len(jq["findings"]), 1)
            self.assertGreaterEqual(len(jq["corrections"]), 1)
            self.assertGreaterEqual(len(jq["interventions"]), 1)

            # Verify new view functions in static JS
            _, _, views_b = self._raw_req("GET", "/static/views.js", headers={"Cookie": cookie})
            views_js = views_b.decode("utf-8")
            self.assertIn("renderModelsView", views_js)
            self.assertIn("renderEfficiencyView", views_js)
            self.assertIn("renderQualityView", views_js)

    def test_aud_d6_01_quality_single_unavailable_run_and_ui_strings(self):
        conn = tel_schema.connect(self.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM test_run_parts WHERE test_run_id IN (SELECT test_run_id FROM test_runs WHERE project_id = ?)", (self.pid_empty,))
                conn.execute("DELETE FROM test_failures WHERE test_run_id IN (SELECT test_run_id FROM test_runs WHERE project_id = ?)", (self.pid_empty,))
                conn.execute("DELETE FROM test_runs WHERE project_id = ?", (self.pid_empty,))
                conn.execute(
                    "INSERT INTO test_runs (test_run_id, iteration_id, project_id, command, execution_kind, passed, failed, errors, skipped, duration_s, exit_code, quality) "
                    "VALUES ('state_test:proj2:1', NULL, ?, 'dotnet test', 'deterministic_exec', NULL, NULL, NULL, NULL, 1.5, 1, 'unavailable')",
                    (self.pid_empty,),
                )
        finally:
            conn.close()

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()
            st_q, _, b_q = self._raw_req("GET", f"/api/quality?project={self.pid_empty}", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            jq = json.loads(b_q)
            self.assertTrue(jq["ok"])
            self.assertEqual(len(jq["baseline_vs_final"]), 1)
            row = jq["baseline_vs_final"][0]
            self.assertFalse(row["has_baseline_final"])
            self.assertIsNone(row["baseline_passed"])
            self.assertIsNone(row["final_passed"])
            self.assertFalse(row["latest_counts_available"])
            self.assertEqual(row["latest_exit_code"], 1)
            self.assertEqual(row["quality"], "unavailable")

            _, _, views_b = self._raw_req("GET", "/static/views.js", headers={"Cookie": cookie})
            views_js = views_b.decode("utf-8")
            self.assertIn("run failed (exit", views_js)
            self.assertIn("test counts unavailable", views_js)
            self.assertIn("run passed", views_js)
            self.assertIn("not recorded", views_js)
            self.assertIn("latest_parts", views_js)
            self.assertIn("Assemblies", views_js)

    def test_aud_d6_02_per_assembly_parts_api(self):
        conn = tel_schema.connect(self.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM test_run_parts WHERE test_run_id IN (SELECT test_run_id FROM test_runs WHERE project_id = ?)", (self.pid_empty,))
                conn.execute("DELETE FROM test_failures WHERE test_run_id IN (SELECT test_run_id FROM test_runs WHERE project_id = ?)", (self.pid_empty,))
                conn.execute("DELETE FROM test_runs WHERE project_id = ?", (self.pid_empty,))
                conn.execute(
                    "INSERT INTO test_runs (test_run_id, iteration_id, project_id, command, execution_kind, passed, failed, errors, skipped, duration_s, exit_code, quality) "
                    "VALUES ('state_test:proj2:vs', NULL, ?, 'dotnet test', 'deterministic_exec', 2502, 34, 0, 3, 3.0, 1, 'reported')",
                    (self.pid_empty,),
                )
                conn.execute(
                    "INSERT INTO test_run_parts (part_id, test_run_id, part_index, assembly, passed, failed, errors, skipped, total, duration_s, quality) "
                    "VALUES ('state_test:proj2:vs:part:0', 'state_test:proj2:vs', 0, 'VoxStride.Tests.Windows.dll', 42, 31, 0, 3, 76, 1.0, 'reported')"
                )
                conn.execute(
                    "INSERT INTO test_run_parts (part_id, test_run_id, part_index, assembly, passed, failed, errors, skipped, total, duration_s, quality) "
                    "VALUES ('state_test:proj2:vs:part:1', 'state_test:proj2:vs', 1, 'VoxStride.Tests.dll', 2460, 3, 0, 0, 2463, 2.0, 'reported')"
                )
        finally:
            conn.close()

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()
            st_q, _, b_q = self._raw_req("GET", f"/api/quality?project={self.pid_empty}", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            jq = json.loads(b_q)
            row = jq["baseline_vs_final"][0]
            self.assertEqual((row["latest_passed"], row["latest_failed"], row["latest_skipped"], row["latest_total"]), (2502, 34, 3, 2539))
            self.assertEqual(len(row["latest_parts"]), 2)
            self.assertEqual(row["latest_parts"][0]["assembly"], "VoxStride.Tests.Windows.dll")
            self.assertEqual(row["latest_parts"][1]["assembly"], "VoxStride.Tests.dll")

            st_p, _, b_p = self._raw_req("GET", f"/api/project/{self.pid_empty}", headers={"Cookie": cookie})
            self.assertEqual(st_p, 200)
            jp = json.loads(b_p)["project"]
            self.assertEqual(len(jp["test_runs"]), 1)
            self.assertEqual(len(jp["test_runs"][0]["parts"]), 2)

    def test_aud_q_01_quota_api_and_views_js(self):
        conn = tel_schema.connect(self.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM quota_snapshots")
                snaps = [
                    ("q-1b", "2026-12-10T22:59:46Z", "Gemini Models", 0.8056284189224243, 0.7579400539398193, "before", "p1:it:1", 1),
                    ("q-1a", "2026-12-10T23:21:44Z", "Gemini Models", 0.7988511323928833, 0.7472469210624695, "after", "p1:it:1", 1),
                    ("q-2b", "2026-12-10T23:43:45Z", "Gemini Models", 0.803047239780426, 0.7476155161857605, "before", "p1:it:2", 2),
                    ("q-2a", "2026-12-10T23:45:56Z", "Gemini Models", 0.797998309135437, 0.7438356280326843, "after", "p1:it:2", 2),
                ]
                for sid, ts, pool, wk, h5, srole, pkey, itn in snaps:
                    conn.execute(
                        "INSERT INTO quota_snapshots (snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining, blocked, source_kind, attribution_status, snapshot_role, pair_key, iteration_num, quality) "
                        "VALUES (?, ?, ?, ?, ?, 0, 'state_usage_snapshot', 'unattributable', ?, ?, ?, 'reported')",
                        (sid, ts, pool, wk, h5, srole, pkey, itn),
                    )
        finally:
            conn.close()

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()
            st_q, _, b_q = self._raw_req("GET", "/api/quota", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            jq = json.loads(b_q)
            self.assertIn("may include other usage", jq.get("caveat", ""))
            tot = jq["consumption_totals"][0]
            self.assertAlmostEqual(tot["weekly_consumed_total"], 0.01183, delta=1e-5)
            self.assertAlmostEqual(tot["h5_consumed_total"], 0.014473, places=6)
            self.assertAlmostEqual(tot["weekly_replenished_total"], 0.004196, places=6)
            self.assertAlmostEqual(tot["weekly_net_change"], 0.007630, places=6)

            st_ov, _, b_ov = self._raw_req("GET", "/api/overview", headers={"Cookie": cookie})
            self.assertEqual(st_ov, 200)
            jov = json.loads(b_ov)
            self.assertIn("may include other usage", jov["global"]["quota"].get("caveat", ""))
            self.assertAlmostEqual(jov["global"]["quota"]["consumption_totals"][0]["weekly_consumed_total"], 0.01183, delta=1e-5)

            _, _, views_b = self._raw_req("GET", "/static/views.js", headers={"Cookie": cookie})
            views_js = views_b.decode("utf-8")
            self.assertIn("may include other usage", views_js)
            self.assertIn("net change", views_js)
            self.assertIn("replenished_during_dispatch", views_js)

    def test_aud_t_01_quality_and_project_roles_and_none_fallback(self):
        conn = tel_schema.connect(self.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM test_run_parts WHERE test_run_id IN (SELECT test_run_id FROM test_runs WHERE project_id = ?)", (self.pid_empty,))
                conn.execute("DELETE FROM test_failures WHERE test_run_id IN (SELECT test_run_id FROM test_runs WHERE project_id = ?)", (self.pid_empty,))
                conn.execute("DELETE FROM test_runs WHERE project_id = ?", (self.pid_empty,))
                # Only developer_reported + supervisor_intermediate (no final_verified!)
                conn.execute(
                    "INSERT INTO test_runs (test_run_id, iteration_id, project_id, command, execution_kind, passed, failed, errors, skipped, duration_s, exit_code, role, recorded_utc, quality) "
                    "VALUES ('dev_report:e:1', NULL, ?, 'dev-report iteration 1', 'deterministic_exec', 100, 0, 0, 0, 1.0, 0, 'developer_reported', '2026-12-10T23:20:00Z', 'reported')",
                    (self.pid_empty,),
                )
                conn.execute(
                    "INSERT INTO test_runs (test_run_id, iteration_id, project_id, command, execution_kind, passed, failed, errors, skipped, duration_s, exit_code, role, recorded_utc, quality) "
                    "VALUES ('state_test:e:1', NULL, ?, 'dotnet test', 'deterministic_exec', 2502, 34, 0, 3, 476.3, 1, 'supervisor_intermediate', '2026-12-10T23:31:40Z', 'reported')",
                    (self.pid_empty,),
                )
        finally:
            conn.close()

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()
            st_q, _, b_q = self._raw_req("GET", f"/api/quality?project={self.pid_empty}", headers={"Cookie": cookie})
            self.assertEqual(st_q, 200)
            jq = json.loads(b_q)
            row = jq["baseline_vs_final"][0]
            self.assertFalse(row["has_final_verified"])
            self.assertIsNone(row["final_passed"])
            self.assertEqual(row["final_status_label"], "No final verified test result recorded")
            self.assertEqual(len(jq["test_runs_by_role"]["final_verified"]), 0)
            self.assertEqual(len(jq["test_runs_by_role"]["supervisor_intermediate"]), 1)
            self.assertEqual(len(jq["test_runs_by_role"]["developer_reported"]), 1)

            st_p, _, b_p = self._raw_req("GET", f"/api/project/{self.pid_empty}", headers={"Cookie": cookie})
            self.assertEqual(st_p, 200)
            jp = json.loads(b_p)["project"]
            self.assertIsNone(jp["final_verified_test_run"])
            self.assertEqual(jp["final_verified_message"], "No final verified test result recorded")
            self.assertEqual({t["role"] for t in jp["test_runs"]}, {"developer_reported", "supervisor_intermediate"})

            _, _, views_b = self._raw_req("GET", "/static/views.js", headers={"Cookie": cookie})
            views_js = views_b.decode("utf-8")
            self.assertIn("No final verified test result recorded", views_js)
            self.assertIn("final_verified", views_js)
            self.assertIn("supervisor_intermediate", views_js)
            self.assertIn("developer_reported", views_js)
            self.assertIn("No selection decision recorded (manual choice)", views_js)
            self.assertIn("Model Selection Decisions", views_js)

    def test_d2_dispatches_and_models_decision_records(self):
        conn = tel_schema.connect(self.db_path, auto_migrate=False)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO model_decisions (decision_id, utc, policy_version, complexity, failures, category, "
                    "start_index, selected_model, selected_pool, selection_reason, outcome, candidates_json, quota_snapshot_json, quality) "
                    "VALUES ('md-srv-1', '2026-12-12T02:00:00Z', 'ladder-v1:0123456789ab', 'normal', 0, 'feature', "
                    "1, 'gemini-4-hydrogen-medium', 'Gemini Models', 'complexity=normal, failures=0', 'selected', ?, ?, 'measured')",
                    (
                        json.dumps([{"model": "gemini-4-hydrogen-medium", "pool": "Gemini Models", "status": "selected", "reason": "complexity=normal"}]),
                        json.dumps({"Gemini Models": {"status": "known", "weekly_remaining": 0.9, "h5_remaining": 0.85}}),
                    ),
                )
                conn.execute(
                    "UPDATE dispatches SET decision_id = 'md-srv-1' WHERE dispatch_id = "
                    "(SELECT dispatch_id FROM dispatches WHERE project_id = ? ORDER BY dispatch_id LIMIT 1)",
                    (self.pid_one,),
                )
        finally:
            conn.close()

        with _guard_non_loopback_sockets():
            cookie = self._authenticate()
            st_d, _, b_d = self._raw_req("GET", "/api/dispatches", headers={"Cookie": cookie})
            self.assertEqual(st_d, 200)
            jd = json.loads(b_d)
            linked = [x for x in jd["dispatches"] if x.get("decision_id") == "md-srv-1"]
            manual = [x for x in jd["dispatches"] if not x.get("decision_id")]
            self.assertTrue(linked, "expected a dispatch linked to md-srv-1")
            self.assertEqual(linked[0]["selection_decision"]["policy_version"], "ladder-v1:0123456789ab")
            self.assertIsNone(linked[0]["selection_decision_note"])
            self.assertTrue(manual, "expected a manual dispatch without decision_id")
            self.assertIsNone(manual[0]["selection_decision"])
            self.assertEqual(manual[0]["selection_decision_note"], "No selection decision recorded (manual choice)")

            st_m, _, b_m = self._raw_req("GET", "/api/models", headers={"Cookie": cookie})
            self.assertEqual(st_m, 200)
            jm = json.loads(b_m)
            self.assertTrue(any(d["decision_id"] == "md-srv-1" for d in jm.get("model_decisions", [])))
            self.assertTrue(any(t.get("selection_decision_note") == "No selection decision recorded (manual choice)" for t in jm.get("full_cycle_tasks", [])))


if __name__ == "__main__":
    unittest.main()
