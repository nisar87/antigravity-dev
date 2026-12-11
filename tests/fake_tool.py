#!/usr/bin/env python3
"""Minimal deterministic fake CLI tool stub for simulated tests (no host tool dependency)."""

import os
import sys


def main():
    args = sys.argv[1:]
    name = os.path.splitext(os.path.basename(sys.argv[0]))[0]
    if "--version" in args or "-V" in args:
        print(f"{name} 1.0.0 (test-stub)")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
