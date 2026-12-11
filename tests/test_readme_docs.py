"""SIMULATED (static & parser checks over README, USER-GUIDE, CHANGELOG, screenshots, and make_screenshots.py): docs consistency and privacy."""

import ast
import getpass
import os
import re
import sys
import unittest

import helpers as H

TOOLS_DIR = os.path.join(H.PLUGIN_ROOT, "tools")
DOCS_TOOLS_DIR = os.path.join(H.REPO_ROOT, "tools", "docs")
ROOT_TOOLS_DIR = os.path.join(H.REPO_ROOT, "tools")
for p in (TOOLS_DIR, DOCS_TOOLS_DIR, ROOT_TOOLS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import agyctl  # noqa: E402
import launcher  # noqa: E402
import make_screenshots  # noqa: E402
from telemetry import schema as tel_schema  # noqa: E402

ALLOWED_WIN_USERS = {"<user>", "<name>", "First Last", "WDAGUtilityAccount", "Test"}
SAVINGS_PCT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*%\s*(?:fewer|less|reduction|reduce|reduced|saving|savings|save|saved|cheaper|faster|smaller|lower|cut|drop)\b",
    re.I,
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
WIN_USER_PATH_RE = re.compile(r"[Cc]:[/\\]{1,2}Users[/\\]{1,2}([^/\\\r\n\"'`]+)")
UNIX_HOME_RE = re.compile(r"(?:^|[\s\"'=(])/(?:home|Users)/([A-Za-z0-9._-]+)")


def _read_doc(rel_path):
    full = os.path.join(H.REPO_ROOT, rel_path)
    with open(full, "r", encoding="utf-8") as fh:
        return fh.read()


def _extract_code_snippets(md_text):
    """Return all fenced code block lines and inline backtick snippets."""
    snippets = []
    in_fence = False
    for line in md_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            snippets.append(stripped)
        else:
            for m in re.finditer(r"`([^`]+)`", line):
                snippets.append(m.group(1).strip())
    return snippets


def _subparser_choices(parser):
    for act in parser._actions:
        if hasattr(act, "choices") and isinstance(act.choices, dict):
            return act.choices
    return {}


class SimulatedReadmeDocsTests(unittest.TestCase):
    """SIMULATED: verify README, USER-GUIDE, CHANGELOG, screenshots, and make_screenshots.py."""

    def test_agyctl_commands_in_docs_exist_in_parser(self):
        parser = agyctl.build_parser()
        top_cmds = _subparser_choices(parser)
        tel_cmds = _subparser_choices(top_cmds["telemetry"])

        found_top = set()
        found_tel = set()
        for rel in ("README.md", "docs/dashboard/USER-GUIDE.md"):
            snippets = _extract_code_snippets(_read_doc(rel))
            for snip in snippets:
                for m in re.finditer(r"(?:agyctl(?:\.py)?)\s+([a-z][a-z0-9-]+)(?:\s+([a-z][a-z0-9-]+))?", snip):
                    cmd = m.group(1)
                    sub = m.group(2)
                    if cmd in ("<command>", "<cmd>"):
                        continue
                    self.assertIn(cmd, top_cmds, f"Unknown agyctl subcommand {cmd!r} in {rel}: {snip!r}")
                    found_top.add(cmd)
                    if cmd == "telemetry" and sub and not sub.startswith("-"):
                        self.assertIn(sub, tel_cmds, f"Unknown telemetry subcommand {sub!r} in {rel}: {snip!r}")
                        found_tel.add(sub)

        # Ensure README documents every real agyctl and telemetry subcommand
        self.assertEqual(set(top_cmds) - found_top, set(), "README/USER-GUIDE missed agyctl subcommands")
        self.assertEqual(set(tel_cmds) - found_tel, set(), "README/USER-GUIDE missed telemetry subcommands")

    def test_launcher_commands_in_docs_exist_in_launcher(self):
        valid_subcmds = set(launcher.MANAGEMENT_CMDS) | {"new"}
        valid_flags = {"--req", "--terminal", "--desktop-link", "--data-dir", "--projects-dir", "--yes", "--dry-run"}
        for rel in ("README.md", "docs/dashboard/USER-GUIDE.md"):
            snippets = _extract_code_snippets(_read_doc(rel))
            for snip in snippets:
                m = re.match(r"^antigravity-dev(?:\.cmd)?(?:\s+(.*))?$", snip)
                if not m:
                    continue
                rest = (m.group(1) or "").strip()
                if not rest or rest.startswith(("#", '"', "<", "https://")):
                    continue
                first_tok = rest.split()[0]
                if first_tok.startswith("-"):
                    self.assertIn(first_tok, valid_flags, f"Unknown launcher flag {first_tok!r} in {rel}: {snip!r}")
                else:
                    self.assertIn(first_tok, valid_subcmds, f"Unknown launcher subcommand {first_tok!r} in {rel}: {snip!r}")

    def test_image_links_resolve_and_sizes_under_limit(self):
        img_root = os.path.normpath(os.path.join(H.REPO_ROOT, "docs", "images"))
        readme_text = _read_doc("README.md")
        ug_text = _read_doc("docs/dashboard/USER-GUIDE.md")

        readme_imgs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme_text)
        self.assertGreaterEqual(len(readme_imgs), 12)
        resolved_readme = set()
        for target in readme_imgs:
            full = os.path.normpath(os.path.join(H.REPO_ROOT, target))
            self.assertEqual(os.path.dirname(full), img_root, f"Image not under docs/images: {target}")
            self.assertTrue(os.path.isfile(full), f"Missing README image: {target}")
            self.assertLess(os.path.getsize(full), 400 * 1024, f"Image >= 400 KB: {target}")
            resolved_readme.add(os.path.basename(full))

        ug_dir = os.path.join(H.REPO_ROOT, "docs", "dashboard")
        ug_imgs = re.findall(r"\[[^\]]*\]\((\.\./images/[^)]+)\)", ug_text)
        self.assertGreaterEqual(len(ug_imgs), 10)
        for target in ug_imgs:
            full = os.path.normpath(os.path.join(ug_dir, target))
            self.assertTrue(os.path.isfile(full), f"Missing USER-GUIDE image link: {target}")

        disk_pngs = {f for f in os.listdir(img_root) if f.lower().endswith(".png")}
        self.assertEqual(disk_pngs, resolved_readme)
        expected = {spec["filename"] for spec in make_screenshots.SCREENSHOT_INDEX}
        self.assertEqual(disk_pngs, expected)

    def test_token_section_rules_and_no_percentage_claims(self):
        readme = _read_doc("README.md")
        self.assertIsNone(SAVINGS_PCT_RE.search(readme), "README must not contain percentage-of-savings claims")
        self.assertIn(
            "Measured 0.10/0.11 result: pending - an identical A/B run on the same task and base commit will be reported here; no estimate is given.",
            readme,
        )
        for needle in ("79", "36,626", "6,679", "7,934,329", "120,001", "119"):
            self.assertIn(needle, readme)

        # Ensure Token section itself contains zero '%' signs
        m = re.search(r"## Token Accounting, 0\.9\.0 Baseline & 0\.10 Mechanisms\n(.*?)\n## ", readme, re.S)
        self.assertIsNotNone(m)
        self.assertNotIn("%", m.group(1))

    def test_mermaid_block_present_and_closed(self):
        readme = _read_doc("README.md")
        blocks = re.findall(r"```mermaid\n(.*?)```", readme, re.S)
        self.assertEqual(len(blocks), 1)
        diagram = blocks[0]
        for token in ("Claude", "PreToolUse", "dispatch_agy", "agy-guard.exe", "PostToolUse", "telemetry"):
            self.assertIn(token, diagram)

    def test_no_personal_data_in_docs_or_screenshot_tool(self):
        user = getpass.getuser()
        personal = user if (user and len(user) > 2 and user.lower() not in ("runneradmin", "test", "user")) else None
        for rel in ("README.md", "CHANGELOG.md", "docs/dashboard/USER-GUIDE.md", "tools/docs/make_screenshots.py"):
            text = _read_doc(rel)
            if personal:
                self.assertNotIn(personal.lower(), text.lower(), f"OS username leaked in {rel}")
            for m in WIN_USER_PATH_RE.finditer(text):
                self.assertIn(m.group(1), ALLOWED_WIN_USERS, f"Disallowed Windows user path in {rel}: {m.group(0)}")
            for m in UNIX_HOME_RE.finditer(text):
                self.assertIn(m.group(1), {"<user>", "<name>"}, f"Disallowed Unix home path in {rel}: {m.group(0)}")
            for m in EMAIL_RE.finditer(text):
                self.fail(f"Unexpected email in {rel}: {m.group(0)}")

    def test_screenshot_tool_stdlib_and_refuses_real_data_dir(self):
        stdlib = sys.stdlib_module_names
        src_path = os.path.join(H.REPO_ROOT, "tools", "docs", "make_screenshots.py")
        tree = ast.parse(open(src_path, "r", encoding="utf-8").read())
        local_ok = {"telemetry"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    self.assertIn(top, stdlib | local_ok, f"Non-stdlib import in make_screenshots.py: {top}")
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                if top:
                    self.assertIn(top, stdlib | local_ok, f"Non-stdlib from-import in make_screenshots.py: {top}")

        real_db_dir = os.path.dirname(tel_schema.resolve_db_path())
        with self.assertRaises(RuntimeError):
            make_screenshots.assert_safe_demo_target(real_db_dir)
        with self.assertRaises(RuntimeError):
            make_screenshots.assert_safe_demo_target(os.path.join(os.path.expanduser("~"), ".claude"))
        with self.assertRaises(RuntimeError):
            make_screenshots.assert_safe_demo_target(os.path.join(os.path.expanduser("~"), ".gemini"))


if __name__ == "__main__":
    unittest.main()
