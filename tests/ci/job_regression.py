#!/usr/bin/env python3
"""CI Job (b): run full regression suite and write redacted evidence + step summary."""

import argparse
import json
import os
import subprocess
import sys

CI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(CI_DIR, "..", ".."))
if CI_DIR not in sys.path:
    sys.path.insert(0, CI_DIR)

from common import write_evidence  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run full regression suite for CI.")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "regression"))
    args = parser.parse_args(argv)

    os.makedirs(args.evidence_dir, exist_ok=True)
    raw_json = os.path.join(args.evidence_dir, "raw-timing.json")
    runner = os.path.join(REPO_ROOT, "tests", "run_tests.py")
    env = os.environ.copy()
    for k in list(env.keys()):
        if k == "CLAUDECODE" or k.startswith(("AGY_", "AGYCTL_", "AGYINST_", "MCP_", "CLAUDE", "AGENT_MCP_")):
            env.pop(k, None)
    p = subprocess.run(
        [sys.executable, "-B", runner, "--full", "--json", raw_json],
        cwd=REPO_ROOT,
        env=env,
        check=False,
    )
    timing = {}
    if os.path.isfile(raw_json):
        with open(raw_json, "r", encoding="utf-8") as fh:
            timing = json.load(fh)
        os.unlink(raw_json)

    files_list = timing.get("files") or []
    failures = sum(f.get("failures", 0) for f in files_list)
    errors = sum(f.get("errors", 0) for f in files_list)
    summary = {
        "ok": p.returncode == 0 and bool(timing.get("ok")),
        "job": "regression",
        "returncode": p.returncode,
        "total_tests": timing.get("total_tests"),
        "slow_skipped": timing.get("total_skipped_slow"),
        "failures": failures,
        "errors": errors,
        "seconds": timing.get("total_seconds"),
        "files": files_list,
    }
    write_evidence(
        args.evidence_dir,
        "regression",
        summary,
        markdown_lines=[
            "### CI Job: `regression`",
            f"- **Status**: `{'PASS' if summary['ok'] else 'FAIL'}`",
            f"- **Tests**: `{summary['total_tests']}` (failures=`{summary['failures']}`, errors=`{summary['errors']}`, slow_skipped=`{summary['slow_skipped']}`)",
            f"- **Duration**: `{summary['seconds']}s`",
        ],
    )
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
