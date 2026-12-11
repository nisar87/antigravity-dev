#!/usr/bin/env python3
"""Generate a gitignored antigravity-dev.wsb with resolved host paths from the tracked template."""

import argparse
import os
import sys
import xml.etree.ElementTree as ET


SANDBOX_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO_ROOT = os.path.abspath(os.path.join(SANDBOX_DIR, "..", ".."))
DEFAULT_TEMPLATE = os.path.join(SANDBOX_DIR, "antigravity-dev.wsb")
PLACEHOLDER_ROOT = r"C:\path\to\antigravity-dev-plugin"


def generate_wsb(repo_root=DEFAULT_REPO_ROOT, template_path=DEFAULT_TEMPLATE, output_path=None):
    """Render antigravity-dev.wsb with resolved dist/ and sandbox-evidence/ paths."""
    resolved_root = os.path.abspath(repo_root)
    out_path = os.path.abspath(output_path or os.path.join(resolved_root, "antigravity-dev.wsb"))
    evidence_dir = os.path.join(resolved_root, "sandbox-evidence")
    dist_dir = os.path.join(resolved_root, "dist")
    os.makedirs(evidence_dir, exist_ok=True)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)

    with open(template_path, "r", encoding="utf-8") as fh:
        template_text = fh.read()

    if PLACEHOLDER_ROOT not in template_text:
        raise ValueError(f"Placeholder {PLACEHOLDER_ROOT!r} not found in {template_path}")

    rendered = template_text.replace(PLACEHOLDER_ROOT, resolved_root)
    # Validate rendered XML structure and resolved mapped folders before writing.
    root = ET.fromstring(rendered)
    host_folders = [f.findtext("HostFolder") or "" for f in root.findall("./MappedFolders/MappedFolder")]
    if dist_dir not in host_folders or evidence_dir not in host_folders:
        raise ValueError("Generated .wsb missing expected resolved HostFolder paths")

    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(rendered)

    return {
        "ok": True,
        "output": out_path,
        "dist": dist_dir,
        "sandbox_evidence": evidence_dir,
        "dist_exists": os.path.isdir(dist_dir),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate gitignored antigravity-dev.wsb with resolved repo dist/ and sandbox-evidence/ paths."
    )
    parser.add_argument("--repo-root", default=DEFAULT_REPO_ROOT, help="Repository root path")
    parser.add_argument("--template", default=DEFAULT_TEMPLATE, help="Path to template .wsb")
    parser.add_argument(
        "--output",
        default=None,
        help="Output .wsb path (defaults to <repo-root>/antigravity-dev.wsb)",
    )
    args = parser.parse_args(argv)
    info = generate_wsb(repo_root=args.repo_root, template_path=args.template, output_path=args.output)
    print(f"wsb={info['output']}")
    print(f"dist={info['dist']} (exists={info['dist_exists']})")
    print(f"sandbox_evidence={info['sandbox_evidence']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
