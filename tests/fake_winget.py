"""Fake winget for SIMULATED install-deps tests. Logs every call to FAKE_WINGET_LOG; installs nothing."""

import json
import os
import sys

PUBLISHERS = {
    "Python.Python.3.12": "Python Software Foundation",
    "astral-sh.uv": "Astral Software Inc.",
    "Git.Git": "The Git Development Community",
    "Google.AntigravityCLI": "Google LLC",
}


def main():
    args = sys.argv[1:]
    with open(os.environ["FAKE_WINGET_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")
    wid = args[args.index("--id") + 1] if "--id" in args else ""
    if args[:1] == ["show"]:
        pub = os.environ.get("FAKE_WINGET_PUBLISHER") or PUBLISHERS.get(wid, "Unknown")
        print("Found {} [{}]\nVersion: 1.0\nPublisher: {}\nDescription: fake".format(wid, wid, pub))
        return 0
    if args[:1] == ["install"]:
        print("Successfully installed (fake)")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
