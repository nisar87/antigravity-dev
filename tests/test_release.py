"""SIMULATED (static release checks, no agy, no Claude): verify 0.9.0 packaging and docs."""

import getpass
import hashlib
import json
import os
import re
import subprocess
import unittest

import helpers as H

ALLOWED_WIN_USERS = {"<user>", "<name>", "First Last", "WDAGUtilityAccount", "Test"}
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
USERS_PATH_RE = re.compile(r"[Cc]:[/\\]{1,2}Users[/\\]{1,2}([^/\\\r\n\"'`]+)")
SECRET_RES = [
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{16,}"),
    re.compile(r"ghp_[0-9A-Za-z]{16,}"),
    re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
]


class SimulatedReleaseTests(unittest.TestCase):
    """SIMULATED: release 0.9.0 packaging, manifests, links, and hygiene checks."""

    def _tracked_files(self):
        out = subprocess.check_output(
            ["git", "ls-files"], cwd=H.REPO_ROOT, text=True, encoding="utf-8"
        )
        return [
            os.path.join(H.REPO_ROOT, line.strip())
            for line in out.splitlines()
            if line.strip() and os.path.isfile(os.path.join(H.REPO_ROOT, line.strip()))
        ]

    def test_required_release_files_exist(self):
        required = [
            "LICENSE",
            "README.md",
            "CHANGELOG.md",
            "THIRD-PARTY-NOTICES.md",
            ".gitignore",
            ".claude-plugin/marketplace.json",
            "plugins/antigravity-dev/.claude-plugin/plugin.json",
            "docs/USER-GUIDE.md",
            "docs/EXAMPLE-PROMPTS.md",
            "docs/TROUBLESHOOTING.md",
            "docs/BENCHMARKS.md",
            "docs/SECURITY.md",
            "docs/RECOVERY.md",
            "docs/DECISIONS.md",
            "docs/INTEGRATION-TESTS-PENDING.md",
            "docs/development/audit-log.md",
            "docs/development/DEV-REPORT-9.md",
        ]
        missing = [r for r in required if not os.path.isfile(os.path.join(H.REPO_ROOT, r))]
        self.assertEqual(missing, [], f"Missing release files: {missing}")

    def test_readme_under_250_lines(self):
        readme = os.path.join(H.REPO_ROOT, "README.md")
        with open(readme, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertLess(len(lines), 250, f"README.md has {len(lines)} lines (must be < 250)")

    def test_manifests_version_and_metadata_match_090(self):
        m_path = os.path.join(H.REPO_ROOT, ".claude-plugin", "marketplace.json")
        p_path = os.path.join(H.PLUGIN_ROOT, ".claude-plugin", "plugin.json")
        with open(m_path, encoding="utf-8") as fh:
            m = json.load(fh)
        with open(p_path, encoding="utf-8") as fh:
            p = json.load(fh)
        repo_url = "https://github.com/nisar87/antigravity-dev"

        self.assertEqual(m["owner"]["name"], "antigravity-dev contributors")
        self.assertNotIn("repository", m)
        self.assertNotIn("homepage", m)
        self.assertNotIn("license", m)
        self.assertEqual(m["plugins"][0]["version"], "0.9.0")
        self.assertEqual(m["plugins"][0]["license"], "MIT")
        self.assertEqual(m["plugins"][0]["repository"], repo_url)
        self.assertEqual(m["plugins"][0]["homepage"], repo_url)

        self.assertEqual(p["version"], "0.9.0")
        self.assertEqual(p["author"]["name"], "antigravity-dev contributors")
        self.assertEqual(p["license"], "MIT")
        self.assertEqual(p["repository"], repo_url)
        self.assertEqual(p["homepage"], repo_url)

    def test_tools_layout_no_bin_no_mock_and_guard_sha256(self):
        self.assertFalse(os.path.exists(os.path.join(H.PLUGIN_ROOT, "bin")), "plugins/antigravity-dev/bin must not exist")
        self.assertTrue(os.path.isfile(os.path.join(H.PLUGIN_ROOT, "tools", "agyctl.py")))
        self.assertTrue(os.path.isfile(os.path.join(H.PLUGIN_ROOT, "tools", "agy-guard.exe")))
        self.assertTrue(os.path.isfile(os.path.join(H.REPO_ROOT, "tests", "mock_agy.py")))
        for root, _dirs, files in os.walk(H.PLUGIN_ROOT):
            self.assertNotIn("mock_agy.py", files, "mock_agy.py must not ship inside plugin")
        sha_file = os.path.join(H.PLUGIN_ROOT, "guard", "agy-guard.exe.sha256")
        self.assertTrue(os.path.isfile(sha_file))
        expected = open(sha_file, encoding="utf-8").read().strip().split()[0].lower()
        actual = hashlib.sha256(open(os.path.join(H.PLUGIN_ROOT, "tools", "agy-guard.exe"), "rb").read()).hexdigest()
        self.assertEqual(actual, expected)

    def test_all_json_files_valid(self):
        invalid = []
        for path in self._tracked_files():
            if path.lower().endswith(".json"):
                try:
                    with open(path, encoding="utf-8") as fh:
                        json.load(fh)
                except Exception as exc:
                    invalid.append((os.path.relpath(path, H.REPO_ROOT), str(exc)))
        self.assertEqual(invalid, [], f"Invalid JSON files: {invalid}")

    def test_relative_markdown_links_resolve(self):
        broken = []
        md_roots = [
            os.path.join(H.REPO_ROOT, "README.md"),
            os.path.join(H.REPO_ROOT, "CHANGELOG.md"),
            os.path.join(H.REPO_ROOT, "THIRD-PARTY-NOTICES.md"),
        ]
        for root, dirs, files in os.walk(os.path.join(H.REPO_ROOT, "docs")):
            if "legacy-workflow-kit" in root:
                continue
            for f in files:
                if f.lower().endswith(".md"):
                    md_roots.append(os.path.join(root, f))

        for md in md_roots:
            with open(md, encoding="utf-8") as fh:
                text = fh.read()
            # Strip fenced code blocks before scanning links
            stripped = re.sub(r"```.*?```", "", text, flags=re.S)
            for match in LINK_RE.finditer(stripped):
                target = match.group(1)
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel_part = target.split("#", 1)[0]
                if not rel_part:
                    continue
                resolved = os.path.normpath(os.path.join(os.path.dirname(md), rel_part))
                rel_from_root = os.path.relpath(resolved, H.REPO_ROOT).replace("\\", "/")
                if rel_from_root.startswith("docs/evidence/real/") and not os.path.isdir(os.path.join(H.REPO_ROOT, "docs", "evidence", "real")):
                    continue
                if not os.path.exists(resolved):
                    broken.append((os.path.relpath(md, H.REPO_ROOT), target))
        self.assertEqual(broken, [], f"Broken relative markdown links: {broken}")

    @staticmethod
    def _is_pattern_def_line(rel_norm, line):
        if rel_norm == "tests/ci/privacy_scan.py":
            return (
                ("personal_user =" in line and "user.lower() not in" in line)
                or line.lstrip().startswith("# runner" + "admin is the GitHub Actions")
            )
        if rel_norm == "tests/test_readme_docs.py":
            return "personal =" in line and "user.lower() not in" in line
        return False

    def _scan_tracked_text(self, rel, text, user):
        bad = []
        rel_norm = rel.replace("\\", "/")
        is_test_path = rel_norm.startswith("tests/")
        is_research_test = rel_norm.startswith("tests/research/")
        for rx in SECRET_RES:
            if rx.search(text):
                bad.append((rel, f"secret:{rx.pattern}"))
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
            bad.append((rel, f"email:{em}"))
        for m in USERS_PATH_RE.finditer(text):
            name = m.group(1)
            if name not in ALLOWED_WIN_USERS:
                bad.append((rel, f"users_path:{m.group(0)}"))
        if user and len(user) > 2:
            user_l = user.lower()
            for line in text.splitlines():
                if self._is_pattern_def_line(rel_norm, line):
                    continue
                if user_l in line.lower():
                    bad.append((rel, f"current_user:{user}"))
                    break
        return bad

    def test_no_secrets_emails_or_personal_paths_in_tracked_files(self):
        user = getpass.getuser()
        bad = []
        for path in self._tracked_files():
            if path.lower().endswith(".exe"):
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            rel = os.path.relpath(path, H.REPO_ROOT)
            bad.extend(self._scan_tracked_text(rel, text, user))
        self.assertEqual(bad, [], f"Sensitive/personal patterns found: {bad}")

    def test_no_secrets_check_allows_pattern_definition_lines_only(self):
        ci_user = "runner" + "admin"
        for rel in ("tests/ci/privacy_scan.py", "tests/test_readme_docs.py"):
            full = os.path.join(H.REPO_ROOT, rel)
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            self.assertEqual(self._scan_tracked_text(rel, text, ci_user), [])
        # Any non-exempt line containing the OS username must still be flagged
        self.assertEqual(
            self._scan_tracked_text("README.md", f"path C:\\temp\\{ci_user}\\file", ci_user),
            [("README.md", f"current_user:{ci_user}")],
        )
        self.assertEqual(
            self._scan_tracked_text("tests/ci/privacy_scan.py", f"leak = '{ci_user}'", ci_user),
            [("tests/ci/privacy_scan.py", f"current_user:{ci_user}")],
        )


if __name__ == "__main__":
    unittest.main()
