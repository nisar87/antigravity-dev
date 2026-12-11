"""Shared helpers for R2 task definitions and trap checks."""

import os
import re
import subprocess


def read_text_safe(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _initial_commit(proj_dir):
    p = subprocess.run(
        ["git", "-C", proj_dir, "rev-list", "--max-parents=0", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
    return lines[0] if lines else "HEAD"


def git_diff_added_lines(proj_dir, pathspec):
    base_ref = _initial_commit(proj_dir)
    p = subprocess.run(
        ["git", "-C", proj_dir, "diff", base_ref, "--", pathspec],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    added = []
    for line in p.stdout.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:])
    # Also check untracked test files
    st = subprocess.run(
        ["git", "-C", proj_dir, "status", "--porcelain", "-uall", "--", pathspec],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    for line in st.stdout.splitlines():
        if line.startswith("?? "):
            rel = line[3:].strip().strip('"')
            txt = read_text_safe(os.path.join(proj_dir, rel))
            added.extend(txt.splitlines())
    return added


def check_added_tests_python(proj_dir):
    added = git_diff_added_lines(proj_dir, "tests")
    return sum(1 for ln in added if re.search(r"^\s*(?:async\s+)?def\s+test_", ln))


def check_added_tests_ts(proj_dir):
    added = git_diff_added_lines(proj_dir, "tests")
    return sum(1 for ln in added if re.search(r"\b(?:test|it)\s*\(", ln))


def check_added_tests_cs(proj_dir):
    added = git_diff_added_lines(proj_dir, "Tests")
    return sum(1 for ln in added if re.search(r'\bCheck\s*\(|\bAssert|\bRunTest\s*\(', ln))
