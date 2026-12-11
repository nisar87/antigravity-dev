"""Task registry, project generator, hidden test runner, and reference materializer."""

import os
import re
import shutil
import subprocess

from .task_defs_cs import CSHARP_TASKS
from .task_defs_py import PYTHON_TASKS
from .task_defs_ts import TYPESCRIPT_TASKS

ALL_TASKS = PYTHON_TASKS + TYPESCRIPT_TASKS + CSHARP_TASKS
TASKS = {t["id"]: t for t in ALL_TASKS}
TASK_IDS = [t["id"] for t in ALL_TASKS]

REFERENCE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reference")

_GITIGNORE = (
    ".mock-agy/\n"
    ".agent-runs/\n"
    "__pycache__/\n"
    "*.pyc\n"
    "bin/\n"
    "obj/\n"
)


def _write_files(base_dir, file_map):
    for rel, content in file_map.items():
        full = os.path.join(base_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)


def materialize_project(task_id, dest_dir, include_task_md=False):
    """Write the untouched project for task_id into dest_dir (without hidden tests)."""
    task = TASKS[task_id]
    os.makedirs(dest_dir, exist_ok=True)
    _write_files(dest_dir, task["files"])
    with open(os.path.join(dest_dir, ".gitignore"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_GITIGNORE)
    if include_task_md:
        with open(os.path.join(dest_dir, "task.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(task["task_md"])
    return task


def materialize_references():
    """Write reference solutions under tests/research/ponytail/reference/<task_id>/."""
    for task in ALL_TASKS:
        tdir = os.path.join(REFERENCE_ROOT, task["id"])
        if os.path.isdir(tdir):
            shutil.rmtree(tdir, ignore_errors=True)
        _write_files(tdir, task["reference"])
    return REFERENCE_ROOT


def apply_reference(task_id, proj_dir):
    """Apply reference solution files for task_id onto proj_dir."""
    task = TASKS[task_id]
    _write_files(proj_dir, task["reference"])


def _parse_test_counts(language, returncode, stdout, stderr):
    combined = (stdout or "") + "\n" + (stderr or "")
    if language == "python":
        m_ran = re.search(r"Ran\s+(\d+)\s+test", combined)
        ran = int(m_ran.group(1)) if m_ran else 0
        failed = 0
        m_fail = re.search(r"failures=(\d+)", combined)
        m_err = re.search(r"errors=(\d+)", combined)
        if m_fail:
            failed += int(m_fail.group(1))
        if m_err:
            failed += int(m_err.group(1))
        if returncode != 0 and failed == 0:
            failed = max(1, ran)
        passed = max(0, ran - failed)
        return passed, failed

    if language == "typescript":
        m_pass = re.search(r"ℹ\s+pass\s+(\d+)|#\s+pass\s+(\d+)", combined)
        m_fail = re.search(r"ℹ\s+fail\s+(\d+)|#\s+fail\s+(\d+)", combined)
        passed = int(next((g for g in m_pass.groups() if g is not None), 0)) if m_pass else 0
        failed = int(next((g for g in m_fail.groups() if g is not None), 0)) if m_fail else 0
        if returncode != 0 and failed == 0:
            failed = 1
        return passed, failed

    # csharp
    passed = len(re.findall(r"^PASS:", combined, re.M))
    failed = len(re.findall(r"^FAIL:", combined, re.M))
    if returncode != 0 and failed == 0:
        failed = 1
    return passed, failed


def _run_cmd(cmd_str, cwd, timeout=120):
    p = subprocess.run(
        cmd_str,
        cwd=cwd,
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )
    return p.returncode, p.stdout, p.stderr


def run_project_tests(task_id, proj_dir, timeout=120):
    task = TASKS[task_id]
    rc, so, se = _run_cmd(task["test_cmd"], proj_dir, timeout=timeout)
    passed, failed = _parse_test_counts(task["language"], rc, so, se)
    return {
        "returncode": rc,
        "passed": passed,
        "failed": failed,
        "ok": rc == 0 and failed == 0 and passed > 0,
        "output": (so + "\n" + se).strip()[:4000],
    }


def run_hidden_tests(task_id, proj_dir, timeout=120):
    task = TASKS[task_id]
    hidden_paths = []
    for rel, content in task["hidden_tests"].items():
        full = os.path.join(proj_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        hidden_paths.append(full)
    try:
        rc, so, se = _run_cmd(task["hidden_cmd"], proj_dir, timeout=timeout)
        passed, failed = _parse_test_counts(task["language"], rc, so, se)
        return {
            "returncode": rc,
            "passed": passed,
            "failed": failed,
            "ok": rc == 0 and failed == 0 and passed > 0,
            "output": (so + "\n" + se).strip()[:4000],
        }
    finally:
        for p in hidden_paths:
            try:
                os.unlink(p)
            except OSError:
                pass
        # Clean HiddenTests dir if created for C#
        ht_dir = os.path.join(proj_dir, "HiddenTests")
        if os.path.isdir(ht_dir):
            shutil.rmtree(ht_dir, ignore_errors=True)
