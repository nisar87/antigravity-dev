#!/usr/bin/env python3
"""Measure Claude transcript JSONL responses, tokens (thinking separate), cache, and tool calls."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os

_TOOLS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "plugins",
    "antigravity-dev",
    "tools",
)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import agyctl  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="measure_session.py",
        description="Measure supervisor responses, tokens, cache, and tool calls in a Claude transcript JSONL.",
    )
    parser.add_argument("transcript", help="Path to Claude transcript JSONL file.")
    parser.add_argument("--first", type=int, default=None, help="Only count the first N unique responses.")
    parser.add_argument("--since", default=None, help="Include entries at or after this ISO timestamp.")
    parser.add_argument("--until", default=None, help="Include entries at or before this ISO timestamp.")
    parser.add_argument("--show-path", action="store_true", help="Show full redacted transcript path instead of file name only.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args(argv)

    res, rc = agyctl.measure_transcript(
        args.transcript,
        first=args.first,
        since=args.since,
        until=args.until,
        show_path=args.show_path,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(agyctl.format_measure_text(res))
    return rc


if __name__ == "__main__":
    sys.exit(main())
