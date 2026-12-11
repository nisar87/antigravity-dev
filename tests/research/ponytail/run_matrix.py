"""Matrix planner and resumable runner for R2 Ponytail experiment (48 runs). Stdlib only."""

import argparse
import json
import os
import random
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if __package__ in (None, ""):
    sys.path.insert(0, REPO_ROOT)
    from tests.research.ponytail.run_pair import default_r2_root, run_pair
    from tests.research.ponytail.tasks import TASK_IDS, TASKS
else:
    from .run_pair import default_r2_root, run_pair
    from .tasks import TASK_IDS, TASKS


def plan_matrix(task_ids=None, reps=2, seed=42):
    """Plan interleaved A/C runs across tasks and reps (12 x 2 x 2 = 48 by default)."""
    ids = list(task_ids or TASK_IDS)
    rng = random.Random(seed)
    plan = []
    for rep in range(1, reps + 1):
        shuffled = list(ids)
        rng.shuffle(shuffled)
        for idx, tid in enumerate(shuffled):
            # Alternate A/C per task and flip on even reps for counterbalancing
            first_a = ((idx + rep) % 2 == 1)
            arms = ("A", "C") if first_a else ("C", "A")
            for arm in arms:
                plan.append({
                    "task_id": tid,
                    "arm": arm,
                    "rep": rep,
                    "run_id": f"{tid}-{arm}-{rep}",
                })
    return plan


def _is_completed(results_dir, run_id):
    p = os.path.join(results_dir, f"{run_id}.json")
    if not os.path.isfile(p):
        return False
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return isinstance(data, dict) and data.get("ok") is True
    except (OSError, ValueError):
        return False


def _below_reserve(result, reserve_fraction):
    if reserve_fraction <= 0:
        return False
    pools = result.get("pool_after") or {}
    for _pname, pinfo in pools.items():
        if not isinstance(pinfo, dict):
            continue
        for key in ("5h", "weekly"):
            val = pinfo.get(key)
            if isinstance(val, (int, float)) and val <= reserve_fraction:
                return True
    return False


def run_matrix(
    task_ids=None,
    reps=2,
    seed=42,
    r2_root=None,
    mock=False,
    data_dir=None,
    reserve_fraction=0.10,
):
    r2 = os.path.abspath(r2_root or default_r2_root())
    results_dir = os.path.join(r2, "results")
    os.makedirs(results_dir, exist_ok=True)
    plan = plan_matrix(task_ids=task_ids, reps=reps, seed=seed)

    executed = []
    skipped = []
    stopped_reason = None
    exit_code = 0

    for item in plan:
        rid = item["run_id"]
        if _is_completed(results_dir, rid):
            skipped.append(rid)
            continue

        rc, res = run_pair(
            item["task_id"],
            item["arm"],
            item["rep"],
            r2_root=r2,
            mock=mock,
            data_dir=data_dir,
        )
        if rc == 8:
            stopped_reason = "quota_gate"
            exit_code = 8
            break
        executed.append(rid)
        if _below_reserve(res, reserve_fraction):
            stopped_reason = f"reserve_fraction<={reserve_fraction}"
            exit_code = 8
            break

    return exit_code, {
        "ok": exit_code == 0,
        "planned": len(plan),
        "executed": len(executed),
        "skipped": len(skipped),
        "executed_ids": executed,
        "skipped_ids": skipped,
        "stopped_reason": stopped_reason,
        "results_dir": results_dir,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Plan and run R2 Ponytail 48-run matrix.")
    ap.add_argument("--tasks", default=None, help="Comma-separated subset of task IDs.")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--r2-root", default=None)
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--reserve-fraction", type=float, default=0.10)
    ap.add_argument("--plan-only", action="store_true")
    args = ap.parse_args(argv)

    tids = [x.strip() for x in args.tasks.split(",") if x.strip()] if args.tasks else None
    if tids:
        for t in tids:
            if t not in TASKS:
                raise SystemExit(f"Unknown task: {t}")

    if args.plan_only:
        plan = plan_matrix(task_ids=tids, reps=args.reps, seed=args.seed)
        print(json.dumps({"planned": len(plan), "runs": plan}, indent=2))
        return 0

    rc, summary = run_matrix(
        task_ids=tids,
        reps=args.reps,
        seed=args.seed,
        r2_root=args.r2_root,
        mock=args.mock,
        data_dir=args.data_dir,
        reserve_fraction=args.reserve_fraction,
    )
    print(json.dumps(summary, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
