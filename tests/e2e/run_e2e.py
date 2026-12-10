"""REAL Claude CLI + REAL agent-delegation MCP server, MOCK agy backend (no Gemini quota used).

Usage: python tests/e2e/run_e2e.py success|correction|quota [--model sonnet]
Each run costs Claude usage; keep to the three scenarios. Not part of `unittest discover`.
Evidence: docs/evidence/e2e-<scenario>.md (+ raw stream under the test root).
"""

import argparse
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
REPORT = {"report": "# Iteration report\n\nImplemented add in calc.py; ran python -m unittest (claimed pass).\n"}
SCENARIOS = {
    "success": {"runs": [[FIX, REPORT, {"git_commit": "Iteration 1: implement add"}]]},
    "correction": {"runs": [[BUG, REPORT, {"git_commit": "Iteration 1: implement add"}],
                            [FIX, REPORT, {"git_commit": "Iteration 2: fix add"}]]},
    "quota": {"runs": [[{"quota_429": True}]]},
}
PROMPT = ("/antigravity-dev:antigravity-dev {proj} Requirements: R1 - calc.add(a, b) returns a + b and "
          "test_calc.py passes. Budget: 3 iterations. Pre-approved by the user for this non-interactive test run: "
          "init-project consent, these requirements and this budget, no config lock, no parallel dispatch. "
          "Do not ask questions; if a step needs the user, stop and report what is needed.")


def redact(text):
    user = os.environ.get("USERNAME", "")
    text = text.replace(os.path.expanduser("~"), "<home>").replace(os.path.expanduser("~").replace("\\", "/"), "<home>")
    text = text.replace(os.path.expanduser("~").replace("\\", "\\\\"), "<home>")
    if user:
        text = re.sub(re.escape(user), "<user>", text, flags=re.I)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=sorted(SCENARIOS))
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--max-turns", default="90")
    a = ap.parse_args()

    root = H.new_dir("e2e-" + a.scenario)
    data = os.path.join(root, "data")
    settings = os.path.join(root, "cfg", "settings.json")
    os.makedirs(os.path.dirname(settings))
    proj = H.make_project(SCENARIOS[a.scenario])
    env = H.ctl_env(data, settings)
    rc, d, so, se = H.run_ctl(["setup"], env)
    assert rc == 0, so + se
    guard = os.path.join(data, "bin", "agy-guard.exe")
    env.update({
        "AGY_BIN": guard, "AGY_MCP_MODEL": "gemini-4-hydrogen-high", "AGENT_MCP_QUOTA_CHECK_TIMEOUT": "20",
        "MCP_TIMEOUT": "60000", "AGY_MCP_FATAL_PATTERNS": "resource_exhausted,individual quota reached",
        "AGY_GUARD_REAL_AGY": sys.executable, "AGY_GUARD_TARGET_PREFIX": '"{}"'.format(H.MOCK),
        "AGY_GUARD_STATE_DIR": os.path.join(data, "guard-runs"), "AGY_GUARD_MAX_SECONDS": "300",
        "AGENT_MCP_RUN_DIR": os.path.join(data, "runs"),
    })
    env.pop("AGYCTL_RUNS_DIR", None)
    raw = os.path.join(root, "stream.jsonl")
    cmd = [shutil.which("claude.exe") or shutil.which("claude.cmd") or "claude", "-p", PROMPT.format(proj=proj), "--plugin-dir", H.PLUGIN_ROOT, "--model", a.model,
           "--max-turns", a.max_turns, "--output-format", "stream-json", "--verbose"]
    t0 = time.time()
    with open(raw, "w", encoding="utf-8") as fh:
        p = subprocess.run(cmd, cwd=proj, env=env, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=3600)
    secs = time.time() - t0

    calls, final, cost = [], "", None
    with open(raw, encoding="utf-8", errors="replace") as fh:
        for line in fh:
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

    post = {}
    for name, args in (("summary", ["summary", proj]), ("state", ["state", proj]), ("quota-gate", ["quota-gate"]),
                       ("preflight", ["preflight"])):
        e2 = dict(env, AGYCTL_RUNS_DIR=os.path.join(data, "runs"))
        rc2, _d, so2, se2 = H.run_ctl(args, e2)
        post[name] = "exit {}\n{}".format(rc2, so2.strip())
    gl = H.git(proj, "log", "--oneline").stdout.strip()
    tl = subprocess.run(["tasklist", "/FI", "IMAGENAME eq agy-guard.exe", "/NH"], capture_output=True, text=True).stdout
    mock_log = H.read_mock_log(proj)

    md = ["# E2E {} (REAL Claude CLI {} + REAL agent-delegation MCP, MOCK agy)".format(a.scenario, a.model), "",
          "- date: {}".format(time.strftime("%Y-%m-%d %H:%M:%S")), "- claude exit: {}".format(p.returncode),
          "- seconds: {:.0f}".format(secs), "- reported cost (USD, from stream result): {}".format(cost),
          "- project: {}".format(proj), "- raw stream: {}".format(raw), "",
          "## Command", "", "```", "claude -p" + " \"" + PROMPT.format(proj="<proj>") + "\" " + " ".join(cmd[3:]),
          "```", "", "## Tool calls ({})".format(len(calls)), "", "```"] + calls + ["```", "",
          "## Final answer", "", final, "", "## Post-run checks (agyctl, by the harness)", ""]
    for k, v in post.items():
        md += ["### " + k, "", "```", v, "```", ""]
    md += ["### git log", "", "```", gl, "```", "", "### mock invocations (dispatches)", "",
           "```", json.dumps([{k: e.get(k) for k in ("invocation", "model", "guard_active", "usage_probe")}
                              for e in mock_log], indent=1), "```", "",
           "### tasklist agy-guard.exe after run", "", "```", tl.strip(), "```"]
    out = os.path.join(H.REPO_ROOT, "docs", "evidence", "e2e-{}.md".format(a.scenario))
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(redact("\n".join(md)) + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
