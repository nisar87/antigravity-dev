#!/usr/bin/env python3
"""Generate dashboard documentation screenshots from synthetic demo data (stdlib only).

Safety invariants:
- Refuses to run if the target DB or data directory points to any real user data dir,
  home `.antigravity-dev`, `.claude`, `.gemini`, or the default telemetry DB path.
- Never reads real ~/.claude transcripts, ~/.gemini, credentials, or real telemetry.db.
- Uses a fresh temporary Chrome/Edge --user-data-dir per capture and deletes it afterwards.
- Starts the unmodified production DashboardHTTPServer on 127.0.0.1:0 per capture so each
  shot consumes a fresh one-time URL token without weakening production authentication.
"""

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.dont_write_bytecode = True

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
TOOLS_DIR = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from telemetry import schema as tel_schema  # noqa: E402
from telemetry import server as tel_server  # noqa: E402

MAX_PNG_BYTES = 400 * 1024

SCREENSHOT_INDEX = [
    {
        "filename": "overview-light.png",
        "title": "Overview (Light Theme)",
        "route": "#overview",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Overview (light theme): project summary, Claude vs. agy KPIs, separate output and cache-read charts, and account-wide quota (Demo data).",
    },
    {
        "filename": "overview-dark.png",
        "title": "Overview (Dark Theme)",
        "route": "#overview",
        "theme": "dark",
        "width": 1440,
        "height": 900,
        "caption": "Overview (dark theme): WCAG AA high-contrast dark palette with Okabe-Ito colour-blind-safe charts (Demo data).",
    },
    {
        "filename": "overview-mobile.png",
        "title": "Overview (Mobile 390x844)",
        "route": "#overview",
        "theme": "light",
        "width": 390,
        "height": 844,
        "caption": "Overview (mobile 390x844): responsive single-column layout for narrow viewports (Demo data).",
    },
    {
        "filename": "projects.png",
        "title": "Projects",
        "route": "#projects",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Projects: supervised project inventory with language, redacted path, token totals, dispatches, and flags (Demo data).",
    },
    {
        "filename": "live.png",
        "title": "Live",
        "route": "#live",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Live: active guarded dispatches, blocked pools, open findings, ingest errors, and flagged runs (Demo data).",
    },
    {
        "filename": "dispatches.png",
        "title": "Dispatches",
        "route": "#dispatches",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Dispatches: filterable and sortable guard-authoritative vs. wrapper dispatch ledger (Demo data).",
    },
    {
        "filename": "tokens.png",
        "title": "Tokens",
        "route": "#tokens",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Tokens: deduplicated Claude vs. reported agy token breakdown with thinking kept separate (Demo data).",
    },
    {
        "filename": "quota.png",
        "title": "Quota",
        "route": "#quota",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Quota: account-wide Gemini and Claude/GPT pool gauges, reset timestamps, and snapshot history (Demo data).",
    },
    {
        "filename": "models.png",
        "title": "Models",
        "route": "#models",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Models: quality-gate-first comparison matrix within size bands, full-cycle cost, and suggestions-only advice (Demo data).",
    },
    {
        "filename": "efficiency.png",
        "title": "Efficiency",
        "route": "#efficiency",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Efficiency: deterministic EFF-01..EFF-09 rule findings, thresholds, and evidence route links (Demo data).",
    },
    {
        "filename": "quality.png",
        "title": "Quality",
        "route": "#quality",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Quality: baseline vs. final test counts, per-assembly parts, failure classification, findings, and verifications (Demo data).",
    },
    {
        "filename": "reports.png",
        "title": "Reports",
        "route": "#reports",
        "theme": "light",
        "width": 1440,
        "height": 900,
        "caption": "Reports: UTC period rollups, quota consumption (replenished excluded), and deterministic MD/HTML/CSV/JSON downloads (Demo data).",
    },
]


