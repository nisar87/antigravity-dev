#!/usr/bin/env python3
"""Simulated winget shim for CI (records calls, tracks installed IDs in AGY_CI_SHIM_STATE_DIR)."""

import json
import os
import sys


def _log(args):
    log_dir = os.environ.get("AGY_CI_SHIM_LOG_DIR", "").strip()
    if not log_dir:
        return
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "winget.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tool": "winget", "argv": args}) + "\n")


def _state_file():
    sdir = os.environ.get("AGY_CI_SHIM_STATE_DIR", "").strip() or os.path.dirname(os.path.abspath(__file__))
    os.makedirs(sdir, exist_ok=True)
    return os.path.join(sdir, "winget_installed.json")


def _load_installed():
    sf = _state_file()
    if os.path.isfile(sf):
        with open(sf, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {}


def _save_installed(data):
    sf = _state_file()
    with open(sf, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def _opt(args, flag):
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            return args[idx + 1]
    return ""


SHIMS_DIR = os.path.dirname(os.path.abspath(__file__))

PUBLISHERS = {
    "Python.Python.3.12": ("Python Software Foundation", "3.12.10"),
    "Git.Git": ("The Git Development Community", "2.56.1"),
    "astral-sh.uv": ("Astral Software Inc.", "0.13.14"),
    "Google.AntigravityCLI": ("Google LLC", "1.5.27"),
    "Anthropic.ClaudeCode": ("Anthropic, PBC", "2.1.332"),
    "Anthropic.Claude": ("Anthropic, PBC", "18.57950.2"),
}


def _materialize_tool_shim(wid, ver):
    bin_dir = os.environ.get("AGY_CI_WINGET_BIN_DIR", "").strip()
    if not bin_dir:
        return
    os.makedirs(bin_dir, exist_ok=True)
    if wid == "astral-sh.uv":
        body = f"@echo off\r\nif \"%~1\"==\"--version\" (\r\n  echo uv {ver}\r\n  exit /b 0\r\n)\r\nexit /b 0\r\n"
        with open(os.path.join(bin_dir, "uv.cmd"), "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
    elif wid == "Google.AntigravityCLI":
        shim = os.path.join(SHIMS_DIR, "agy_shim.py")
        body = (
            "@echo off\r\nsetlocal\r\n"
            "if defined AGY_CI_PYTHON (\r\n"
            f"  \"%AGY_CI_PYTHON%\" -B \"{shim}\" %*\r\n"
            ") else (\r\n"
            f"  python -B \"{shim}\" %*\r\n"
            ")\r\nexit /b %ERRORLEVEL%\r\n"
        )
        with open(os.path.join(bin_dir, "agy.cmd"), "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
    elif wid == "Anthropic.ClaudeCode":
        shim = os.path.join(SHIMS_DIR, "claude_shim.py")
        body = (
            "@echo off\r\nsetlocal\r\n"
            "if defined AGY_CI_PYTHON (\r\n"
            f"  \"%AGY_CI_PYTHON%\" -B \"{shim}\" %*\r\n"
            ") else (\r\n"
            f"  python -B \"{shim}\" %*\r\n"
            ")\r\nexit /b %ERRORLEVEL%\r\n"
        )
        with open(os.path.join(bin_dir, "claude.cmd"), "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
    elif wid == "Python.Python.3.12":
        body = (
            "@echo off\r\nsetlocal\r\n"
            "if defined AGY_CI_PYTHON (\r\n"
            "  \"%AGY_CI_PYTHON%\" %*\r\n"
            ") else (\r\n"
            "  python %*\r\n"
            ")\r\nexit /b %ERRORLEVEL%\r\n"
        )
        with open(os.path.join(bin_dir, "python.cmd"), "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
    elif wid == "Git.Git":
        body = f"@echo off\r\nif \"%~1\"==\"--version\" (\r\n  echo git version {ver}.windows.1\r\n  exit /b 0\r\n)\r\nexit /b 0\r\n"
        with open(os.path.join(bin_dir, "git.cmd"), "w", encoding="utf-8", newline="") as fh:
            fh.write(body)


def main():
    args = sys.argv[1:]
    _log(args)

    if args[:1] == ["show"]:
        wid = _opt(args, "--id")
        pub, default_ver = PUBLISHERS.get(wid, ("Unknown", "1.0.0"))
        pub = os.environ.get("FAKE_WINGET_PUBLISHER") or pub
        print(f"Found {wid} [{wid}]\nVersion: {default_ver}\nPublisher: {pub}\nDescription: ci-shim")
        return 0

    if args[:1] == ["list"]:
        wid = _opt(args, "--id")
        inst = _load_installed()
        if wid and wid in inst:
            print(f"{wid}  {inst[wid]}")
            return 0
        return 1

    if args[:1] == ["install"]:
        wid = _opt(args, "--id")
        ver = _opt(args, "--version") or PUBLISHERS.get(wid, ("", "latest"))[1]
        if not wid:
            print("winget shim: missing --id", file=sys.stderr)
            return 1
        inst = _load_installed()
        inst[wid] = ver
        _save_installed(inst)
        _materialize_tool_shim(wid, ver)
        print(f"Successfully installed {wid} ({ver})")
        return 0

    if args[:1] == ["--version"]:
        print("v1.9.25200")
        return 0

    print(f"winget shim: unsupported args {args}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
