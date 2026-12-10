"""REAL Claude CLI + REAL agent-delegation MCP server, MOCK or REAL agy backend.

Usage:
  python tests/e2e/run_e2e.py success|correction|correction-real|quota
      [--model sonnet] [--real-agy] [--clean-config] [--lifecycle]

Not part of `unittest discover` (mocked self-test is in tests/test_e2e_runner.py).
Evidence: docs/evidence/<scenario>-<real|mock>-<cfg>.md (+ raw stream under the test root).
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import helpers as H  # noqa: E402

FIX = {"write": "calc.py", "content": "def add(a, b):\n    return a + b\n"}
BUG = {"write": "calc.py", "content": "def add(a, b):\n    return a - b\n"}
MUL_BUG = {"write": "calc.py", "content": "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a + b\n"}
MUL_FIX = {"write": "calc.py", "content": "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n"}
REPORT = {"report": "# Iteration report\n\nImplemented calc.py; ran python -m unittest (claimed pass).\n"}

SCENARIOS = {
    "success": {"runs": [[FIX, REPORT, {"git_commit": "Iteration 1: implement add"}]]},
    "correction": {"runs": [[BUG, REPORT, {"git_commit": "Iteration 1: implement add"}],
                            [FIX, REPORT, {"git_commit": "Iteration 2: fix add"}]]},
    "correction-real": {"runs": [[MUL_BUG, REPORT, {"git_commit": "Iteration 1: implement add and mul"}],
                                 [MUL_FIX, REPORT, {"git_commit": "Iteration 2: fix mul"}]]},
    "quota": {"runs": [[{"quota_429": True}]]},
}

REQS_DEFAULT = "Requirements: R1 - calc.add(a, b) returns a + b and test_calc.py passes."
REQS_CORRECTION_REAL = (
    "Requirements: R1 - calc.add(a, b) returns a + b and R2 - calc.mul(a, b) returns a * b "
    "and test_calc.py passes."
)

PROMPT = ("/antigravity-dev:antigravity-dev {proj} {reqs} Budget: 3 iterations. "
          "Pre-approved by the user for this non-interactive test run: "
          "init-project consent, these requirements and this budget, no config lock, no parallel dispatch. "
          "Do not ask questions; if a step needs the user, stop and report what is needed.")

LOGIN_RE = re.compile(
    r"not logged in|please log\s*in|claude login|needs?\s*login|authentication required|unauthorized|sign in",
    re.I,
)


def redact(text):
    user = os.environ.get("USERNAME", "")
    text = text.replace(os.path.expanduser("~"), "<home>").replace(os.path.expanduser("~").replace("\\", "/"), "<home>")
    text = text.replace(os.path.expanduser("~").replace("\\", "\\\\"), "<home>")
    if user:
        text = re.sub(re.escape(user), "<user>", text, flags=re.I)
    return text


def claude_cmd_prefix():
    override = os.environ.get("AGY_E2E_CLAUDE_BIN")
    if override:
        if override.lower().endswith(".py"):
            return [sys.executable, "-B", override]
        return [override]
    return [shutil.which("claude.exe") or shutil.which("claude.cmd") or "claude"]


def run_claude_subcmd(args, env, cwd=None, timeout=300):
    cmd = claude_cmd_prefix() + list(args)
    p = subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=timeout,
    )
    combined = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    return p.returncode, combined


def needs_login(text):
    return bool(LOGIN_RE.search(text or ""))


def make_e2e_project(scenario_name, real_agy):
    scen = None if real_agy else SCENARIOS[scenario_name]
    proj = H.make_project(scen)
    if scenario_name == "correction-real":
        with open(os.path.join(proj, "calc.py"), "w", encoding="utf-8") as fh:
            fh.write("def add(a, b):\n    raise NotImplementedError\n\n"
                     "def mul(a, b):\n    raise NotImplementedError\n")
        with open(os.path.join(proj, "test_calc.py"), "w", encoding="utf-8") as fh:
            fh.write(
                "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n"
                "    def test_add(self):\n        self.assertEqual(calc.add(2, 3), 5)\n\n"
                "    def test_mul(self):\n        self.assertEqual(calc.mul(3, 4), 12)\n\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            )
        H.git(proj, "add", "calc.py", "test_calc.py")
        H.git(proj, "commit", "-q", "-m", "add mul stub and test")
    return proj


def pool_fractions(usage_data):
    if not isinstance(usage_data, dict):
        return {}
    out = {}
    for pname, pinfo in (usage_data.get("pools") or {}).items():
        if isinstance(pinfo, dict):
            out[pname] = {
                "status": pinfo.get("status"),
                "weekly": (pinfo.get("weekly") or {}).get("remaining_fraction"),
                "5h": (pinfo.get("5h") or {}).get("remaining_fraction"),
            }
    return out


def count_tasklist(image_name):
    p = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + image_name, "/NH"],
                       capture_output=True, text=True)
    out = (p.stdout or "").strip()
    lines = [l for l in out.splitlines() if l.strip().lower().startswith(image_name.lower())]
    return len(lines), out


def collect_run_ids(proj, data, calls):
    ids = []
    seen = set()
    state_path = os.path.join(proj, ".agent-runs", "antigravity-dev", "state.json")
    if os.path.isfile(state_path):
        try:
            st = json.load(open(state_path, encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        lr = (st.get("last_run") or {}).get("run_id")
        if lr and lr not in seen:
            seen.add(lr)
            ids.append(lr)
        for ent in (st.get("tokens_by_iteration") or {}).values():
            rid = (ent or {}).get("run_id")
            if rid and rid not in seen:
                seen.add(rid)
                ids.append(rid)
    for sub in ("runs", "guard-runs"):
        for p in sorted(glob.glob(os.path.join(data, sub, "*.json"))):
            stem = os.path.splitext(os.path.basename(p))[0]
            if stem and stem not in seen:
                seen.add(stem)
                ids.append(stem)
    for c in calls:
        for m in re.findall(r"run[_-][A-Za-z0-9_-]{4,}", c):
            if m not in seen:
                seen.add(m)
                ids.append(m)
    return ids


def parse_args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", nargs="?", default="success", choices=sorted(SCENARIOS))
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--max-turns", default="90")
    ap.add_argument("--real-agy", action="store_true", help="Use real agy via agy-guard (no mock agy)")
    ap.add_argument("--clean-config", action="store_true", help="Fresh CLAUDE_CONFIG_DIR + marketplace install")
    ap.add_argument("--lifecycle", action="store_true", help="Run update/uninstall/prune/remove after scenario")
    ap.add_argument("--login-check-only", metavar="CFG_DIR", default=None,
                    help="Check Claude login in CFG_DIR and print NEEDS_LOGIN or OK")
    return ap.parse_args(argv)


def login_check_only(cfg_dir):
    env = os.environ.copy()
    env["CLAUDE_CONFIG_DIR"] = os.path.abspath(cfg_dir)
    rc, out_text = run_claude_subcmd(["-p", "Reply OK", "--model", "haiku"], env, cwd=cfg_dir)
    if needs_login(out_text) or rc != 0:
        print("NEEDS_LOGIN")
        return 3
    print("OK")
    return 0


def main(argv=None):
    a = parse_args(argv)
    if a.login_check_only:
        return login_check_only(a.login_check_only)
    use_clean_cfg = bool(a.clean_config or a.lifecycle)

    root = H.new_dir("e2e-" + a.scenario)
    data = os.path.join(root, "data")
    if use_clean_cfg:
        claude_cfg_dir = os.path.join(root, "claude-config")
        os.makedirs(claude_cfg_dir, exist_ok=True)
        settings = os.path.join(claude_cfg_dir, "settings.json")
    else:
        claude_cfg_dir = None
        settings = os.path.join(root, "cfg", "settings.json")
        os.makedirs(os.path.dirname(settings), exist_ok=True)

    proj = make_e2e_project(a.scenario, a.real_agy)
    baseline_sha = H.git(proj, "rev-parse", "HEAD").stdout.strip()
    env = H.ctl_env(data, settings)
    if claude_cfg_dir:
        env["CLAUDE_CONFIG_DIR"] = claude_cfg_dir

    if not use_clean_cfg:
        rc, _d, so, se = H.run_ctl(["setup"], env)
        assert rc == 0, so + se
        guard = os.path.join(data, "bin", "agy-guard.exe")
        env.update({
            "AGY_BIN": guard,
            "AGENT_MCP_QUOTA_CHECK_TIMEOUT": "20",
            "MCP_TIMEOUT": "60000",
            "AGY_MCP_FATAL_PATTERNS": "resource_exhausted,individual quota reached",
            "AGY_GUARD_STATE_DIR": os.path.join(data, "guard-runs"),
            "AGY_GUARD_MAX_SECONDS": "300",
            "AGENT_MCP_RUN_DIR": os.path.join(data, "runs"),
        })
        if a.real_agy:
            env.pop("AGYCTL_AGY", None)
            env.pop("AGY_GUARD_REAL_AGY", None)
            env.pop("AGY_GUARD_TARGET_PREFIX", None)
            env.setdefault("AGY_MCP_MODEL", "gemini-4-hydrogen-medium")
        else:
            env.update({
                "AGY_MCP_MODEL": "gemini-4-hydrogen-medium",
                "AGY_GUARD_REAL_AGY": sys.executable,
                "AGY_GUARD_TARGET_PREFIX": '"{}"'.format(H.MOCK),
            })
        env.pop("AGYCTL_RUNS_DIR", None)

    clean_setup_log = []
    if use_clean_cfg:
        for label, subargs in (
            ("marketplace add repo", ["plugin", "marketplace", "add", H.REPO_ROOT]),
            ("marketplace add dep", ["plugin", "marketplace", "add", "artcar12/agent-delegation-mcp"]),
            ("plugin install", ["plugin", "install", "antigravity-dev@antigravity-dev"]),
        ):
            crc, cout = run_claude_subcmd(subargs, env, cwd=claude_cfg_dir)
            clean_setup_log.append((label, crc, cout))
            if needs_login(cout):
                print("NEEDS_LOGIN")
                return 3
            if crc != 0:
                raise RuntimeError("{} failed (rc={}): {}".format(label, crc, cout))

    _rc_ub, usage_before_data, _so_ub, _se_ub = H.run_ctl(["usage"], env)
    usage_before = pool_fractions(usage_before_data)

    reqs = REQS_CORRECTION_REAL if a.scenario == "correction-real" else REQS_DEFAULT
    prompt_text = PROMPT.format(proj=proj, reqs=reqs)
    raw = os.path.join(root, "stream.jsonl")
    prefix_len = len(claude_cmd_prefix())
    cmd = claude_cmd_prefix() + ["-p", prompt_text]
    if not use_clean_cfg:
        cmd += ["--plugin-dir", H.PLUGIN_ROOT]
    cmd += ["--model", a.model, "--max-turns", a.max_turns, "--output-format", "stream-json", "--verbose"]
    extra_flags = cmd[prefix_len + 2:]

    t0 = time.time()
    with open(raw, "w", encoding="utf-8") as fh:
        p = subprocess.run(cmd, cwd=proj, env=env, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=3600)
    secs = time.time() - t0

    raw_text = open(raw, encoding="utf-8", errors="replace").read()
    if needs_login(raw_text):
        print("NEEDS_LOGIN")
        return 3

    calls, final, cost, claude_tokens = [], "", None, None
    for line in raw_text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for c in ev["message"].get("content", []):
                if c.get("type") == "tool_use":
                    inp = c.get("input", {})
                    desc = inp.get("command") or inp.get("file_path") or inp.get("pattern") or \
                        json.dumps({k: (v if len(str(v)) < 160 else str(v)[:160] + "...") for k, v in inp.items()})
                    calls.append("{}: {}".format(c["name"], desc))
        elif ev.get("type") == "user":
            for c in ev["message"].get("content", []) if isinstance(ev["message"].get("content"), list) else []:
                if c.get("type") == "tool_result" and c.get("is_error"):
                    txt = c.get("content")
                    txt = txt if isinstance(txt, str) else json.dumps(txt)
                    calls.append("  -> ERROR: " + txt[:200])
        elif ev.get("type") == "result":
            final = ev.get("result") or ""
            cost = ev.get("total_cost_usd")
            claude_tokens = ev.get("usage")

    _rc_ua, usage_after_data, _so_ua, _se_ua = H.run_ctl(["usage"], env)
    usage_after = pool_fractions(usage_after_data)

    post = {}
    for name, args in (("summary", ["summary", proj]), ("state", ["state", proj]), ("quota-gate", ["quota-gate"]),
                       ("preflight", ["preflight"])):
        e2 = dict(env, AGYCTL_RUNS_DIR=os.path.join(data, "runs"))
        rc2, _d, so2, _se2 = H.run_ctl(args, e2)
        post[name] = "exit {}\n{}".format(rc2, so2.strip())

    gl = H.git(proj, "log", "--oneline").stdout.strip()
    files_changed = (H.git(proj, "diff", "--name-status", baseline_sha, "HEAD").stdout.strip()
                     + "\n" + H.git(proj, "status", "--short").stdout.strip()).strip()
    guard_count, guard_tl = count_tasklist("agy-guard.exe")
    agy_count, agy_tl = count_tasklist("agy.exe")
    mock_log = [] if a.real_agy else H.read_mock_log(proj)
    agy_run_ids = collect_run_ids(proj, data, calls)

    lifecycle_log = []
    if a.lifecycle:
        urc, _ud, uso, use = H.run_ctl(["uninstall"], env)
        lifecycle_log.append(("agyctl uninstall", urc, (uso + "\n" + use).strip()))
        for label, subargs in (
            ("plugin update", ["plugin", "update", "antigravity-dev@antigravity-dev"]),
            ("plugin uninstall", ["plugin", "uninstall", "antigravity-dev@antigravity-dev"]),
            ("plugin prune", ["plugin", "prune", "-y"]),
            ("marketplace remove antigravity-dev", ["plugin", "marketplace", "remove", "antigravity-dev"]),
            ("marketplace remove agent-delegation-mcp", ["plugin", "marketplace", "remove", "agent-delegation-mcp"]),
        ):
            lrc, lout = run_claude_subcmd(subargs, env, cwd=claude_cfg_dir)
            lifecycle_log.append((label, lrc, lout))
        if os.path.isfile(settings):
            s_text = open(settings, encoding="utf-8").read()
            assert "antigravity" not in s_text.lower(), "settings.json still contains antigravity entries: " + s_text
        assert os.path.isfile(os.path.join(proj, "calc.py")), "calc.py missing after lifecycle"
        assert os.path.isfile(os.path.join(proj, "test_calc.py")), "test_calc.py missing after lifecycle"

    mode_label = "REAL" if a.real_agy else "MOCK"
    cfg_label = "clean" if use_clean_cfg else "plugindir"
    md = [
        "# E2E {} (REAL Claude CLI {} + REAL agent-delegation MCP, {} agy, {} config)".format(
            a.scenario, a.model, mode_label, cfg_label),
        "",
        "- date: {}".format(time.strftime("%Y-%m-%d %H:%M:%S")),
        "- claude exit: {}".format(p.returncode),
        "- wall time (seconds): {:.1f}".format(secs),
        "- reported cost (USD, from stream result): {}".format(cost),
        "- reported tokens (from stream result): {}".format(json.dumps(claude_tokens)),
        "- agy run ids: {}".format(json.dumps(agy_run_ids)),
        "- usage before (pool fractions): {}".format(json.dumps(usage_before)),
        "- usage after (pool fractions): {}".format(json.dumps(usage_after)),
        "- leftover processes (tasklist count): agy-guard.exe={}, agy.exe={}".format(guard_count, agy_count),
        "- project: {}".format(proj),
        "- raw stream: {}".format(raw),
        "",
        "## Command",
        "",
        "```",
        "claude -p \"" + PROMPT.format(proj="<proj>", reqs=reqs) + "\" " + " ".join(extra_flags),
        "```",
        "",
    ]
    if clean_setup_log:
        md += ["## Clean-config install", ""]
        for label, crc, cout in clean_setup_log:
            md += ["### {} (rc={})".format(label, crc), "", "```", cout, "```", ""]
    md += ["## Files changed", "", "```", files_changed or "(none)", "```", "",
           "## Tool calls ({})".format(len(calls)), "", "```"] + calls + ["```", "",
           "## Final answer", "", final, "", "## Post-run checks (agyctl, by the harness)", ""]
    for k, v in post.items():
        md += ["### " + k, "", "```", v, "```", ""]
    md += ["### git log", "", "```", gl, "```", ""]
    if not a.real_agy:
        md += ["### mock invocations (dispatches)", "", "```",
               json.dumps([{k: e.get(k) for k in ("invocation", "model", "guard_active", "usage_probe")}
                           for e in mock_log], indent=1),
               "```", ""]
    md += ["### tasklist after run", "", "```",
           "agy-guard.exe ({}):\n{}\nagy.exe ({}):\n{}".format(guard_count, guard_tl, agy_count, agy_tl), "```", ""]
    if lifecycle_log:
        md += ["## Lifecycle (update / uninstall / prune / remove)", ""]
        for label, lrc, lout in lifecycle_log:
            md += ["### {} (rc={})".format(label, lrc), "", "```", lout, "```", ""]

    fname = "{}-{}-{}.md".format(a.scenario, "real" if a.real_agy else "mock", cfg_label)
    ev_dir = os.environ.get("AGY_E2E_EVIDENCE_DIR") or os.path.join(H.REPO_ROOT, "docs", "evidence")
    os.makedirs(ev_dir, exist_ok=True)
    out = os.path.join(ev_dir, fname)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(redact("\n".join(md)) + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
