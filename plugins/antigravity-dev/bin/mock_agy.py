#!/usr/bin/env python3
"""Deterministic mock of the Antigravity CLI (agy) for SIMULATED tests. Stdlib only.

Run it through the guard:
  AGY_GUARD_REAL_AGY=<python.exe>  AGY_GUARD_TARGET_PREFIX="<path>\\mock_agy.py"
or directly: python mock_agy.py <agy args>.

Scenario: <cwd>/.mock-agy/scenario.json (or env MOCK_AGY_SCENARIO), for example
  {"models": "normal" | "renamed" | [ids...],
   "runs": [ [action, ...], [action, ...] ]}      # one list per --print invocation
The invocation counter lives in <cwd>/.mock-agy/state.json; every call is logged to
<cwd>/.mock-agy/log.jsonl. Invocations past the end of "runs" reuse the last entry.

Actions (executed in order):
  {"write": "rel/path", "content": "..."}     {"append": "rel/path", "content": "..."}
  {"delete": "rel/path"}                      {"report": "markdown text"}
  {"malformed_report": true}                  {"git_commit": "message"}
  {"stdout": "text"}  {"stderr": "text"}      {"sleep": seconds}   (spawns a sleeping grandchild)
  {"quota_429": true}                         {"invalid_model": true}
  {"crash": true}  (hard exit 3, no cleanup)  {"exit": code}
"""

import json
import os
import re
import subprocess
import sys
import time

VERSION = "1.5.27 (mock)"
NORMAL_MODELS = [
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)"),
    ("gemini-4-hydrogen-xhigh", "Gemini 4 Hydrogen (XHigh)"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)"),
    ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)"),
    ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
]
RENAMED_MODELS = [
    ("gemini-5-helium-high", "Gemini 5 Helium (High)"),
    ("gemini-5-helium-xhigh", "Gemini 5 Helium (XHigh)"),
    ("gemini-5-helium-medium", "Gemini 5 Helium (Medium)"),
    ("gemini-5-helium-low", "Gemini 5 Helium (Low)"),
]
QUOTA_TEXT = ("error: Individual quota reached. Please upgrade your subscription to increase your limits. "
              "Resets in 166h50m12s.")
QUOTA_JSON = ('AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached. Please upgrade '
              'your subscription to increase your limits. Resets in 166h50m12s.","status":"RESOURCE_EXHAUSTED",'
              '"error_code":429,"code_kind":"http","retryable":true,"error_id":"00000000-mock-0000-0000-000000000000-1"}')


def load_scenario(cwd):
    path = os.environ.get("MOCK_AGY_SCENARIO") or os.path.join(cwd, ".mock-agy", "scenario.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def model_list(scn):
    m = scn.get("models", "normal")
    if m == "renamed":
        return RENAMED_MODELS
    if isinstance(m, list):
        return [(x, x) for x in m]
    return NORMAL_MODELS


def opt(args, name):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return None


def log(cwd, entry):
    d = os.path.join(cwd, ".mock-agy")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "log.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def next_invocation(cwd):
    d = os.path.join(cwd, ".mock-agy")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "state.json")
    try:
        with open(p, "r", encoding="utf-8") as fh:
            n = json.load(fh).get("invocations", 0)
    except (OSError, ValueError):
        n = 0
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"invocations": n + 1}, fh)
    return n


