#!/usr/bin/env python3
"""CI Job (c): compile agy-guard.exe with csc.exe, run --self-test and real Job Object guard tests."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

CI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(CI_DIR, "..", ".."))
if CI_DIR not in sys.path:
    sys.path.insert(0, CI_DIR)

from common import run_guard_selftest, write_evidence  # noqa: E402


def find_csc():
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    for cand in (
        os.path.join(windir, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe"),
        os.path.join(windir, "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe"),
    ):
        if os.path.isfile(cand):
            return cand
    return shutil.which("csc.exe") or shutil.which("csc")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compile agy-guard.exe and run guard tests.")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "guard"))
    args = parser.parse_args(argv)

    tmp = tempfile.mkdtemp(prefix="ci-guard-")
    try:
        csc = find_csc()
        if not csc:
            summary = {"ok": False, "job": "guard", "error": "csc.exe not found"}
            write_evidence(args.evidence_dir, "guard", summary)
            return 1

        guard_cs = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "guard", "AgyGuard.cs")
        built_exe = os.path.join(tmp, "agy-guard.exe")
        p_csc = subprocess.run(
            [csc, "/nologo", "/optimize+", "/target:exe", f"/out:{built_exe}", guard_cs],
            capture_output=True, text=True, check=False,
        )
        if p_csc.returncode != 0 or not os.path.isfile(built_exe):
            summary = {
                "ok": False,
                "job": "guard",
                "error": f"csc failed (rc={p_csc.returncode}): {(p_csc.stderr or p_csc.stdout).strip()}",
            }
            write_evidence(args.evidence_dir, "guard", summary)
            return 1

        built_sha = hashlib.sha256(open(built_exe, "rb").read()).hexdigest()
        selftest_ok, st_info = run_guard_selftest(built_exe)

        raw_json = os.path.join(tmp, "guard-tests.json")
        runner = os.path.join(REPO_ROOT, "tests", "run_tests.py")
        p_tests = subprocess.run(
            [
                sys.executable, "-B", runner, "--full", "--json", raw_json,
                "tests/test_guard.py", "tests/test_guard_ext.py",
            ],
            cwd=REPO_ROOT,
            check=False,
        )
        timing = json.load(open(raw_json, "r", encoding="utf-8")) if os.path.isfile(raw_json) else {}
        files_list = timing.get("files") or []
        failures = sum(f.get("failures", 0) for f in files_list)
        errors = sum(f.get("errors", 0) for f in files_list)
        ok = selftest_ok and p_tests.returncode == 0 and bool(timing.get("ok"))
        summary = {
            "ok": ok,
            "job": "guard",
            "csc_ok": True,
            "built_sha256": built_sha,
            "selftest": st_info,
            "guard_tests_rc": p_tests.returncode,
            "total_tests": timing.get("total_tests"),
            "failures": failures,
            "errors": errors,
            "seconds": timing.get("total_seconds"),
        }
        write_evidence(
            args.evidence_dir,
            "guard",
            summary,
            markdown_lines=[
                "### CI Job: `guard`",
                f"- **Status**: `{'PASS' if ok else 'FAIL'}`",
                f"- **csc build + Job-Object self-test**: `rc={st_info.get('rc')}`, `ended_utc={st_info.get('has_ended_utc')}`, `sha256={built_sha[:16]}...`",
                f"- **Guard Job-Object tests**: `{timing.get('total_tests')}` tests (failures=`{failures}`, errors=`{errors}`, `{timing.get('total_seconds')}s`)",
            ],
        )
        print(json.dumps(summary, indent=2))
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
