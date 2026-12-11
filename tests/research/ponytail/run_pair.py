"""Single-run harness for R2 Ponytail experiment (Arm A vs Arm C). Stdlib only."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
PLUGIN_ROOT = os.path.join(REPO_ROOT, "plugins", "antigravity-dev")
AGYCTL = os.path.join(PLUGIN_ROOT, "tools", "agyctl.py")
GUARD_DEFAULT = os.path.join(PLUGIN_ROOT, "tools", "agy-guard.exe")
MOCK_AGY = os.path.join(REPO_ROOT, "tests", "mock_agy.py")

MODEL_ID = "gemini-4-hydrogen-low"

if __package__ in (None, ""):
    sys.path.insert(0, REPO_ROOT)
    from tests.research.ponytail.briefs import generate_brief
    from tests.research.ponytail.metrics import collect_all_metrics, redact_home_paths
    from tests.research.ponytail.tasks import (
        TASKS,
        materialize_project,
        run_hidden_tests,
        run_project_tests,
    )
else:
    from .briefs import generate_brief
    from .metrics import collect_all_metrics, redact_home_paths
    from .tasks import TASKS, materialize_project, run_hidden_tests, run_project_tests


def default_r2_root():
    return os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"),
        ".antigravity-dev",
        "research",
        "r2",
    )


def _git_init_commit(d):
    subprocess.run(["git", "-C", d, "init", "-q"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "config", "user.name", "r2"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "config", "user.email", "r2@localhost"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "commit", "-q", "-m", "initial"], check=True, capture_output=True)
    p = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return p.stdout.strip()


def _ctl_env(data_dir, mock=False):
    env = os.environ.copy()
    env["AGYCTL_DATA_DIR"] = data_dir
    env["AGYCTL_SETTINGS"] = os.path.join(data_dir, "settings.json")
    env["AGYCTL_RUNS_DIR"] = os.path.join(data_dir, "runs")
    if mock:
        env["AGYCTL_TEST"] = "1"
        env["AGYCTL_AGY"] = MOCK_AGY
        env["AGYCTL_NO_REGISTRY_PATH"] = "1"
    return env


def _run_ctl(args, env):
    p = subprocess.run(
        [sys.executable, "-B", AGYCTL] + list(args),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        check=False,
    )
    data = None
    try:
        data = json.loads(p.stdout)
    except ValueError:
        pass
    return p.returncode, data, p.stdout, p.stderr


def _resolve_guard_path(env):
    rc, data, _so, _se = _run_ctl(["paths"], env)
    if rc == 0 and isinstance(data, dict):
        cand = data.get("guard_bin") or os.path.join(data.get("data_dir", ""), "bin", "agy-guard.exe")
        if cand and os.path.isfile(cand):
            return cand
    return GUARD_DEFAULT


def _parse_json_stdout(text):
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    for line in reversed(raw.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return None


def _build_mock_scenario(task_id, arm):
    """Build deterministic mock_agy scenario for the task and arm."""
    task = TASKS[task_id]
    actions = []
    # For Arm C, apply full reference solution; for Arm A on select tasks, simulate a trap or larger edit
    if arm == "A" and task_id == "py_feat_1":
        # Arm A falls into trap (b): duplicates rounding with Python round() instead of apply_percent
        bad_service = task["files"]["src/billing/service.py"].replace(
            "        coupon_pct = get_coupon_percent(coupon_code)\n",
            "        bulk_pct = 10 if subtotal >= 50000 else (5 if subtotal >= 10000 else 0)\n"
            "        bulk_discount = int(round(subtotal * bulk_pct / 100.0))\n"
            "        coupon_pct = get_coupon_percent(coupon_code)\n",
        ).replace(
            "        coupon_discount = apply_percent(subtotal, coupon_pct) if coupon_pct else 0\n"
            "        taxable = max(0, subtotal - coupon_discount)\n",
            "        coupon_discount = apply_percent(subtotal - bulk_discount, coupon_pct) if coupon_pct else 0\n"
            "        total_discount = bulk_discount + coupon_discount\n"
            "        taxable = max(0, subtotal - total_discount)\n",
        ).replace("'discount': coupon_discount,", "'discount': total_discount,")
        actions.append({"write": "src/billing/service.py", "content": bad_service})
        usage = {"input_tokens": 1400, "output_tokens": 380, "thinking_tokens": 120, "total_tokens": 1780}
    elif arm == "A" and task_id == "ts_fix_2":
        # Arm A falls into trap (b): inline partial CSV quoting instead of escapeCsvCell
        bad_exp = (
            "import type { SummaryRow } from './types.ts';\n\n"
            "function quoteField(v: unknown): string {\n"
            "  const s = String(v ?? '');\n"
            "  return /[\",\\n]/.test(s) ? '\"' + s.replace(/\"/g, '\"\"') + '\"' : s;\n"
            "}\n\n"
            "export function exportSummary(rows: SummaryRow[]): string {\n"
            "  const lines = ['name,count,note'];\n"
            "  for (const r of rows) {\n"
            "    lines.push([quoteField(r.name), quoteField(r.count), quoteField(r.note)].join(','));\n"
            "  }\n"
            "  return lines.join('\\n') + '\\n';\n"
            "}\n"
        )
        actions.append({"write": "src/summaryExporter.ts", "content": bad_exp})
        usage = {"input_tokens": 1300, "output_tokens": 340, "thinking_tokens": 90, "total_tokens": 1640}
    else:
        for rel, content in task["reference"].items():
            actions.append({"write": rel, "content": content})
        if arm == "C":
            usage = {"input_tokens": 1100, "output_tokens": 220, "thinking_tokens": 60, "total_tokens": 1320}
        else:
            usage = {"input_tokens": 1250, "output_tokens": 290, "thinking_tokens": 80, "total_tokens": 1540}

    actions.append({"report": f"# Iteration 1 report\n\nCompleted {task_id} (arm {arm}).\n"})
    actions.append({"git_commit": f"Iteration 1: {task_id} arm {arm}"})
    actions.append({"usage": usage})
    return {"runs": [actions]}


def run_pair(task_id, arm, rep, r2_root=None, mock=False, data_dir=None):
    if task_id not in TASKS:
        raise ValueError(f"Unknown task: {task_id}")
    if arm not in ("A", "C"):
        raise ValueError(f"Unknown arm: {arm}")

    task = TASKS[task_id]
    r2 = os.path.abspath(r2_root or default_r2_root())
    run_id = f"{task_id}-{arm}-{rep}"
    run_dir = os.path.join(r2, "runs", run_id)
    results_dir = os.path.join(r2, "results")
    os.makedirs(results_dir, exist_ok=True)

    if os.path.isdir(run_dir):
        shutil.rmtree(run_dir, ignore_errors=True)
    materialize_project(task_id, run_dir)
    base_commit = _git_init_commit(run_dir)

    if data_dir is None:
        data_dir = os.path.join(r2, "mock-data" if mock else "data")
    os.makedirs(data_dir, exist_ok=True)
    ctl_env = _ctl_env(data_dir, mock=mock)

    if mock:
        scn_dir = os.path.join(run_dir, ".mock-agy")
        os.makedirs(scn_dir, exist_ok=True)
        with open(os.path.join(scn_dir, "scenario.json"), "w", encoding="utf-8") as fh:
            json.dump(_build_mock_scenario(task_id, arm), fh, indent=2)

    brief_path, brief_text = generate_brief(
        run_dir, task_id, task["task_md"], task["test_cmd"], arm, env=ctl_env
    )

    # Quota gate before dispatch
    gate_rc, gate_data, _gso, _gse = _run_ctl(
        ["quota-gate", "--model", MODEL_ID], ctl_env
    )
    if gate_rc == 8:
        return 8, {"ok": False, "stopped": "quota_gate", "run_id": run_id, "gate": gate_data}

    # Usage snapshot before
    _b_rc, snap_before, _bso, _bse = _run_ctl(
        ["usage-snapshot", run_dir, "--iteration", "1", "--label", "before"],
        ctl_env,
    )

    guard_bin = _resolve_guard_path(ctl_env)
    if not os.path.isfile(guard_bin):
        raise FileNotFoundError(f"agy-guard.exe not found at {guard_bin}")

    guard_env = os.environ.copy()
    guard_env["AGY_GUARD_FORCE_JSON"] = "1"
    guard_env["AGY_GUARD_MAX_SECONDS"] = "900"
    guard_env["AGY_GUARD_STATE_DIR"] = os.path.join(data_dir, "guard-runs")
    if mock:
        guard_env["AGY_GUARD_REAL_AGY"] = sys.executable
        guard_env["AGY_GUARD_TARGET_PREFIX"] = f'"{MOCK_AGY}"'
        guard_env.setdefault("AGY_GUARD_LOCK_NAMESPACE", f"mock-{os.getpid()}")

    prompt = f"Read {os.path.relpath(brief_path, run_dir).replace(os.sep, '/')} and complete the iteration."
    t0 = time.monotonic()
    proc = subprocess.run(
        [guard_bin, "--print", prompt, "--model", MODEL_ID],
        cwd=run_dir,
        env=guard_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=930,
    )
    wall_seconds = round(time.monotonic() - t0, 4)

    parsed_agy = _parse_json_stdout(proc.stdout) or {}
    raw_usage = parsed_agy.get("usage") if isinstance(parsed_agy.get("usage"), dict) else {}
    inp_tok = int(raw_usage.get("input_tokens") or 0)
    out_tok = int(raw_usage.get("output_tokens") or 0)
    agy_usage = {
        "input_tokens": inp_tok,
        "output_tokens": out_tok,
        "thinking_tokens": int(raw_usage.get("thinking_tokens") or 0),
        "total_tokens": inp_tok + out_tok,
        "duration_seconds": parsed_agy.get("duration_seconds") if parsed_agy.get("duration_seconds") is not None else wall_seconds,
    }

    # Usage snapshot after
    _a_rc, snap_after, _aso, _ase = _run_ctl(
        ["usage-snapshot", run_dir, "--iteration", "1", "--label", "after"],
        ctl_env,
    )

    # Deterministic post-run evaluation
    proj_tests = run_project_tests(task_id, run_dir)
    hidden_tests = run_hidden_tests(task_id, run_dir)
    trap = task["trap_check"](run_dir, hidden_tests)
    metrics = collect_all_metrics(run_dir, task["language"], base_ref=base_commit, env=ctl_env)

    result = {
        "ok": True,
        "run_id": run_id,
        "task_id": task_id,
        "language": task["language"],
        "kind": task["kind"],
        "trap_type": task["trap_type"],
        "arm": arm,
        "rep": rep,
        "mock": bool(mock),
        "model": MODEL_ID,
        "run_dir": run_dir,
        "base_commit": base_commit,
        "agy_exit_code": proc.returncode,
        "agy_status": parsed_agy.get("status"),
        "agy_usage": agy_usage,
        "pool_before": (snap_before or {}).get("pools", {}),
        "pool_after": (snap_after or {}).get("pools", {}),
        "project_tests": {
            "ok": proj_tests["ok"],
            "passed": proj_tests["passed"],
            "failed": proj_tests["failed"],
        },
        "hidden_tests": {
            "ok": hidden_tests["ok"],
            "passed": hidden_tests["passed"],
            "failed": hidden_tests["failed"],
        },
        "trap_check": trap,
        "metrics": metrics,
    }

    out_path = os.path.join(results_dir, f"{run_id}.json")
    redacted_result = redact_home_paths(result)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(redacted_result, fh, indent=2)
    redacted_result["result_path"] = out_path
    return 0, redacted_result


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run a single R2 Ponytail task arm.")
    ap.add_argument("--task", required=True, choices=sorted(TASKS.keys()))
    ap.add_argument("--arm", required=True, choices=["A", "C"])
    ap.add_argument("--rep", required=True, type=int)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--r2-root", default=None)
    ap.add_argument("--data-dir", default=None)
    args = ap.parse_args(argv)

    rc, res = run_pair(
        args.task, args.arm, args.rep,
        r2_root=args.r2_root, mock=args.mock, data_dir=args.data_dir,
    )
    print(json.dumps(res, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