def report_path(cwd, prompt):
    """iterationN-report.md (or the brief name iterationN-brief.md) in the prompt selects N."""
    m = re.search(r"iteration(\d+)-(?:report|brief)\.md", prompt or "")
    if m:
        p = os.path.join(cwd, ".agent-runs", "antigravity-dev", "iteration{}-report.md".format(m.group(1)))
    else:
        p = os.path.join(cwd, ".agent-runs", "report.md")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def safe_rel(cwd, rel):
    full = os.path.abspath(os.path.join(cwd, rel))
    if not full.lower().startswith(os.path.abspath(cwd).lower()):
        raise SystemExit("mock_agy: refusing path outside cwd: " + rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    return full


def invalid_model(model, models):
    sys.stderr.write('error: invalid model selection (--model "{0}" --effort ""): model {0} is not recognized as a '
                     'known model or custom model in settings\n'.format(model))
    sys.stderr.write("Available models:\n")
    for mid, name in models:
        sys.stderr.write("  {}\t{}\n".format(mid, name))
    sys.stderr.flush()
    return 1


def run_print(args, cwd, scn):
    t0 = time.monotonic()
    models = model_list(scn)
    model = opt(args, "--model")
    prompt = opt(args, "--print") or opt(args, "-p") or ""
    json_mode = (opt(args, "--output-format") == "json" or "--output-format=json" in args)
    n = next_invocation(cwd)
    runs = scn.get("runs") or [[{"stdout": "mock: no scenario"}]]
    actions = runs[min(n, len(runs) - 1)]
    log(cwd, {"invocation": n, "model": model, "pid": os.getpid(), "prompt_preview": prompt[:200],
              "guard_active": os.environ.get("AGY_GUARD_ACTIVE"), "env_keys": sorted(os.environ.keys()),
              "output_format": "json" if json_mode else "text"})
    if model and model not in [m[0] for m in models]:
        return invalid_model(model, models)
    m429 = scn.get("model_429") or {}
    if model and ((isinstance(m429, list) and model in m429) or (isinstance(m429, dict) and model in m429)):
        sys.stderr.write(QUOTA_TEXT + "\n" + QUOTA_JSON + "\n")
        sys.stderr.flush()
        return 3
    rc = 0
    stdout_parts = []
    denied_actions = []
    usage_override = None
    for a in actions:
        if "write" in a:
            with open(safe_rel(cwd, a["write"]), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(a.get("content", ""))
        elif "append" in a:
            with open(safe_rel(cwd, a["append"]), "a", encoding="utf-8", newline="\n") as fh:
                fh.write(a.get("content", ""))
        elif "delete" in a:
            try:
                os.unlink(safe_rel(cwd, a["delete"]))
            except OSError:
                pass
        elif "report" in a:
            with open(report_path(cwd, prompt), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(a["report"])
        elif "malformed_report" in a:
            with open(report_path(cwd, prompt), "wb") as fh:
                fh.write(b"\xff\xfe\x00garbage {{{ not markdown \x00\x01")
        elif "git_commit" in a:
            subprocess.run(["git", "add", "-A"], cwd=cwd, capture_output=True, check=False)
            subprocess.run(["git", "commit", "-q", "-m", a["git_commit"]], cwd=cwd, capture_output=True, check=False)
        elif "stdout" in a:
            if json_mode:
                stdout_parts.append(str(a["stdout"]))
            else:
                print(a["stdout"], flush=True)
        if "denied_actions" in a:
            denied_actions.extend(a["denied_actions"] or [])
        if "usage" in a:
            usage_override = a["usage"]
        elif "stderr" in a:
            sys.stderr.write(a["stderr"] + "\n")
            sys.stderr.flush()
        elif "sleep" in a:
            secs = float(a["sleep"])
            gc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "__grandchild_sleep", str(secs)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(json.dumps({"child_pid": os.getpid(), "grandchild_pid": gc.pid}), flush=True)
            log(cwd, {"invocation": n, "child_pid": os.getpid(), "grandchild_pid": gc.pid})
            time.sleep(secs)
        elif "quota_429" in a:
            if "model" not in a or a["model"] == model:
                sys.stderr.write(QUOTA_TEXT + "\n" + QUOTA_JSON + "\n")
                sys.stderr.flush()
                rc = 3
        elif "invalid_model" in a:
            return invalid_model(model or "unknown", models)
        elif "crash" in a:
            sys.stdout.flush()
            os._exit(3)
        elif "exit" in a:
            rc = int(a["exit"])
            break
    if json_mode:
        resp = ("\n".join(stdout_parts) + "\n") if stdout_parts else "OK\n"
        payload = {
            "conversation_id": "00000000-mock-0000-0000-000000000001",
            "status": "SUCCESS" if rc == 0 else "ERROR",
            "response": resp,
            "duration_seconds": round(time.monotonic() - t0, 6),
            "num_turns": 1,
            "usage": usage_override if isinstance(usage_override, dict) else {
                "input_tokens": 100,
                "output_tokens": 20,
                "thinking_tokens": 5,
                "cache_read_tokens": 0,
                "total_tokens": 120,
            },
        }
        if denied_actions:
            payload["denied_actions"] = denied_actions
        print(json.dumps(payload), flush=True)
    return rc


def run_usage(scn):
    u = scn.get("usage")
    if u == "malformed":
        print("{malformed json")
        return 0
    if isinstance(u, str):
        print(u)
        return 0
    if isinstance(u, dict):
        if "timeout" in u:
            time.sleep(float(u["timeout"]))
            return 1
        if "error" in u:
            print(u["error"], file=sys.stderr)
            return int(u.get("exit", 1))
        if "raw" in u:
            print(json.dumps(u["raw"]))
            return 0
    defaults = {
        "Gemini Models": {
            "description": "Models within this group: Gemini 4 Neon, Gemini 4 Carbon, Gemini 4 Hydrogen, "
                           "Orchestrator (Neon), Orchestrator (Carbon), Orchestrator (Argon)",
            "weekly": 1.0,
            "5h": 1.0,
            "weekly_reset": "2026-12-17T02:15:00Z",
            "5h_reset": "2026-12-10T07:15:00Z",
        },
        "Claude and GPT models": {
            "description": "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5",
            "weekly": 1.0,
            "5h": 1.0,
            "weekly_reset": None,
            "5h_reset": None,
        },
    }
    overrides = (u or {}).get("groups") if isinstance(u, dict) else None
    spec = overrides if isinstance(overrides, dict) else defaults
    groups = []
    for gname, gcfg in spec.items():
        base = defaults.get(gname, {})
        merged = dict(base)
        if isinstance(gcfg, dict):
            merged.update(gcfg)
        buckets = []
        if not merged.get("omit_weekly") and merged.get("weekly") is not None:
            bw = {"id": gname.lower().split()[0] + "-weekly", "name": "Weekly Limit Remaining",
                  "window": "weekly", "remaining_fraction": merged["weekly"]}
            if merged.get("weekly_reset"):
                bw["reset_time"] = merged["weekly_reset"]
            buckets.append(bw)
        if not merged.get("omit_5h") and merged.get("5h") is not None:
            b5 = {"id": gname.lower().split()[0] + "-5h", "name": "Five Hour Limit Remaining",
                  "window": "5h", "remaining_fraction": merged["5h"]}
            if merged.get("5h_reset"):
                b5["reset_time"] = merged["5h_reset"]
            buckets.append(b5)
        groups.append({
            "name": gname,
            "description": merged.get("description", ""),
            "buckets": buckets,
        })
    print(json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}))
    return 0


def main():
    args = sys.argv[1:]
    if args[:1] == ["__grandchild_sleep"]:
        time.sleep(float(args[1]))
        return 0
    cwd = os.getcwd()
    scn = load_scenario(cwd)
    if "--version" in args:
        print(VERSION)
        return 0
    if args[:1] == ["usage"]:
        return run_usage(scn)
    if args[:1] == ["models"]:
        print("Fetching available models...")
        for mid, name in model_list(scn):
            print("{}\t{}".format(mid, name))
        return 0
    if "--print" in args or "-p" in args:
        if (opt(args, "-p") or opt(args, "--print")) == "/usage":
            # agent-delegation's quota probe: answered without consuming a scenario step
            log(cwd, {"usage_probe": True})
            print("usage unavailable (mock agy)", file=sys.stderr)
            return 1
        return run_print(args, cwd, scn)
    print("mock agy: unsupported invocation " + json.dumps(args), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
