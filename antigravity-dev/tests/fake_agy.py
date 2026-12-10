import json
import os
import subprocess
import sys
import time


def main():
    args = sys.argv[1:]
    if not args:
        print("missing mode", file=sys.stderr)
        return 2

    if args[0] == "echo":
        print(json.dumps(args), flush=True)
        print(json.dumps(sorted(os.environ.keys())), flush=True)
        return 0

    if args[0] == "grandchild-sleep":
        seconds = float(args[1]) if len(args) > 1 else 1.0
        time.sleep(seconds)
        return 0

    filtered = [a for a in args if a != "--print"]
    if not filtered:
        return 0

    mode = filtered[0]
    if mode == "sleep":
        seconds = float(filtered[1]) if len(filtered) > 1 else 1.0
        gc = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "grandchild-sleep", str(seconds)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        print(
            json.dumps(
                {
                    "child_pid": os.getpid(),
                    "parent_pid": os.getppid(),
                    "grandchild_pid": gc.pid,
                }
            ),
            flush=True,
        )
        time.sleep(seconds)
        gc.wait()
        return 0

    if mode == "exit":
        code = int(filtered[1]) if len(filtered) > 1 else 0
        return code

    print(f"unknown mode: {mode}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
