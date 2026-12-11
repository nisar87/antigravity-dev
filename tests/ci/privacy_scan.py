#!/usr/bin/env python3
"""CI privacy scan: fails on secrets, tokens, personal emails, or user home paths."""

import argparse
import getpass
import json
import os
import re
import subprocess
import sys

CI_DIR = os.path.dirname(os.path.abspath(__file__))
if CI_DIR not in sys.path:
    sys.path.insert(0, CI_DIR)

from common import write_evidence  # noqa: E402

ALLOWED_WIN_USERS = {"<user>", "<name>", "First Last", "WDAGUtilityAccount", "Test"}
ALLOWED_UNIX_USERS = {"<user>", "<name>"}
SKIP_DIR_NAMES = {".git", "__pycache__", "dist", "ci-evidence", ".pytest_cache"}
BINARY_EXTS = {".exe", ".dll", ".zip", ".png", ".jpg", ".jpeg", ".ico", ".sqlite", ".db"}

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
USERS_PATH_RE = re.compile(r"[Cc]:[/\\]{1,2}Users[/\\]{1,2}([^/\\\r\n\"'`]+)")
UNIX_HOME_RE = re.compile(r"(?:^|[\s\"'=(])/(?:home|Users)/([A-Za-z0-9._-]+)")
SECRET_RES = [
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")),
    ("prefixed_sk_key", re.compile(r"sk-(?:proj|live|test)-[A-Za-z0-9_-]{8,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{16,}")),
    ("github_token", re.compile(r"gh[opusr]_[0-9A-Za-z]{16,}")),
    ("github_pat", re.compile(r"github_pat_[0-9A-Za-z_]{16,}")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"Bearer\s+[A-Za-z0-9._-]{24,}")),
]


def _iter_tree_files(root, tracked_only=False):
    if tracked_only:
        out = subprocess.check_output(["git", "ls-files"], cwd=root, text=True, encoding="utf-8")
        for line in out.splitlines():
            rel = line.strip()
            if not rel:
                continue
            full = os.path.join(root, rel)
            if os.path.isfile(full):
                yield rel.replace("\\", "/"), full
        return

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_NAMES)
        for fname in sorted(filenames):
            if fname in SKIP_DIR_NAMES:
                continue
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, root).replace("\\", "/")
            yield rel, full


def scan_tree(root, tracked_only=False):
    root = os.path.abspath(root)
    user = getpass.getuser()
    # runneradmin is the GitHub Actions Windows runner account; flag non-generic personal usernames
    personal_user = user if (user and len(user) > 2 and user.lower() not in ("runneradmin", "test", "user")) else None
    hits = []
    files_scanned = 0

    for rel_norm, full in _iter_tree_files(root, tracked_only=tracked_only):
        ext = os.path.splitext(full)[1].lower()
        if ext in BINARY_EXTS:
            continue
        files_scanned += 1
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()

        is_test_path = rel_norm.startswith("tests/")
        is_research_test = rel_norm.startswith("tests/research/")

        for label, rx in SECRET_RES:
            if rx.search(text):
                hits.append({"file": rel_norm, "kind": label})

        for m in EMAIL_RE.finditer(text):
            em = m.group(0)
            if em.endswith((".invalid", "@example.com", "@example.org")):
                continue
            if is_test_path and (
                em.endswith(("@example.net", "@localhost", ".localhost"))
                or em == "a@b.com"
                or (is_research_test and em.endswith("@x.com"))
            ):
                continue
            hits.append({"file": rel_norm, "kind": f"email:{em}"})

        for m in USERS_PATH_RE.finditer(text):
            name = m.group(1)
            if name not in ALLOWED_WIN_USERS:
                hits.append({"file": rel_norm, "kind": "windows_user_path"})

        for m in UNIX_HOME_RE.finditer(text):
            name = m.group(1)
            if name not in ALLOWED_UNIX_USERS:
                hits.append({"file": rel_norm, "kind": "unix_home_path"})

        if personal_user and personal_user.lower() in text.lower():
            hits.append({"file": rel_norm, "kind": "current_os_user"})

    return {
        "ok": len(hits) == 0,
        "job": "privacy-scan",
        "files_scanned": files_scanned,
        "hits_count": len(hits),
        "hits": hits[:100],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Privacy & secret scan for antigravity-dev tree.")
    parser.add_argument("--root", default=os.path.abspath(os.path.join(CI_DIR, "..", "..")))
    parser.add_argument("--tracked-only", action="store_true")
    parser.add_argument("--evidence-dir", default=os.path.join(os.getcwd(), "ci-evidence", "privacy-scan"))
    args = parser.parse_args(argv)

    summary = scan_tree(args.root, tracked_only=args.tracked_only)
    write_evidence(
        args.evidence_dir,
        "privacy-scan",
        summary,
        markdown_lines=[
            "### CI Job: `privacy-scan`",
            f"- **Status**: `{'PASS' if summary['ok'] else 'FAIL'}`",
            f"- **Files scanned**: `{summary['files_scanned']}`",
            f"- **Hits**: `{summary['hits_count']}`",
        ],
    )
    print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
