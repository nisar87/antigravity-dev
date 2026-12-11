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


def main():
    args = sys.argv[1:]
    _log(args)

    if args[:1] == ["list"]:
        wid = _opt(args, "--id")
        inst = _load_installed()
        if wid and wid in inst:
            print(f"{wid}  {inst[wid]}")
            return 0
        return 1

    if args[:1] == ["install"]:
        wid = _opt(args, "--id")
        ver = _opt(args, "--version") or "latest"
        if not wid:
            print("winget shim: missing --id", file=sys.stderr)
            return 1
        inst = _load_installed()
        inst[wid] = ver
        _save_installed(inst)
        print(f"Successfully installed {wid} ({ver})")
        return 0

    if args[:1] == ["--version"]:
        print("v1.9.25200")
        return 0

    print(f"winget shim: unsupported args {args}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
