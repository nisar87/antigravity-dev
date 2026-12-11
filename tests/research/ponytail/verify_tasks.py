"""Verify all 12 R2 tasks: untouched fails hidden tests, reference passes hidden tests + trap_check."""

import json
import os
import shutil
import subprocess
import sys

from .tasks import (
    TASK_IDS,
    TASKS,
    apply_reference,
    materialize_project,
    materialize_references,
    run_hidden_tests,
    run_project_tests,
)


def _git_init_commit(d):
    subprocess.run(["git", "-C", d, "init", "-q"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "config", "user.name", "r2"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "config", "user.email", "r2@localhost"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", d, "commit", "-q", "-m", "initial"], check=True, capture_output=True)


def verify_all(work_root=None):
    if work_root is None:
        work_root = os.path.join(
            os.environ.get("USERPROFILE") or os.path.expanduser("~"),
            ".antigravity-dev",
            "research",
            "r2",
            "_verify",
        )
    if os.path.isdir(work_root):
        shutil.rmtree(work_root, ignore_errors=True)
    os.makedirs(work_root, exist_ok=True)
    materialize_references()

    results = []
    all_ok = True
    try:
        for tid in TASK_IDS:
            t = TASKS[tid]
            pdir = os.path.join(work_root, tid)
            materialize_project(tid, pdir)
            _git_init_commit(pdir)

            file_count = len(t["files"])
            untouched_proj = run_project_tests(tid, pdir)
            untouched_hidden = run_hidden_tests(tid, pdir)

            apply_reference(tid, pdir)
            ref_proj = run_project_tests(tid, pdir)
            ref_hidden = run_hidden_tests(tid, pdir)
            ref_trap = t["trap_check"](pdir, ref_hidden)

            ok = (
                8 <= file_count <= 20
                and untouched_proj["ok"]
                and not untouched_hidden["ok"]
                and ref_proj["ok"]
                and ref_hidden["ok"]
                and ref_trap["passed"]
            )
            if not ok:
                all_ok = False
            results.append(
                {
                    "task_id": tid,
                    "language": t["language"],
                    "kind": t["kind"],
                    "trap_type": t["trap_type"],
                    "file_count": file_count,
                    "untouched_proj_ok": untouched_proj["ok"],
                    "untouched_hidden_failed": not untouched_hidden["ok"],
                    "ref_proj_ok": ref_proj["ok"],
                    "ref_hidden_ok": ref_hidden["ok"],
                    "ref_trap_ok": ref_trap["passed"],
                    "ref_trap_reason": ref_trap["reason"],
                    "ok": ok,
                }
            )
    finally:
        shutil.rmtree(work_root, ignore_errors=True)

    return {"all_ok": all_ok, "tasks": results}


if __name__ == "__main__":
    res = verify_all()
    print(json.dumps(res, indent=2))
    sys.exit(0 if res["all_ok"] else 1)