def _sha256_16(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _is_under_or_equal(candidate, parent):
    if not parent:
        return False
    c = os.path.normcase(os.path.abspath(candidate))
    p = os.path.normcase(os.path.abspath(parent))
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False


def assert_safe_demo_target(target_dir):
    """Refuse to run if target_dir overlaps any real user data/config directory."""
    abs_target = os.path.abspath(target_dir)
    real_default_db = tel_schema.resolve_db_path()
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")
    forbidden_roots = [
        os.path.dirname(real_default_db),
        os.path.join(home, ".antigravity-dev"),
        os.path.join(home, ".claude"),
        os.path.join(home, ".gemini"),
        os.environ.get("AGYCTL_DATA_DIR"),
        os.environ.get("CLAUDE_PLUGIN_DATA"),
    ]
    for root in forbidden_roots:
        if root and _is_under_or_equal(abs_target, root):
            raise RuntimeError(
                f"Refusing to run on real data directory ({abs_target!r} overlaps {os.path.abspath(root)!r}). "
                "Use an isolated temp directory only."
            )
    norm_parts = [part.lower() for part in abs_target.replace("\\", "/").split("/") if part]
    for protected_seg in (".antigravity-dev", ".claude", ".gemini"):
        if protected_seg in norm_parts:
            raise RuntimeError(f"Refusing target path containing {protected_seg!r}: {abs_target!r}")


def find_headless_browser():
    """Locate Chrome or Edge executable for headless screenshot capture."""
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("chrome"),
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return os.path.abspath(cand)
    raise FileNotFoundError("Neither Google Chrome nor Microsoft Edge was found for headless screenshot capture.")


def populate_synthetic_db(db_path):
    """Populate a fresh SQLite DB with strictly synthetic demo projects and telemetry."""
    assert_safe_demo_target(os.path.dirname(os.path.abspath(db_path)))
    if os.path.exists(db_path):
        os.remove(db_path)

    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)

    def ts(delta_minutes):
        return (now + datetime.timedelta(minutes=delta_minutes)).isoformat().replace("+00:00", "Z")

    def future_ts(hours):
        return (now + datetime.timedelta(hours=hours)).isoformat().replace("+00:00", "Z")

    projects_spec = [
        {
            "name": "demo-shop",
            "path": r"C:\demo\demo-shop",
            "lang": "csharp",
            "created": ts(-4320),
            "last_used": ts(-20),
        },
        {
            "name": "demo-api",
            "path": r"C:\demo\demo-api",
            "lang": "python",
            "created": ts(-2880),
            "last_used": ts(-2),
        },
        {
            "name": "demo-cli",
            "path": r"C:\demo\demo-cli",
            "lang": "typescript",
            "created": ts(-1440),
            "last_used": ts(-90),
        },
    ]
    for p in projects_spec:
        p["id"] = _sha256_16(p["path"].lower())
        p["hash"] = p["id"]

    p_shop, p_api, p_cli = projects_spec

    conn = tel_schema.connect(db_path, auto_migrate=True)
    try:
        with conn:
            for p in projects_spec:
                conn.execute(
                    "INSERT INTO projects (project_id, name, path_hash, redacted_path, primary_language, created_utc, last_used_utc, quality) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 'measured')",
                    (p["id"], p["name"], p["hash"], p["path"], p["lang"], p["created"], p["last_used"]),
                )

            sessions = [
                ("demo-sess-shop-1", p_shop["id"], ts(-4200), ts(-4100), "2.1.345", "0.11.0-rc1"),
                ("demo-sess-shop-2", p_shop["id"], ts(-300), ts(-210), "2.1.345", "0.11.0-rc1"),
                ("demo-sess-api-1", p_api["id"], ts(-2400), ts(-2310), "2.1.345", "0.11.0-rc1"),
                ("demo-sess-api-2", p_api["id"], ts(-45), None, "2.1.345", "0.11.0-rc1"),
                ("demo-sess-cli-1", p_cli["id"], ts(-1200), ts(-1120), "2.1.345", "0.11.0-rc1"),
            ]
            for sid, pid, s_u, e_u, cv, pv in sessions:
                conn.execute(
                    "INSERT INTO sessions (session_id, project_id, started_utc, ended_utc, claude_version, plugin_version, source_jsonl_hash, quality) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 'measured')",
                    (sid, pid, s_u, e_u, cv, pv, _sha256_16(sid)),
                )

            tasks = [
                ("task-shop-1", p_shop["id"], "R1", "Implement tiered cart discount rules", "feature", "medium", "medium", "M", "VERIFIED"),
                ("task-shop-2", p_shop["id"], "R2", "Fix checkout tax rounding edge case", "bugfix", "medium", "medium", "S", "VERIFIED"),
                ("task-api-1", p_api["id"], "R1", "Add rate-limit middleware and tests", "feature", "medium", "medium", "M", "VERIFIED"),
                ("task-api-2", p_api["id"], "R2", "Add unit tests for token bucket reset", "testing", "low", "low", "S", "IMPLEMENTED"),
                ("task-cli-1", p_cli["id"], "R1", "Add JSON summary flag to demo-cli", "feature", "low", "low", "S", "OPEN"),
            ]
            for tid, pid, ref, title, cat, dr, cr, sb, st in tasks:
                conn.execute(
                    "INSERT INTO tasks (task_id, project_id, external_ref, title, category, declared_risk, computed_risk, size_band, status, quality) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'declared')",
                    (tid, pid, ref, title, cat, dr, cr, sb, st),
                )

            iterations = [
                ("iter-shop-1", "task-shop-1", p_shop["id"], 1, ts(-4190), ts(-4150), "fail", 2, "measured"),
                ("iter-shop-2", "task-shop-1", p_shop["id"], 2, ts(-4145), ts(-4105), "pass", 0, "measured"),
                ("iter-shop-3", "task-shop-2", p_shop["id"], 3, ts(-295), ts(-215), "pass", 0, "measured"),
                ("iter-api-1", "task-api-1", p_api["id"], 1, ts(-2395), ts(-2360), "pass", 0, "measured"),
                ("iter-api-2", "task-api-1", p_api["id"], 2, ts(-2355), ts(-2320), "pass", 0, "measured"),
                ("iter-api-3", "task-api-2", p_api["id"], 3, ts(-40), None, "running", 0, "measured"),
                ("iter-cli-1", "task-cli-1", p_cli["id"], 1, ts(-1190), ts(-1130), "fail", 1, "measured"),
            ]
            for iid, tid, pid, num, s_u, e_u, outc, corr, q in iterations:
                conn.execute(
                    "INSERT INTO iterations (iteration_id, task_id, project_id, iter_num, started_utc, ended_utc, outcome, correction_count, quality) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (iid, tid, pid, num, s_u, e_u, outc, corr, q),
                )

            # Claude responses (deduplicated by request_id; thinking included in output_tokens)
            cmd_hash_repeat = json.dumps(["deadbeef11112222"])
            responses = [
                # demo-shop session 1 (6 responses)
                ("req_demo_s1", "demo-sess-shop-1", p_shop["id"], ts(-4188), "claude-opus-5-5", 18, 1240, 290, 92000, 3200, 1200, 2000, 2, "[]"),
                ("req_demo_s2", "demo-sess-shop-1", p_shop["id"], ts(-4175), "claude-opus-5-5", 14, 860, 180, 108000, 1800, 800, 1000, 2, cmd_hash_repeat),
                ("req_demo_s3", "demo-sess-shop-1", p_shop["id"], ts(-4170), "claude-opus-5-5", 12, 910, 210, 114000, 0, 0, 0, 1, cmd_hash_repeat),
                ("req_demo_s4", "demo-sess-shop-1", p_shop["id"], ts(-4165), "claude-opus-5-5", 15, 740, 140, 119000, 0, 0, 0, 1, cmd_hash_repeat),
                ("req_demo_s5", "demo-sess-shop-1", p_shop["id"], ts(-4140), "claude-opus-5-5", 20, 1380, 320, 132000, 2400, 2400, 0, 3, "[]"),
                ("req_demo_s6", "demo-sess-shop-1", p_shop["id"], ts(-4110), "claude-opus-5-5", 16, 1120, 240, 145000, 0, 0, 0, 2, "[]"),
                # demo-shop session 2 (3 responses)
                ("req_demo_s7", "demo-sess-shop-2", p_shop["id"], ts(-290), "claude-sonnet-5-5", 14, 980, 190, 84000, 2100, 2100, 0, 2, "[]"),
                ("req_demo_s8", "demo-sess-shop-2", p_shop["id"], ts(-250), "claude-sonnet-5-5", 12, 720, 130, 91000, 0, 0, 0, 2, "[]"),
                ("req_demo_s9", "demo-sess-shop-2", p_shop["id"], ts(-220), "claude-sonnet-5-5", 11, 640, 110, 95000, 0, 0, 0, 1, "[]"),
                # demo-api session 1 (5 responses)
                ("req_demo_a1", "demo-sess-api-1", p_api["id"], ts(-2392), "claude-sonnet-5-5", 16, 940, 180, 68000, 2600, 1600, 1000, 2, "[]"),
                ("req_demo_a2", "demo-sess-api-1", p_api["id"], ts(-2370), "claude-sonnet-5-5", 12, 680, 120, 74000, 0, 0, 0, 1, "[]"),
                ("req_demo_a3", "demo-sess-api-1", p_api["id"], ts(-2350), "claude-sonnet-5-5", 14, 790, 140, 79000, 1400, 1400, 0, 2, "[]"),
                ("req_demo_a4", "demo-sess-api-1", p_api["id"], ts(-2335), "claude-sonnet-5-5", 10, 560, 90, 82000, 0, 0, 0, 1, "[]"),
                ("req_demo_a5", "demo-sess-api-1", p_api["id"], ts(-2322), "claude-sonnet-5-5", 12, 620, 110, 85000, 0, 0, 0, 2, "[]"),
                # demo-api session 2 (2 responses)
                ("req_demo_a6", "demo-sess-api-2", p_api["id"], ts(-38), "claude-sonnet-5-5", 14, 710, 120, 58000, 1900, 1900, 0, 2, "[]"),
                ("req_demo_a7", "demo-sess-api-2", p_api["id"], ts(-10), "claude-sonnet-5-5", 10, 420, 70, 61000, 0, 0, 0, 1, "[]"),
                # demo-cli session 1 (4 responses)
                ("req_demo_c1", "demo-sess-cli-1", p_cli["id"], ts(-1185), "claude-haiku-5-5", 15, 610, 95, 42000, 1500, 1500, 0, 2, "[]"),
                ("req_demo_c2", "demo-sess-cli-1", p_cli["id"], ts(-1160), "claude-haiku-5-5", 12, 540, 80, 46000, 0, 0, 0, 1, "[]"),
                ("req_demo_c3", "demo-sess-cli-1", p_cli["id"], ts(-1145), "claude-haiku-5-5", 11, 490, 70, 49000, 0, 0, 0, 1, "[]"),
                ("req_demo_c4", "demo-sess-cli-1", p_cli["id"], ts(-1132), "claude-haiku-5-5", 10, 380, 55, 51000, 0, 0, 0, 1, "[]"),
            ]
            for rid, sid, pid, t_u, mod, inp, out, thk, cr, cw, cw5, cw1, tu, ch in responses:
                conn.execute(
                    """
                    INSERT INTO claude_responses (
                        request_id, session_id, project_id, message_id, timestamp_utc, model,
                        input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                        cache_write_tokens, cache_write_5m_tokens, cache_write_1h_tokens,
                        tool_use_count, command_hashes_json, has_tool_use, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'measured')
                    """,
                    (rid, sid, pid, "msg_" + rid, t_u, mod, inp, out, thk, cr, cw, cw5, cw1, tu, ch, 1 if tu else 0),
                )

            # Dispatches (guarded exited, disagreement, running, unguarded flag, and utility)
            dispatches = [
                {
                    "id": "disp-shop-1",
                    "pid": p_shop["id"],
                    "iid": "iter-shop-1",
                    "run_id": "20261211-091500-d101",
                    "gpid": 4101,
                    "req_m": "gemini-4-hydrogen-medium",
                    "act_m": "gemini-4-hydrogen-medium",
                    "reason": "feature task medium complexity",
                    "risk": "medium",
                    "g_state": "exited",
                    "g_start": ts(-4185),
                    "g_end": ts(-4160),
                    "g_exit": 0,
                    "g_dur": 1500.0,
                    "g_q": "measured",
                    "w_argv0": r"C:\demo\bin\agy-guard.exe",
                    "w_state": "finished",
                    "w_verdict": "completed",
                    "w_exit": None,
                    "w_start": ts(-4185),
                    "w_end": ts(-4181),
                    "w_dur": 240.0,
                    "w_q": "reported",
                    "auth": "exited",
                    "disagree": 1,
                    "disagree_r": "wrapper reported finished at 240s while agy-guard ran 1500s",
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "dispatch",
                    "args": "-p Implement cart discounts --output-format json",
                    "agy": (18400, 4620, 1180, 142000),
                },
                {
                    "id": "disp-shop-2",
                    "pid": p_shop["id"],
                    "iid": "iter-shop-2",
                    "run_id": "20261211-101000-d102",
                    "gpid": 4102,
                    "req_m": "gemini-4-hydrogen-high",
                    "act_m": "gemini-4-hydrogen-high",
                    "reason": "escalated after iteration 1 findings",
                    "risk": "medium",
                    "g_state": "exited",
                    "g_start": ts(-4140),
                    "g_end": ts(-4120),
                    "g_exit": 0,
                    "g_dur": 1200.0,
                    "g_q": "measured",
                    "w_argv0": r"C:\demo\bin\agy-guard.exe",
                    "w_state": "finished",
                    "w_verdict": "completed",
                    "w_exit": 0,
                    "w_start": ts(-4140),
                    "w_end": ts(-4120),
                    "w_dur": 1200.0,
                    "w_q": "reported",
                    "auth": "exited",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "dispatch",
                    "args": "-p Fix cart discount edge cases --output-format json",
                    "agy": (15200, 3890, 940, 128000),
                },
                {
                    "id": "disp-shop-3",
                    "pid": p_shop["id"],
                    "iid": "iter-shop-3",
                    "run_id": "20261211-180500-d103",
                    "gpid": 4103,
                    "req_m": "gemini-4-hydrogen-medium",
                    "act_m": "gemini-4-hydrogen-medium",
                    "reason": "bugfix normal complexity",
                    "risk": "medium",
                    "g_state": "exited",
                    "g_start": ts(-285),
                    "g_end": ts(-268),
                    "g_exit": 0,
                    "g_dur": 1020.0,
                    "g_q": "measured",
                    "w_argv0": r"C:\demo\bin\agy-guard.exe",
                    "w_state": "finished",
                    "w_verdict": "completed",
                    "w_exit": 0,
                    "w_start": ts(-285),
                    "w_end": ts(-268),
                    "w_dur": 1020.0,
                    "w_q": "reported",
                    "auth": "exited",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "dispatch",
                    "args": "-p Fix checkout tax rounding --output-format json",
                    "agy": (12800, 2940, 710, 96000),
                },
                {
                    "id": "disp-api-1",
                    "pid": p_api["id"],
                    "iid": "iter-api-1",
                    "run_id": "20261211-112000-d201",
                    "gpid": 4201,
                    "req_m": "gemini-4-hydrogen-low",
                    "act_m": "gemini-4-hydrogen-low",
                    "reason": "testing low complexity",
                    "risk": "low",
                    "g_state": "exited",
                    "g_start": ts(-2390),
                    "g_end": ts(-2378),
                    "g_exit": 0,
                    "g_dur": 720.0,
                    "g_q": "measured",
                    "w_argv0": r"C:\demo\bin\agy-guard.exe",
                    "w_state": "finished",
                    "w_verdict": "completed",
                    "w_exit": 0,
                    "w_start": ts(-2390),
                    "w_end": ts(-2378),
                    "w_dur": 720.0,
                    "w_q": "reported",
                    "auth": "exited",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "dispatch",
                    "args": "-p Add rate-limit middleware --output-format json",
                    "agy": (10900, 2410, 520, 74000),
                },
                {
                    "id": "disp-api-2",
                    "pid": p_api["id"],
                    "iid": "iter-api-2",
                    "run_id": "20261211-120000-d202",
                    "gpid": 4202,
                    "req_m": "gemini-4-hydrogen-low",
                    "act_m": "gemini-4-hydrogen-low",
                    "reason": "testing low complexity",
                    "risk": "low",
                    "g_state": "exited",
                    "g_start": ts(-2350),
                    "g_end": ts(-2340),
                    "g_exit": 0,
                    "g_dur": 600.0,
                    "g_q": "measured",
                    "w_argv0": r"C:\demo\bin\agy-guard.exe",
                    "w_state": "finished",
                    "w_verdict": "completed",
                    "w_exit": 0,
                    "w_start": ts(-2350),
                    "w_end": ts(-2340),
                    "w_dur": 600.0,
                    "w_q": "reported",
                    "auth": "exited",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "dispatch",
                    "args": "-p Add unit tests for limiter --output-format json",
                    "agy": (9400, 1950, 430, 62000),
                },
                {
                    "id": "disp-api-live",
                    "pid": p_api["id"],
                    "iid": "iter-api-3",
                    "run_id": "20261212-035500-d203",
                    "gpid": 4203,
                    "req_m": "gemini-4-hydrogen-low",
                    "act_m": "gemini-4-hydrogen-low",
                    "reason": "testing low complexity",
                    "risk": "low",
                    "g_state": "running",
                    "g_start": ts(-3),
                    "g_end": None,
                    "g_exit": None,
                    "g_dur": None,
                    "g_q": "measured",
                    "w_argv0": r"C:\demo\bin\agy-guard.exe",
                    "w_state": "running",
                    "w_verdict": None,
                    "w_exit": None,
                    "w_start": ts(-3),
                    "w_end": None,
                    "w_dur": None,
                    "w_q": "reported",
                    "auth": "running",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "dispatch",
                    "args": "-p Add token bucket reset tests --output-format json",
                    "agy": None,
                },
                {
                    "id": "disp-cli-1",
                    "pid": p_cli["id"],
                    "iid": "iter-cli-1",
                    "run_id": "20261211-150500-d301",
                    "gpid": None,
                    "req_m": "gemini-4-hydrogen-low",
                    "act_m": "gemini-4-hydrogen-low",
                    "reason": "feature simple complexity",
                    "risk": "low",
                    "g_state": None,
                    "g_start": None,
                    "g_end": None,
                    "g_exit": None,
                    "g_dur": None,
                    "g_q": "unavailable",
                    "w_argv0": r"C:\demo\bin\agy.exe",
                    "w_state": "finished",
                    "w_verdict": "completed",
                    "w_exit": 0,
                    "w_start": ts(-1180),
                    "w_end": ts(-1170),
                    "w_dur": 600.0,
                    "w_q": "reported",
                    "auth": "unguarded",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 0,
                    "sec_flag": 1,
                    "sec_r": "unguarded dispatch: wrapper argv0=agy.exe != agy-guard.exe",
                    "dkind": "dispatch",
                    "args": "-p Add JSON summary flag --output-format json",
                    "agy": (8100, 1420, 310, 41000),
                },
                {
                    "id": "disp-util-1",
                    "pid": p_shop["id"],
                    "iid": None,
                    "run_id": "20261211-180400-u001",
                    "gpid": 4199,
                    "req_m": None,
                    "act_m": None,
                    "reason": "quota probe",
                    "risk": None,
                    "g_state": "exited",
                    "g_start": ts(-290),
                    "g_end": ts(-289),
                    "g_exit": 0,
                    "g_dur": 6.0,
                    "g_q": "measured",
                    "w_argv0": None,
                    "w_state": None,
                    "w_verdict": None,
                    "w_exit": None,
                    "w_start": None,
                    "w_end": None,
                    "w_dur": None,
                    "w_q": "unavailable",
                    "auth": "exited",
                    "disagree": 0,
                    "disagree_r": None,
                    "guarded": 1,
                    "sec_flag": 0,
                    "sec_r": None,
                    "dkind": "utility",
                    "args": "-p /usage --output-format json",
                    "agy": None,
                },
            ]
            for d in dispatches:
                conn.execute(
                    """
                    INSERT INTO dispatches (
                        dispatch_id, project_id, iteration_id, run_id, guard_pid,
                        requested_model, actual_model, selection_reason, risk_class,
                        guard_state, guard_started_utc, guard_ended_utc, guard_exit_code, guard_duration_s,
                        guard_quality, guard_ended_quality,
                        wrapper_argv0, wrapper_state, wrapper_verdict, wrapper_exit_code,
                        wrapper_started_utc, wrapper_ended_utc, wrapper_duration_s, wrapper_quality,
                        authoritative_status, disagreement_flag, disagreement_reason,
                        guarded, security_flag, security_reason,
                        args_preview, dispatch_kind, plugin_version, time_source, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '0.11.0-rc1', ?, ?)
                    """,
                    (
                        d["id"], d["pid"], d["iid"], d["run_id"], d["gpid"],
                        d["req_m"], d["act_m"], d["reason"], d["risk"],
                        d["g_state"], d["g_start"], d["g_end"], d["g_exit"], d["g_dur"],
                        d["g_q"], "measured" if d["g_end"] else "unavailable",
                        d["w_argv0"], d["w_state"], d["w_verdict"], d["w_exit"],
                        d["w_start"], d["w_end"], d["w_dur"], d["w_q"],
                        d["auth"], d["disagree"], d["disagree_r"],
                        d["guarded"], d["sec_flag"], d["sec_r"],
                        d["args"], d["dkind"], "guard" if d["g_q"] == "measured" else "wrapper",
                        "measured" if d["g_q"] == "measured" else "reported",
                    ),
                )
                if d["agy"] is not None:
                    inp, out, thk, cr = d["agy"]
                    tot = inp + out
                    conn.execute(
                        """
                        INSERT INTO agy_usage (
                            dispatch_id, input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                            reported_total_tokens, computed_total_tokens, total_mismatch, quality
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'reported')
                        """,
                        (d["id"], inp, out, thk, cr, tot, tot),
                    )

            # Quota snapshots (account-wide; includes one rolling-window replenishment)
            quotas = [
                ("q-gem-1", ts(-4190), "Gemini Models", 0.94, 0.90, future_ts(140), future_ts(4), 0, "disp-shop-1", "attributable", "measured"),
                ("q-gem-2", ts(-2400), "Gemini Models", 0.89, 0.78, future_ts(140), future_ts(4), 0, "disp-api-1", "attributable", "measured"),
                ("q-gem-3", ts(-1200), "Gemini Models", 0.86, 0.81, future_ts(140), future_ts(4), 0, None, "unattributable", "measured"),
                ("q-gem-4", ts(-25), "Gemini Models", 0.84, 0.72, future_ts(140), future_ts(4), 0, "disp-shop-3", "attributable", "measured"),
                ("q-cla-1", ts(-4190), "Claude and GPT models", 0.99, 0.98, future_ts(150), future_ts(4), 0, None, "unattributable", "measured"),
                ("q-cla-2", ts(-25), "Claude and GPT models", 0.96, 0.92, future_ts(150), future_ts(4), 0, None, "unattributable", "measured"),
            ]
            for sid, cap, pool, wk, h5, wr, hr, blk, did, attr, q in quotas:
                conn.execute(
                    """
                    INSERT INTO quota_snapshots (
                        snapshot_id, captured_utc, pool, weekly_remaining, h5_remaining,
                        reset_utc, weekly_reset_utc, h5_reset_utc, blocked,
                        source_kind, attributable_dispatch_id, attribution_status, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'live_usage', ?, ?, ?)
                    """,
                    (sid, cap, pool, wk, h5, hr, wr, hr, blk, did, attr, q),
                )

            # Test runs + per-assembly parts + failures
            test_runs = [
                ("tr-shop-dev-1", "iter-shop-1", p_shop["id"], "dev-report iteration 1", "deterministic_exec", 120, 2, 0, 1, 14.0, 1, "developer_reported", ts(-4155), None, "reported"),
                ("tr-shop-1", "iter-shop-1", p_shop["id"], "dotnet test", "deterministic_exec", 118, 4, 0, 1, 14.2, 1, "supervisor_intermediate", ts(-4140), None, "measured"),
                ("tr-shop-2", "iter-shop-2", p_shop["id"], "dotnet test", "deterministic_exec", 124, 0, 0, 1, 13.8, 0, "final_verified", ts(-4100), "last_audit:it2", "measured"),
                ("tr-api-1", "iter-api-1", p_api["id"], "pytest -q", "deterministic_exec", 42, 2, 0, 0, 4.1, 1, "supervisor_intermediate", ts(-2365), None, "measured"),
                ("tr-api-2", "iter-api-2", p_api["id"], "pytest -q", "deterministic_exec", 46, 0, 0, 0, 4.4, 0, "final_verified", ts(-2320), "last_audit:it2", "measured"),
                ("tr-cli-1", "iter-cli-1", p_cli["id"], "npm test", "deterministic_exec", 28, 0, 0, 0, 3.2, 0, "supervisor_intermediate", ts(-1160), None, "measured"),
            ]
            for trid, iid, pid, cmd, ek, pa, fa, er, sk, dur, ec, role_v, rec_u, vref, q in test_runs:
                conn.execute(
                    """
                    INSERT INTO test_runs (
                        test_run_id, iteration_id, project_id, command, execution_kind,
                        passed, failed, errors, skipped, duration_s, exit_code,
                        role, recorded_utc, verified_ref, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (trid, iid, pid, cmd, ek, pa, fa, er, sk, dur, ec, role_v, rec_u, vref, q),
                )

            parts = [
                ("tr-shop-2:p0", "tr-shop-2", 0, "DemoShop.Core.Tests.dll (net8.0)", 82, 0, 0, 1, 83, 8.1, "measured"),
                ("tr-shop-2:p1", "tr-shop-2", 1, "DemoShop.Api.Tests.dll (net8.0)", 42, 0, 0, 0, 42, 5.7, "measured"),
            ]
            for pid_p, trid, idx, asm, pa, fa, er, sk, tot, dur, q in parts:
                conn.execute(
                    """
                    INSERT INTO test_run_parts (
                        part_id, test_run_id, part_index, assembly, passed, failed, errors, skipped, total, duration_s, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pid_p, trid, idx, asm, pa, fa, er, sk, tot, dur, q),
                )

            failures = [
                ("tf-1", "tr-shop-1", "DemoShop.Tests.DiscountTests.StacksCapAtTwentyPercent", "new", "Expected 20.00, actual 25.00 before cap guard", "measured"),
                ("tf-2", "tr-api-1", "tests/test_rate_limit.py::test_legacy_header_case", "pre-existing", "Pre-existing header casing check in mock server", "measured"),
            ]
            for fid, trid, tname, cls, summ, q in failures:
                conn.execute(
                    "INSERT INTO test_failures (failure_id, test_run_id, test_name, classification, summary, quality) VALUES (?, ?, ?, ?, ?, ?)",
                    (fid, trid, tname, cls, summ, q),
                )

            # Findings & Interventions
            findings = [
                ("find-1", "iter-shop-1", p_shop["id"], "medium", "logic", "supervisor_audit", "closed", "iter-shop-2", "src/Cart/DiscountService.cs", "F1", "Discount cap missing when coupon combined with tier discount", 1, "measured"),
                ("find-2", "iter-cli-1", p_cli["id"], "low", "cli", "supervisor_audit", "open", None, "src/cli/format.ts", "F1", "Missing --json schema version field in summary output", 0, "measured"),
            ]
            for fid, iid, pid, sev, cat, org, st, res_iid, fref, fcode, summ, reop, q in findings:
                conn.execute(
                    """
                    INSERT INTO findings (
                        finding_id, iteration_id, project_id, severity, category, origin, status,
                        resolved_iteration_id, file_ref, finding_code, summary, reopen_count, quality
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (fid, iid, pid, sev, cat, org, st, res_iid, fref, fcode, summ, reop, q),
                )

            conn.execute(
                """
                INSERT INTO interventions (
                    intervention_id, project_id, iteration_id, kind, actor, reason, timestamp_utc, quality
                ) VALUES ('intv-1', ?, 'iter-cli-1', 'security_halt', 'supervisor', 'Halted unguarded wrapper invocation and requested repair', ?, 'measured')
                """,
                (p_cli["id"], ts(-1168)),
            )

            # Activities for Models view (include n >= 3 sufficient slice AND n < 3 insufficient slice)
            activities = [
                # 5 comparable clean successes on gemini-4-hydrogen-low (python/testing/low/S) -> sufficient & downgrade/keep info
                ("act-a1", p_api["id"], "task-api-1", "iter-api-1", "disp-api-1", "gemini-4-hydrogen-low", "gemini-4-hydrogen-low", "testing", "low", "low", "low", "python", "S", 13310, 1620, 720.0, 42, 0, 0, 0, 0, 1, "VERIFIED", ts(-2375), 3),
                ("act-a2", p_api["id"], "task-api-2", "iter-api-2", "disp-api-2", "gemini-4-hydrogen-low", "gemini-4-hydrogen-low", "testing", "low", "low", "low", "python", "S", 11350, 1970, 600.0, 46, 0, 0, 0, 0, 1, "VERIFIED", ts(-2335), 2),
                ("act-a3", p_api["id"], "task-api-2", "iter-api-2", None, "gemini-4-hydrogen-low", "gemini-4-hydrogen-low", "testing", "low", "low", "low", "python", "S", 10400, 1540, 540.0, 46, 0, 0, 0, 0, 1, "VERIFIED", ts(-2200), 2),
                # 3 comparable verified runs on gemini-4-hydrogen-medium (csharp/feature/medium/M)
                ("act-s1", p_shop["id"], "task-shop-1", "iter-shop-1", "disp-shop-1", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-medium", "feature", "medium", "medium", "medium", "csharp", "M", 23020, 6250, 1500.0, 118, 4, 1, 2, 0, 0, "FAIL", ts(-4155), 6),
                ("act-s2", p_shop["id"], "task-shop-1", "iter-shop-2", "disp-shop-2", "gemini-4-hydrogen-high", "gemini-4-hydrogen-high", "feature", "medium", "medium", "medium", "csharp", "M", 19090, 1980, 1200.0, 124, 0, 0, 0, 1, 1, "VERIFIED", ts(-4115), 2),
                ("act-s3", p_shop["id"], "task-shop-2", "iter-shop-3", "disp-shop-3", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-medium", "bugfix", "medium", "medium", "medium", "csharp", "S", 15740, 2340, 1020.0, 124, 0, 0, 0, 0, 1, "VERIFIED", ts(-250), 3),
                # 1 run on demo-cli (insufficient data n=1 < 3)
                ("act-c1", p_cli["id"], "task-cli-1", "iter-cli-1", "disp-cli-1", "gemini-4-hydrogen-low", "gemini-4-hydrogen-low", "feature", "low", "low", "low", "typescript", "S", 9520, 2020, 600.0, 28, 0, 1, 1, 0, 0, "FAIL", ts(-1165), 4),
            ]
            for (
                aid, pid, tid, iid, did, rm, am, cat, crisk, drisk, comp, lang, sband,
                dtok, stok, gdur, tp, tf, dcnt, corr, esc, vbc, vout, r_u, sresp
            ) in activities:
                conn.execute(
                    """
                    INSERT INTO activities (
                        activity_id, project_id, task_id, iteration_id, phase, dispatch_id,
                        requested_model, actual_model, selection_reason, task_category,
                        complexity, computed_risk, declared_risk, language, language_quality,
                        size_band, dev_tokens, dev_tokens_quality, supervision_tokens, supervision_tokens_quality,
                        guard_duration_s, guard_duration_quality, test_pass, test_fail, test_quality,
                        defect_count, correction_iterations, escalated, verified_by_claude, verified_outcome,
                        recorded_utc, supervision_responses, plugin_version, source_kind, quality
                    ) VALUES (?, ?, ?, ?, 'full_cycle', ?, ?, ?, 'demo synthetic slice', ?, ?, ?, ?, ?, 'measured', ?, ?, 'reported', ?, 'measured', ?, 'measured', ?, ?, 'measured', ?, ?, ?, ?, ?, ?, ?, '0.11.0-rc1', 'synthetic_demo', 'measured')
                    """,
                    (
                        aid, pid, tid, iid, did, rm, am, cat, comp, crisk, drisk, lang, sband,
                        dtok, stok, gdur, tp, tf, dcnt, corr, esc, vbc, vout, r_u, sresp,
                    ),
                )

            # One sample ingest error so Live / Ingest Errors / Overview KPI show error visibility
            conn.execute(
                """
                INSERT INTO ingest_errors (
                    error_id, path_hash, redacted_path, file_name, source_kind,
                    error_kind, reason, line_count, mtime_ns, recorded_utc, quality
                ) VALUES ('err-demo-1', '0123456789abcdef', 'C:\\demo\\demo-cli\\.agent-runs\\sample-malformed.json', 'sample-malformed.json', 'wrapper_run', 'malformed_file', 'Expecting property name enclosed in double quotes', 1, 0, ?, 'measured')
                """,
                (ts(-1150),),
            )
    finally:
        conn.close()


def describe_synthetic_db(db_path):
    """Return a JSON-serializable summary of the synthetic DB contents."""
    conn = tel_schema.open_readonly(db_path)
    try:
        projects = [dict(r) for r in conn.execute("SELECT name, redacted_path, primary_language FROM projects ORDER BY name").fetchall()]
        counts = {}
        for tbl in (
            "projects", "sessions", "tasks", "iterations", "claude_responses",
            "dispatches", "agy_usage", "quota_snapshots", "test_runs", "test_run_parts",
            "test_failures", "findings", "interventions", "activities", "ingest_errors",
        ):
            counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
        return {"projects": projects, "table_counts": counts}
    finally:
        conn.close()


def _ws_connect(ws_url):
    m_u = re.match(r"^ws://127\.0\.0\.1:(\d+)(/.*)$", ws_url)
    if not m_u:
        raise ValueError(f"Unsupported CDP WebSocket URL: {ws_url!r}")
    port, path = int(m_u.group(1)), m_u.group(2)
    sock = socket.create_connection(("127.0.0.1", port), timeout=15)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(req.encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise RuntimeError("CDP WebSocket handshake closed")
        buf += chunk
    if b"101 " not in buf.split(b"\r\n", 1)[0]:
        raise RuntimeError(f"CDP WebSocket handshake failed: {buf[:200]!r}")
    return sock


def _ws_send(sock, text):
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    header = bytearray([0x81])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", n))
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def _ws_recv(sock):
    def read_n(n):
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("CDP WebSocket closed")
            buf.extend(chunk)
        return bytes(buf)

    while True:
        h = read_n(2)
        opcode = h[0] & 0x0F
        ln = h[1] & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", read_n(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", read_n(8))[0]
        if h[1] & 0x80:
            mkey = read_n(4)
            data = bytes(b ^ mkey[i % 4] for i, b in enumerate(read_n(ln)))
        else:
            data = read_n(ln)
        if opcode == 0x8:
            raise EOFError("CDP WebSocket close frame")
        if opcode == 0x9:
            # Ping -> Pong
            continue
        if opcode in (0x1, 0x2):
            return data.decode("utf-8")


def _cdp_call(sock, msg_id, method, params=None):
    _ws_send(sock, json.dumps({"id": msg_id, "method": method, "params": params or {}}))
    while True:
        msg = json.loads(_ws_recv(sock))
        if msg.get("id") == msg_id:
            if "error" in msg:
                raise RuntimeError(f"CDP {method} error: {msg['error']}")
            return msg.get("result") or {}


def _capture_cdp(browser_exe, url, out_png, spec, ud_dir):
    """Capture viewport via CDP Emulation (true mobile for <600px, exact desktop otherwise) and verify layout."""
    is_mobile = int(spec["width"]) < 600
    proc = subprocess.Popen(
        [
            browser_exe,
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={ud_dir}",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    ws = None
    try:
        ws_port = None
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            line = proc.stderr.readline()
            if not line:
                if proc.poll() is not None:
                    break
                continue
            m_p = re.search(r"ws://127\.0\.0\.1:(\d+)/", line)
            if m_p:
                ws_port = int(m_p.group(1))
                break
        if ws_port is None:
            raise RuntimeError("Headless browser did not expose CDP debugging port")

        pages = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{ws_port}/json/list", timeout=10).read().decode("utf-8"))
        ws_url = pages[0]["webSocketDebuggerUrl"]
        ws = _ws_connect(ws_url)
        mid = 1
        _cdp_call(ws, mid, "Page.enable"); mid += 1
        _cdp_call(ws, mid, "Emulation.setDeviceMetricsOverride", {
            "width": int(spec["width"]),
            "height": int(spec["height"]),
            "deviceScaleFactor": 1,
            "mobile": is_mobile,
            "screenWidth": int(spec["width"]),
            "screenHeight": int(spec["height"]),
        }); mid += 1
        _cdp_call(ws, mid, "Emulation.setEmulatedMedia", {
            "features": [{"name": "prefers-color-scheme", "value": "dark" if spec.get("theme") == "dark" else "light"}]
        }); mid += 1
        _cdp_call(ws, mid, "Page.navigate", {"url": url}); mid += 1

        # Wait until dashboard view finishes rendering (no loading placeholder) and layout settles
        ready_expr = (
            "JSON.stringify({"
            "ready: Boolean(document.querySelector('.kpi-card, .data-table, table, .chart-svg, .empty-state')) "
            "&& !/Loading |Evaluating |Generating /i.test((document.querySelector('#view-root')||document.body).textContent||''), "
            "iw: window.innerWidth, ih: window.innerHeight, "
            "sw: document.documentElement.scrollWidth, "
            "bw: document.body ? document.body.scrollWidth : 0"
            "})"
        )
        dims = {}
        for _ in range(40):
            time.sleep(0.15)
            ev = _cdp_call(ws, mid, "Runtime.evaluate", {"expression": ready_expr, "returnByValue": True}); mid += 1
            info = json.loads((ev.get("result") or {}).get("value") or "{}")
            if info.get("ready"):
                time.sleep(0.25)
                ev2 = _cdp_call(ws, mid, "Runtime.evaluate", {"expression": ready_expr, "returnByValue": True}); mid += 1
                dims = json.loads((ev2.get("result") or {}).get("value") or "{}")
                break
        else:
            raise RuntimeError(f"Timed out waiting for dashboard view {spec['route']} to render")

        if dims.get("iw") != int(spec["width"]):
            raise RuntimeError(f"Expected innerWidth={spec['width']} for {spec['filename']}, got {dims}")
        if is_mobile and (dims.get("sw", 0) > dims.get("iw", 0) or dims.get("bw", 0) > dims.get("iw", 0)):
            raise RuntimeError(f"Mobile horizontal overflow detected at {spec['width']}px: {dims}")

        shot = _cdp_call(ws, mid, "Page.captureScreenshot", {"format": "png", "fromSurface": True})
        raw_png = base64.b64decode(shot["data"])
        with open(out_png, "wb") as fh:
            fh.write(raw_png)
        return dims
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


def capture_one(browser_exe, db_path, empty_dir, out_png, spec):
    """Start unmodified DashboardHTTPServer on 127.0.0.1:0, capture one view, and clean up."""
    cfg = tel_server.DashboardConfig(
        db_path=db_path,
        data_dir=empty_dir,
        transcript_roots=[],
        projects=[],
        runs_dir=empty_dir,
        guard_runs_dir=empty_dir,
        evidence_dir=empty_dir,
        host="127.0.0.1",
        port=0,
        idle_timeout_s=60.0,
        refresh_cooldown_s=5.0,
    )
    srv = tel_server.create_dashboard_server(cfg, run_ingest=False)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    ud_dir = tempfile.mkdtemp(prefix="agydash-chrome-ud-")
    try:
        url = srv.launch_url + spec["route"]
        _capture_cdp(browser_exe, url, out_png, spec, ud_dir)
        size = os.path.getsize(out_png)
        if size <= 0:
            raise RuntimeError(f"Captured empty PNG for {spec['filename']}")
        if size >= MAX_PNG_BYTES:
            raise RuntimeError(f"Captured PNG {spec['filename']} is {size} bytes (>= {MAX_PNG_BYTES})")
        return size
    finally:
        srv.stop()
        shutil.rmtree(ud_dir, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Capture synthetic demo dashboard screenshots to docs/images/.")
    parser.add_argument("--out-dir", default=os.path.join(REPO_ROOT, "docs", "images"), help="Output directory for PNGs.")
    parser.add_argument("--db", default=None, help="Optional scratch SQLite path (must not be a real data dir).")
    parser.add_argument("--json", action="store_true", help="Print JSON summary.")
    args = parser.parse_args(argv)

    os.makedirs(args.out_dir, exist_ok=True)
    browser_exe = find_headless_browser()

    tmp_root = tempfile.mkdtemp(prefix="agydash-demo-")
    try:
        empty_dir = os.path.join(tmp_root, "empty")
        os.makedirs(empty_dir, exist_ok=True)
        db_path = os.path.abspath(args.db) if args.db else os.path.join(tmp_root, "telemetry-demo.db")
        assert_safe_demo_target(os.path.dirname(db_path))

        populate_synthetic_db(db_path)
        db_summary = describe_synthetic_db(db_path)

        results = []
        for spec in SCREENSHOT_INDEX:
            out_png = os.path.join(args.out_dir, spec["filename"])
            size = capture_one(browser_exe, db_path, empty_dir, out_png, spec)
            results.append({
                "filename": spec["filename"],
                "title": spec["title"],
                "route": spec["route"],
                "theme": spec["theme"],
                "viewport": f"{spec['width']}x{spec['height']}",
                "size_bytes": size,
            })

        payload = {
            "ok": True,
            "browser": os.path.basename(browser_exe),
            "out_dir": os.path.relpath(args.out_dir, REPO_ROOT).replace("\\", "/"),
            "synthetic_db": db_summary,
            "screenshots": results,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            for r in results:
                print(f"{r['filename']:22s} {r['viewport']:10s} {r['theme']:5s} {r['size_bytes']:7d} B")
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
