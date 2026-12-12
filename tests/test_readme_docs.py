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

    def test_aud_doc_01_mobile_css_and_no_overflow_at_390px(self):
        import shutil
        import struct
        import tempfile
        import threading

        css_text = _read_doc("plugins/antigravity-dev/tools/telemetry/static/style.css")
        self.assertIn("minmax(0, 1fr)", css_text)
        self.assertIn("min-width: 0;", css_text)

        mob_png = os.path.join(H.REPO_ROOT, "docs", "images", "overview-mobile.png")
        with open(mob_png, "rb") as fh:
            hdr = fh.read(24)
        w, h = struct.unpack(">II", hdr[16:24])
        self.assertEqual((w, h), (390, 844))

        try:
            browser_exe = make_screenshots.find_headless_browser()
        except FileNotFoundError:
            self.skipTest("No headless Chrome/Edge browser available for live 390px overflow check")

        from telemetry import server as tel_server
        tmp_root = tempfile.mkdtemp(prefix="agydash-mob-test-")
        ud_dir = tempfile.mkdtemp(prefix="agydash-mob-ud-")
        srv = None
        try:
            empty_dir = os.path.join(tmp_root, "empty")
            os.makedirs(empty_dir, exist_ok=True)
            db_path = os.path.join(tmp_root, "demo.db")
            make_screenshots.populate_synthetic_db(db_path)
            cfg = tel_server.DashboardConfig(
                db_path=db_path, data_dir=empty_dir, transcript_roots=[], projects=[],
                runs_dir=empty_dir, guard_runs_dir=empty_dir, evidence_dir=empty_dir,
                host="127.0.0.1", port=0, idle_timeout_s=60.0,
            )
            srv = tel_server.create_dashboard_server(cfg, run_ingest=False)
            thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            thread.start()
            out_png = os.path.join(tmp_root, "probe-mobile.png")
            dims = make_screenshots._capture_cdp(
                browser_exe,
                srv.launch_url + "#overview",
                out_png,
                {"filename": "probe-mobile.png", "route": "#overview", "theme": "light", "width": 390, "height": 844},
                ud_dir,
            )
            self.assertEqual(dims["iw"], 390)
            self.assertLessEqual(dims["sw"], 390)
            self.assertLessEqual(dims["bw"], 390)
        finally:
            if srv is not None:
                srv.stop()
            shutil.rmtree(ud_dir, ignore_errors=True)
            shutil.rmtree(tmp_root, ignore_errors=True)

    def test_aud_doc_02_models_chart_full_labels_and_legend(self):
        charts_js = _read_doc("plugins/antigravity-dev/tools/telemetry/static/charts.js")
        self.assertIn("cat.fullLabel || cat.label", charts_js)
        self.assertIn("chart-legend", charts_js)
        self.assertIn("svgEl(\"title\"", charts_js)
        self.assertNotIn("maxChars = rotateLabels ? 16", charts_js)

    def test_aud_doc_03_readme_plain_language_get_started_and_wording(self):
        readme = _read_doc("README.md")
        pos_what = readme.find("## What It Does for You")
        pos_start = readme.find("## Get Started")
        pos_prob = readme.find("## What Problems It Solves")
        self.assertGreater(pos_what, 0)
        self.assertGreater(pos_start, pos_what)
        self.assertGreater(pos_prob, pos_start)

        what_block = readme[pos_what:pos_start]
        bullets = [ln for ln in what_block.splitlines() if ln.strip().startswith("- ")]
        self.assertGreaterEqual(len(bullets), 5)
        self.assertLessEqual(len(bullets), 8)

        start_block = readme[pos_start:pos_prob]
        for step_prefix in ("1. ", "2. ", "3. "):
            self.assertIn(step_prefix, start_block)

        for needle in (
            "max(0, before - after)",
            "replenished",
            "net change",
            "replenished_during_dispatch",
            "may include other usage",
            "final_verified",
            "supervisor_intermediate",
            "developer_reported",
            "No final verified test result recorded",
        ):
            self.assertIn(needle, readme)


if __name__ == "__main__":
    unittest.main()
