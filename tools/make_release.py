#!/usr/bin/env python3
"""Build a deterministic release archive from git archive and stamp dist/install.ps1."""

import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SHA_PLACEHOLDER = "__RELEASE_ARCHIVE_SHA256__"
TEST_HOOKS_RE = re.compile(r"\r?\n?[ \t]*# __TEST_HOOKS_BEGIN__.*?# __TEST_HOOKS_END__[ \t]*\r?\n?", re.S)
FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)

EXCLUDED_PREFIXES = (
    ".agent-runs/",
    "sandbox-evidence/",
    "dist/",
    "docs/evidence/real/",
)
ALLOWED_ROOT_FILES = frozenset({
    "install.ps1",
    "README.md",
    "LICENSE",
    "CHANGELOG.md",
    "THIRD-PARTY-NOTICES.md",
})
ALLOWED_TOOLS = frozenset({
    "tools/launcher.py",
    "tools/collect_evidence.py",
})
ALLOWED_USER_DOCS = frozenset({
    "docs/BENCHMARKS.md",
    "docs/DECISIONS.md",
    "docs/EXAMPLE-PROMPTS.md",
    "docs/RECOVERY.md",
    "docs/SECURITY.md",
    "docs/TROUBLESHOOTING.md",
    "docs/USER-GUIDE.md",
})


def is_release_included(rel_path):
    """Return True iff a repo-relative POSIX path belongs in the release archive."""
    norm = rel_path.replace("\\", "/").lstrip("/")
    if norm.startswith(EXCLUDED_PREFIXES):
        return False
    if norm.startswith(".claude-plugin/") or norm.startswith("plugins/"):
        return True
    if norm in ALLOWED_ROOT_FILES or norm in ALLOWED_TOOLS or norm in ALLOWED_USER_DOCS:
        return True
    return False


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def resolve_git_ref(repo_root, tag):
    if tag:
        p = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "refs/tags/{}".format(tag)],
            cwd=repo_root, capture_output=True, text=True, check=False,
        )
        if p.returncode == 0:
            return tag
    return "HEAD"


def build_archive(repo_root, archive_path, tag, ref=None):
    os.makedirs(os.path.dirname(os.path.abspath(archive_path)), exist_ok=True)
    git_ref = ref or resolve_git_ref(repo_root, tag)
    prefix = "antigravity-dev-{}/".format(tag.lstrip("v") or "release")
    tar_bytes = subprocess.check_output(
        ["git", "archive", "--format=tar", "--prefix=" + prefix, git_ref],
        cwd=repo_root,
    )
    entries = []
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            norm_name = member.name.replace("\\", "/")
            rel_path = norm_name[len(prefix):] if norm_name.startswith(prefix) else norm_name
            if not is_release_included(rel_path):
                continue
            fobj = tf.extractfile(member)
            data = fobj.read() if fobj is not None else b""
            entries.append((norm_name, member.mode, data))
    entries.sort(key=lambda item: item[0])

    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, mode, data in entries:
            zi = zipfile.ZipInfo(filename=name, date_time=FIXED_ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 3  # Unix permissions portability
            perm = 0o755 if (mode & 0o111) else 0o644
            zi.external_attr = perm << 16
            zf.writestr(zi, data)


def stamp_installer(template_path, out_path, sha_hex, tag=None, strip_test_hooks=True):
    with open(template_path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if SHA_PLACEHOLDER not in text:
        raise ValueError("Placeholder {} not found in {}".format(SHA_PLACEHOLDER, template_path))
    stamped = text.replace(SHA_PLACEHOLDER, sha_hex)
    if tag:
        stamped = re.sub(
            r'(\[string\]\$Tag\s*=\s*)"[^"]*"',
            r'\1"{}"'.format(tag),
            stamped,
        )
    if strip_test_hooks:
        if "# __TEST_HOOKS_BEGIN__" not in stamped or "# __TEST_HOOKS_END__" not in stamped:
            raise ValueError("Test hook markers not found in {}".format(template_path))
        stamped = TEST_HOOKS_RE.sub("\n", stamped)
        if re.search(r"AGYINST_", stamped, re.I):
            raise ValueError("Refusing release installer: AGYINST_ reference remained after stripping test hooks")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(stamped)


def main():
    parser = argparse.ArgumentParser(description="Build deterministic release zip, SHA256SUMS, and dist/install.ps1.")
    parser.add_argument("--tag", default="v0.10.0")
    parser.add_argument("--ref", default=None, help="Git ref to archive (defaults to <tag> if it exists, else HEAD)")
    parser.add_argument("--output-dir", default=os.path.join(REPO_ROOT, "dist"))
    parser.add_argument("--installer-template", default=os.path.join(REPO_ROOT, "install.ps1"))
    args = parser.parse_args()

    out_dir = os.path.abspath(args.output_dir)
    archive_name = "antigravity-dev-{}.zip".format(args.tag)
    archive_path = os.path.join(out_dir, archive_name)
    stamped_installer = os.path.join(out_dir, "install.ps1")
    collect_src = os.path.join(REPO_ROOT, "tools", "collect_evidence.py")
    collect_dst = os.path.join(out_dir, "collect_evidence.py")
    build_archive(REPO_ROOT, archive_path, args.tag, ref=args.ref)
    sha_hex = sha256_file(archive_path)
    stamp_installer(args.installer_template, stamped_installer, sha_hex, tag=args.tag, strip_test_hooks=True)
    ps1_sha = sha256_file(stamped_installer)
    shutil.copyfile(collect_src, collect_dst)
    collect_sha = sha256_file(collect_dst)
    sums_path = os.path.join(out_dir, "SHA256SUMS")
    with open(sums_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("{}  {}\n".format(sha_hex, archive_name))
        fh.write("{}  install.ps1\n".format(ps1_sha))
        fh.write("{}  collect_evidence.py\n".format(collect_sha))
    print("archive={}".format(archive_path))
    print("sha256={}".format(sha_hex))
    print("installer={}".format(stamped_installer))
    print("collect_evidence={}".format(collect_dst))
    print("sha256sums={}".format(sums_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
