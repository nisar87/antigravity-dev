#!/usr/bin/env python3
"""CI Job (g): agyctl dashboard --no-browser security probes, ingest idempotence, deterministic export hash."""

import argparse
import hashlib
import http.client
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

CI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(CI_DIR, "..", ".."))
AGYCTL = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools", "agyctl.py")
TOOLS_DIR = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools")
if CI_DIR not in sys.path:
    sys.path.insert(0, CI_DIR)
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from common import write_evidence  # noqa: E402
from telemetry import redact as tel_redact  # noqa: E402
from telemetry import schema as tel_schema  # noqa: E402
from telemetry import server as tel_server  # noqa: E402


def _http_req(port, method, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = dict(headers or {})
        if "Host" not in hdrs:
            hdrs["Host"] = f"127.0.0.1:{port}"
        conn.request(method, path, headers=hdrs)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def main(argv=None):
    parser = argparse.ArgumentParser(description="CI Job (g): dashboard security, ingest idempotence, export determinism.")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "dashboard"))
    args = parser.parse_args(argv)

    tmp = tempfile.mkdtemp(prefix="ci-dash-")
    proc = None
    try:
        data_dir = os.path.join(tmp, "data")
        runs_dir = os.path.join(tmp, "runs")
        guard_dir = os.path.join(tmp, "guard-runs")
        transcript_root = os.path.join(tmp, "transcripts")
        evidence_dir = os.path.join(data_dir, "evidence")
        proj_dir = os.path.join(tmp, "work", "demo-proj")
        for d in (data_dir, runs_dir, guard_dir, transcript_root, evidence_dir, proj_dir):
            os.makedirs(d, exist_ok=True)

        db_path = os.path.join(data_dir, "telemetry.db")
        with open(os.path.join(data_dir, "projects.json"), "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "projects": [{"path": proj_dir, "last_used_utc": "2026-12-12T00:00:00Z"}]}, fh)

        jl = os.path.join(transcript_root, "slug", "sess-ci.jsonl")
        os.makedirs(os.path.dirname(jl), exist_ok=True)
        with open(jl, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "type": "assistant",
                "cwd": proj_dir,
                "sessionId": "sess-ci",
                "timestamp": "2026-12-12T00:00:01Z",
                "requestId": "req_ci_1",
                "message": {
                    "id": "m_ci_1",
                    "model": "claude-opus-5-5",
                    "usage": {"input_tokens": 25, "output_tokens": 75, "cache_read_input_tokens": 500},
                },
            }) + "\n")

        wf = os.path.join(proj_dir, ".agent-runs", "antigravity-dev")
        os.makedirs(wf, exist_ok=True)
        with open(os.path.join(wf, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 1,
                "project": proj_dir,
                "iteration": 1,
                "dispatches": [{
                    "utc": "2026-12-12T00:01:00Z",
                    "iteration": 1,
                    "run_id": "run-ci-1",
                    "model": "gemini-4-hydrogen-medium",
                    "selection_reason": "normal complexity",
                    "risk_class": "low",
                }],
            }, fh)

        out_p = os.path.join(runs_dir, "run-ci-1.out")
        with open(out_p, "w", encoding="utf-8") as fh:
            json.dump({
                "model": "gemini-4-hydrogen-medium",
                "usage": {"input_tokens": 30, "output_tokens": 40, "thinking_tokens": 5, "total_tokens": 70},
            }, fh)
        with open(os.path.join(runs_dir, "run-ci-1.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "run_id": "run-ci-1",
                "pid": 9101,
                "argv": [r"C:\plugin\tools\agy-guard.exe", "--print", "ci"],
                "cwd": proj_dir,
                "model": "gemini-4-hydrogen-medium",
                "state": "finished",
                "exit_code": 0,
                "started_at": "2026-12-12T00:01:00Z",
                "ended_at": "2026-12-12T00:02:00Z",
                "stdout_path": out_p,
            }, fh)
        with open(os.path.join(guard_dir, "9101.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "guard_pid": 9101,
                "run_id": "run-ci-1",
                "cwd": proj_dir,
                "state": "exited",
                "exit_code": 0,
                "started_utc": "2026-12-12T00:01:00Z",
                "ended_utc": "2026-12-12T00:02:05Z",
            }, fh)
        with open(os.path.join(data_dir, "quota.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "pools": {
                    "Gemini Models": {
                        "recorded_utc": "2026-12-12T00:03:00Z",
                        "weekly": {"remaining_fraction": 0.92},
                        "5h": {"remaining_fraction": 0.95},
                    }
                }
            }, fh)

        ev_inside = os.path.join(evidence_dir, "sample.json")
        ev_bytes = b'{"ok":true,"source":"ci-fixture"}\n'
        with open(ev_inside, "wb") as fh:
            fh.write(ev_bytes)
        ev_outside = os.path.join(tmp, "outside-secret.txt")
        ev_out_bytes = b"SHOULD_NOT_SERVE_OUTSIDE_ROOT"
        with open(ev_outside, "wb") as fh:
            fh.write(ev_out_bytes)
        outside_sha = hashlib.sha256(ev_out_bytes).hexdigest()

        env = os.environ.copy()
        for k in list(env.keys()):
            if k == "CLAUDECODE" or k.startswith(("AGY_", "AGYCTL_", "AGYINST_", "MCP_", "CLAUDE", "AGENT_MCP_")):
                env.pop(k, None)
        env["AGYCTL_DATA_DIR"] = data_dir

        # 1. Ingest idempotence across two runs
        ing_cmd = [
            sys.executable, "-B", AGYCTL, "telemetry", "ingest",
            "--data-dir", data_dir, "--db", db_path,
            "--transcript-root", transcript_root,
            "--runs-dir", runs_dir, "--guard-runs-dir", guard_dir, "--json",
        ]
        p_i1 = subprocess.run(ing_cmd, env=env, capture_output=True, text=True, timeout=60, check=False)
        p_i2 = subprocess.run(ing_cmd, env=env, capture_output=True, text=True, timeout=60, check=False)
        i1 = json.loads(p_i1.stdout) if p_i1.stdout.strip().startswith("{") else {}
        i2 = json.loads(p_i2.stdout) if p_i2.stdout.strip().startswith("{") else {}
        ingest_idempotent = (
            p_i1.returncode == 0
            and p_i2.returncode == 0
            and (i1.get("totals") or {}).get("inserted", 0) > 0
            and (i2.get("totals") or {}).get("inserted") == 0
            and (i2.get("totals") or {}).get("updated") == 0
            and i2.get("files_skipped_unchanged", 0) >= i1.get("files_scanned", 1)
        )

        # Seed evidence rows into DB for traversal/outside-root probe
        conn = tel_schema.connect(db_path, auto_migrate=False)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO evidence (sha256, media_type, redacted_label, stored_path, size_bytes, quality) "
                    "VALUES (?, 'application/json', 'sample.json', 'sample.json', ?, 'measured')",
                    (hashlib.sha256(ev_bytes).hexdigest(), len(ev_bytes)),
                )
                conn.execute(
                    "INSERT INTO evidence (sha256, media_type, redacted_label, stored_path, size_bytes, quality) "
                    "VALUES (?, 'text/plain', 'escape.txt', ?, ?, 'measured')",
                    (outside_sha, ev_outside, len(ev_out_bytes)),
                )
        finally:
            conn.close()

        # 2. Deterministic export hash across two runs
        pid = tel_redact.project_hash(proj_dir)
        zip1 = os.path.join(tmp, "export1.zip")
        zip2 = os.path.join(tmp, "export2.zip")
        p_e1 = subprocess.run(
            [
                sys.executable, "-B", AGYCTL, "telemetry", "export-evidence",
                "--project", pid, "--out", zip1, "--data-dir", data_dir, "--db", db_path,
                "--evidence-dir", evidence_dir, "--json",
            ],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )
        time.sleep(1.1)
        p_e2 = subprocess.run(
            [
                sys.executable, "-B", AGYCTL, "telemetry", "export-evidence",
                "--project", pid, "--out", zip2, "--data-dir", data_dir, "--db", db_path,
                "--evidence-dir", evidence_dir, "--json",
            ],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )
        sha1 = _sha256_file(zip1) if os.path.isfile(zip1) else None
        sha2 = _sha256_file(zip2) if os.path.isfile(zip2) else None
        export_deterministic = p_e1.returncode == 0 and p_e2.returncode == 0 and bool(sha1) and sha1 == sha2

        # 3. Start `agyctl dashboard --no-browser` subprocess and run security probes
        proc = subprocess.Popen(
            [
                sys.executable, "-u", "-B", AGYCTL, "dashboard", "--no-browser",
                "--data-dir", data_dir, "--db", db_path,
                "--transcript-root", transcript_root,
                "--runs-dir", runs_dir, "--guard-runs-dir", guard_dir,
                "--evidence-dir", evidence_dir, "--idle-timeout", "60", "--port", "0",
            ],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        line_q = queue.Queue()

        def _pump_stdout():
            try:
                for ln in proc.stdout:
                    line_q.put(ln)
            finally:
                line_q.put(None)

        threading.Thread(target=_pump_stdout, daemon=True).start()
        launch_url = None
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            rem = max(0.1, deadline - time.monotonic())
            try:
                line = line_q.get(timeout=min(0.5, rem))
            except queue.Empty:
                if proc.poll() is not None:
                    break
                continue
            if line is None:
                break
            m = re.search(r"(http://127\.0\.0\.1:\d+/\S*\?token=\S+)", line)
            if m:
                launch_url = m.group(1)
                break
        if not launch_url:
            raise RuntimeError(f"dashboard did not print launch URL (rc={proc.poll()})")

        parsed = urllib.parse.urlsplit(launch_url)
        port = parsed.port

        # Probe 1: no cookie -> 401
        st_nocookie, _, _ = _http_req(port, "GET", "/")
        # Probe 2: token exchange -> 302 + cookie
        st_auth, hdrs_auth, _ = _http_req(port, "GET", f"{parsed.path}?{parsed.query}")
        cookie_pair = (hdrs_auth.get("set-cookie") or "").split(";", 1)[0].strip()
        # Probe 3: token reuse -> 401
        st_reuse, _, _ = _http_req(port, "GET", f"{parsed.path}?{parsed.query}")
        # Probe 4: authenticated GET / + security headers
        st_root, hdrs_root, _ = _http_req(port, "GET", "/", headers={"Cookie": cookie_pair})
        headers_ok = (
            st_root == 200
            and hdrs_root.get("content-security-policy") == tel_server.CSP_HEADER
            and hdrs_root.get("x-content-type-options") == "nosniff"
            and hdrs_root.get("referrer-policy") == "no-referrer"
            and hdrs_root.get("cache-control") == "no-store"
        )
        # Probe 5: bad Host -> 403
        st_host, _, _ = _http_req(port, "GET", "/", headers={"Host": "evil.example:80", "Cookie": cookie_pair})
        # Probe 6: foreign Origin -> 403
        st_origin, _, _ = _http_req(port, "GET", "/api/overview", headers={"Origin": "https://evil.example", "Cookie": cookie_pair})
        # Probe 7: POST -> 405
        st_post, _, _ = _http_req(port, "POST", "/api/overview", headers={"Cookie": cookie_pair})
        # Probe 8: traversal / outside-root evidence -> 403 or 404
        st_trav1, _, _ = _http_req(port, "GET", "/api/evidence/../../outside-secret.txt", headers={"Cookie": cookie_pair})
        st_trav2, _, _ = _http_req(port, "GET", f"/api/evidence/{outside_sha}", headers={"Cookie": cookie_pair})

        probes = {
            "no_cookie_401": st_nocookie == 401,
            "auth_exchange_302": st_auth == 302 and cookie_pair.startswith("agydash_sid="),
            "token_reuse_401": st_reuse == 401,
            "bad_host_403": st_host == 403,
            "foreign_origin_403": st_origin == 403,
            "post_405": st_post == 405,
            "traversal_403_404": st_trav1 in (403, 404) and st_trav2 in (403, 404),
            "headers_present": headers_ok,
        }
        ok = ingest_idempotent and export_deterministic and all(probes.values())
        summary = {
            "ok": ok,
            "job": "dashboard",
            "ingest_idempotent": ingest_idempotent,
            "export_deterministic": export_deterministic,
            "export_sha256": sha1,
            "probes": probes,
            "statuses": {
                "no_cookie": st_nocookie,
                "auth_exchange": st_auth,
                "token_reuse": st_reuse,
                "root": st_root,
                "bad_host": st_host,
                "foreign_origin": st_origin,
                "post": st_post,
                "traversal_path": st_trav1,
                "outside_root_sha": st_trav2,
            },
        }
        write_evidence(
            args.evidence_dir,
            "dashboard",
            summary,
            markdown_lines=[
                "### CI Job: `dashboard`",
                f"- **Status**: `{'PASS' if ok else 'FAIL'}`",
                f"- **Ingest idempotence**: `{ingest_idempotent}`",
                f"- **Deterministic export**: `{export_deterministic}` (`sha256={sha1[:16] if sha1 else 'none'}...`)",
                f"- **Security probes**: `{json.dumps(probes)}`",
            ],
        )
        print(json.dumps(summary, indent=2))
        return 0 if ok else 1
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
