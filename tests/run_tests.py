#!/usr/bin/env python3
"""Test runner for antigravity-dev with --fast and --full modes and per-file timing."""

import sys

sys.dont_write_bytecode = True

import argparse
import glob
import io
import json
import os
import time
import unittest

ISOLATED_ENV_PREFIXES = ("AGY_", "AGYCTL_", "AGYINST_", "MCP_", "CLAUDE", "AGENT_MCP_")


def scrub_host_env(env=None):
    """Remove host AGY_*, AGYCTL_*, AGYINST_*, MCP_*, AGENT_MCP_*, CLAUDE* / CLAUDECODE vars."""
    target = os.environ if env is None else env
    for k in list(target.keys()):
        if k == "CLAUDECODE" or k.startswith(ISOLATED_ENV_PREFIXES):
            target.pop(k, None)
    return target


scrub_host_env(os.environ)

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
for _p in (REPO_ROOT, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _is_slow_test(test):
    if getattr(test, "_slow", False) or getattr(type(test), "_slow", False):
        return True
    method_name = getattr(test, "_testMethodName", None)
    if method_name:
        method = getattr(type(test), method_name, None)
        if getattr(method, "_slow", False):
            return True
    return False


def _filter_suite(suite, include_slow):
    kept = unittest.TestSuite()
    skipped = 0
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            sub, sub_skipped = _filter_suite(item, include_slow)
            skipped += sub_skipped
            if sub.countTestCases() > 0:
                kept.addTest(sub)
        else:
            if not include_slow and _is_slow_test(item):
                skipped += 1
            else:
                kept.addTest(item)
    return kept, skipped


def main(argv=None):
    scrub_host_env(os.environ)
    parser = argparse.ArgumentParser(description="Run antigravity-dev test suite.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true", help="Skip @slow real-process tests.")
    mode.add_argument("--full", action="store_true", help="Run all tests including @slow.")
    parser.add_argument("--json", dest="json_path", help="Write per-file timing report JSON.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose unittest output.")
    parser.add_argument("files", nargs="*", help="Optional test file names or module names.")
    args = parser.parse_args(argv)

    include_slow = bool(args.full)  # default runs --fast (< 8 min) unless --full is given

    if args.files:
        mod_names = []
        for f in args.files:
            base = os.path.basename(f)
            if base.endswith(".py"):
                base = base[:-3]
            mod_names.append(base)
    else:
        mod_names = sorted(
            os.path.basename(p)[:-3]
            for p in glob.glob(os.path.join(TESTS_DIR, "test_*.py"))
        )

    loader = unittest.TestLoader()
    verbosity = 2 if args.verbose else 1
    results = []
    total_tests = 0
    total_skipped_slow = 0
    total_failures = 0
    total_errors = 0
    t_all = time.monotonic()

    for mod in mod_names:
        suite = loader.loadTestsFromName(mod)
        filtered, skipped_slow = _filter_suite(suite, include_slow)
        total_skipped_slow += skipped_slow
        count = filtered.countTestCases()
        if count == 0:
            results.append({
                "file": f"tests/{mod}.py",
                "tests": 0,
                "skipped_slow": skipped_slow,
                "seconds": 0.0,
                "ok": True,
            })
            print(f"[SKIP] tests/{mod}.py (0 fast tests, {skipped_slow} slow skipped)", flush=True)
            continue

        buf = io.StringIO()
        runner = unittest.TextTestRunner(stream=buf, verbosity=verbosity)
        t0 = time.monotonic()
        res = runner.run(filtered)
        dt = round(time.monotonic() - t0, 2)
        ok = res.wasSuccessful()
        total_tests += res.testsRun
        total_failures += len(res.failures)
        total_errors += len(res.errors)

        results.append({
            "file": f"tests/{mod}.py",
            "tests": res.testsRun,
            "skipped_slow": skipped_slow,
            "seconds": dt,
            "ok": ok,
            "failures": len(res.failures),
            "errors": len(res.errors),
        })
        status = "OK" if ok else "FAIL"
        extra = f", {skipped_slow} slow skipped" if skipped_slow else ""
        print(f"[{status}] tests/{mod}.py: {res.testsRun} tests in {dt:.2f}s{extra}", flush=True)
        if not ok or args.verbose:
            sys.stdout.write(buf.getvalue())
            sys.stdout.flush()

    total_dt = round(time.monotonic() - t_all, 2)
    mode_label = "FULL" if include_slow else "FAST"
    overall_ok = (total_failures == 0 and total_errors == 0)
    print(
        f"\n{mode_label} SUMMARY: {total_tests} tests in {total_dt:.2f}s "
        f"(slow_skipped={total_skipped_slow}, failures={total_failures}, errors={total_errors}) "
        f"- {'OK' if overall_ok else 'FAILED'}",
        flush=True,
    )

    if args.json_path:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_path)), exist_ok=True)
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump({
                "mode": mode_label.lower(),
                "total_tests": total_tests,
                "total_skipped_slow": total_skipped_slow,
                "total_seconds": total_dt,
                "ok": overall_ok,
                "files": results,
            }, fh, indent=2)

    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
