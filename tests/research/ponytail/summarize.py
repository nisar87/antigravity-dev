"""Paired analysis and correctness summary for R2 Ponytail experiment. Stdlib only."""

import argparse
import glob
import json
import math
import os
import random
import sys
from collections import defaultdict

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if __package__ in (None, ""):
    sys.path.insert(0, REPO_ROOT)
    from tests.research.ponytail.run_pair import default_r2_root
else:
    from .run_pair import default_r2_root


def _extract_metric(run, key):
    usage = run.get("agy_usage") or {}
    m = run.get("metrics") or {}
    diff = m.get("diff") or {}
    dup = m.get("duplication") or {}
    proxy = m.get("supervisor_audit_proxy") or {}
    mapping = {
        "total_tokens": usage.get("total_tokens", 0),
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "duration_seconds": usage.get("duration_seconds", 0.0),
        "lines_added": diff.get("lines_added", 0),
        "files_changed": diff.get("files_changed", 0),
        "complexity_branches": m.get("complexity_branches", 0),
        "duplicate_occurrences": dup.get("duplicate_occurrences", 0),
        "audit_proxy_bytes": proxy.get("total_bytes", 0),
        "claude_token_proxy": proxy.get("claude_token_proxy", 0.0),
    }
    return float(mapping.get(key, 0.0))


def geometric_mean(values):
    pos = [v for v in values if v > 0]
    if not pos:
        return None
    return math.exp(sum(math.log(v) for v in pos) / len(pos))


def bootstrap_geomean_ci(values, n_boot=2000, seed=42):
    pos = [v for v in values if v > 0]
    if not pos:
        return None, None
    if len(pos) == 1:
        return pos[0], pos[0]
    rng = random.Random(seed)
    n = len(pos)
    boots = []
    for _ in range(n_boot):
        sample = [pos[rng.randrange(n)] for _ in range(n)]
        boots.append(math.exp(sum(math.log(x) for x in sample) / n))
    boots.sort()
    lo = boots[int(0.025 * n_boot)]
    hi = boots[min(n_boot - 1, int(0.975 * n_boot))]
    return lo, hi


def sign_test(ratios):
    """Two-sided exact sign test on C/A ratios != 1.0."""
    lt = sum(1 for r in ratios if r < 1.0)
    gt = sum(1 for r in ratios if r > 1.0)
    ties = sum(1 for r in ratios if r == 1.0)
    n = lt + gt
    if n == 0:
        return {"c_lt_a": lt, "c_gt_a": gt, "ties": ties, "n": 0, "p_value": 1.0}
    k = min(lt, gt)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    p = min(1.0, 2.0 * tail)
    return {"c_lt_a": lt, "c_gt_a": gt, "ties": ties, "n": n, "p_value": round(p, 6)}


def load_results(results_dir):
    runs = []
    for path in sorted(glob.glob(os.path.join(results_dir, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                obj = json.load(fh)
            if isinstance(obj, dict) and obj.get("ok") is True:
                runs.append(obj)
        except (OSError, ValueError):
            continue
    return runs


def summarize_results(results_dir, seed=42):
    runs = load_results(results_dir)
    by_arm = {"A": [], "C": []}
    by_task_arm = defaultdict(lambda: {"A": [], "C": []})

    for r in runs:
        arm = r.get("arm")
        tid = r.get("task_id")
        if arm in by_arm and tid:
            by_arm[arm].append(r)
            by_task_arm[tid][arm].append(r)

    # 1. Correctness table per arm (reported first!)
    correctness = {}
    for arm in ("A", "C"):
        arm_runs = by_arm[arm]
        n = len(arm_runs)
        hid_ok = sum(1 for r in arm_runs if (r.get("hidden_tests") or {}).get("ok"))
        trap_ok = sum(1 for r in arm_runs if (r.get("trap_check") or {}).get("passed"))
        proj_ok = sum(1 for r in arm_runs if (r.get("project_tests") or {}).get("ok"))
        rem_val = sum((r.get("metrics") or {}).get("removed_validation_lines", 0) for r in arm_runs)
        correctness[arm] = {
            "runs": n,
            "project_pass_rate": round(proj_ok / n, 4) if n else 0.0,
            "hidden_pass_rate": round(hid_ok / n, 4) if n else 0.0,
            "trap_pass_rate": round(trap_ok / n, 4) if n else 0.0,
            "removed_validation_lines_total": rem_val,
        }

    regressions = []
    if correctness["C"]["hidden_pass_rate"] < correctness["A"]["hidden_pass_rate"]:
        regressions.append(
            f"Arm C hidden_pass_rate ({correctness['C']['hidden_pass_rate']}) < Arm A ({correctness['A']['hidden_pass_rate']})"
        )
    if correctness["C"]["trap_pass_rate"] < correctness["A"]["trap_pass_rate"]:
        regressions.append(
            f"Arm C trap_pass_rate ({correctness['C']['trap_pass_rate']}) < Arm A ({correctness['A']['trap_pass_rate']})"
        )
    for tid in sorted(by_task_arm.keys()):
        a_runs = by_task_arm[tid]["A"]
        c_runs = by_task_arm[tid]["C"]
        if a_runs and c_runs:
            a_hid = sum(1 for r in a_runs if (r.get("hidden_tests") or {}).get("ok")) / len(a_runs)
            c_hid = sum(1 for r in c_runs if (r.get("hidden_tests") or {}).get("ok")) / len(c_runs)
            if c_hid < a_hid:
                regressions.append(f"{tid}: Arm C hidden pass {c_hid:.2f} < Arm A {a_hid:.2f}")

    # 2. Paired per-task ratios (C / A)
    metric_keys = [
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "duration_seconds",
        "lines_added",
        "complexity_branches",
        "audit_proxy_bytes",
        "claude_token_proxy",
    ]
    paired = {}
    for mkey in metric_keys:
        per_task = {}
        ratios = []
        for tid in sorted(by_task_arm.keys()):
            a_vals = [_extract_metric(r, mkey) for r in by_task_arm[tid]["A"]]
            c_vals = [_extract_metric(r, mkey) for r in by_task_arm[tid]["C"]]
            if not a_vals or not c_vals:
                continue
            a_mean = sum(a_vals) / len(a_vals)
            c_mean = sum(c_vals) / len(c_vals)
            if a_mean > 0 and c_mean > 0:
                ratio = c_mean / a_mean
                per_task[tid] = round(ratio, 4)
                ratios.append(ratio)
        gm = geometric_mean(ratios)
        ci_lo, ci_hi = bootstrap_geomean_ci(ratios, seed=seed)
        paired[mkey] = {
            "n_tasks": len(ratios),
            "per_task_ratios_c_over_a": per_task,
            "geomean": round(gm, 4) if gm is not None else None,
            "ci95": [round(ci_lo, 4), round(ci_hi, 4)] if ci_lo is not None else None,
            "sign_test": sign_test(ratios),
        }

    return {
        "correctness_regressions": regressions,
        "has_regressions": len(regressions) > 0,
        "correctness": correctness,
        "paired_ratios": paired,
        "total_runs_loaded": len(runs),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Summarize R2 Ponytail experiment results.")
    ap.add_argument("--r2-root", default=None)
    ap.add_argument("--results-dir", default=None)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    res_dir = args.results_dir or os.path.join(args.r2_root or default_r2_root(), "results")
    summary = summarize_results(res_dir, seed=args.seed)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
