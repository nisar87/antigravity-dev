"""SIMULATED (static checks, no agy, no Claude): the distributable plugin is clean and well formed."""

import ast
import getpass
import glob
import json
import os
import re
import subprocess
import sys
import unittest

import helpers as H

TEXT_EXT = (".py", ".md", ".json", ".cs", ".cmd", ".txt", ".wsb", ".ps1")


class SimulatedDistributionTests(unittest.TestCase):
    """SIMULATED: static checks over plugins/ and the manifests."""

    def plugin_files(self):
        out = subprocess.check_output(
            ["git", "ls-files", "--", "plugins/antigravity-dev"],
            cwd=H.REPO_ROOT, text=True, encoding="utf-8"
        )
        for line in out.splitlines():
            rel = line.strip()
            if not rel or "__pycache__" in rel.split("/") or "__pycache__" in rel.split("\\"):
                continue
            p = os.path.join(H.REPO_ROOT, rel)
            if os.path.isfile(p):
                yield p

    def test_no_personal_paths_or_user_names(self):
        user = getpass.getuser()
        needles = ["Nisar", "C:\\Users\\", "C:/Users/", "C:\\\\Users\\\\"]
        if user and len(user) > 2:
            needles.append(user)
        bad = []
        for p in self.plugin_files():
            with open(p, "rb") as fh:
                raw = fh.read()
            if p.lower().endswith(".exe"):
                text = raw.decode("utf-16-le", "ignore") + raw[1:].decode("utf-16-le", "ignore") + raw.decode("latin-1")
            else:
                text = raw.decode("utf-8", "replace")
            text = text.replace("https://github.com/nisar87/antigravity-dev", "")
            for n in needles:
                if n.lower() in text.lower():
                    bad.append((os.path.relpath(p, H.REPO_ROOT), n))
        self.assertEqual(bad, [])

    def test_manifests(self):
        m = json.load(open(os.path.join(H.REPO_ROOT, ".claude-plugin", "marketplace.json"), encoding="utf-8"))
        self.assertEqual(m["name"], "antigravity-dev")
        self.assertEqual(m["allowCrossMarketplaceDependenciesOn"], ["agent-delegation-mcp"])
        self.assertEqual(m["plugins"][0]["source"], "./plugins/antigravity-dev")
        pj = json.load(open(os.path.join(H.PLUGIN_ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
        self.assertEqual(pj["name"], "antigravity-dev")
        self.assertEqual(pj["dependencies"], ["agent-delegation@agent-delegation-mcp"])
        self.assertEqual(pj["version"], m["plugins"][0]["version"])
        hooks = json.load(open(os.path.join(H.PLUGIN_ROOT, "hooks", "hooks.json"), encoding="utf-8"))
        ss_list = hooks["hooks"]["SessionStart"]
        self.assertEqual(ss_list[0]["matcher"], "startup|resume")
        self.assertIn("hook-session-start", ss_list[0]["hooks"][0]["command"])
        self.assertTrue(ss_list[0]["hooks"][0]["command"].endswith("|| exit 0"))
        self.assertEqual(ss_list[1]["matcher"], "compact")
        self.assertIn("hook-pre-compact", ss_list[1]["hooks"][0]["command"])
        self.assertTrue(ss_list[1]["hooks"][0]["command"].endswith("|| exit 0"))
        pc_list = hooks["hooks"]["PreCompact"]
        self.assertIn("hook-pre-compact", pc_list[0]["hooks"][0]["command"])
        self.assertTrue(pc_list[0]["hooks"][0]["command"].endswith("|| exit 0"))

    def frontmatter(self):
        text = open(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "SKILL.md"), encoding="utf-8").read()
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        self.assertIsNotNone(m)
        return m.group(1), m.group(2)

    def test_skill_frontmatter_and_allowed_tools(self):
        fm, body = self.frontmatter()
        self.assertIn("disable-model-invocation: true", fm)
        self.assertIn("argument-hint:", fm)
        tools_line = [l for l in fm.splitlines() if l.startswith("allowed-tools:")][0]
        tools = tools_line.split(":", 1)[1].strip()
        allowed = {"Read", "Grep", "Glob", "AskUserQuestion", "Bash(python *agyctl.py*)", "PowerShell(python *agyctl.py*)",
                   "Bash(git status*)", "Bash(git diff*)", "Bash(git log*)", "Bash(git show*)",
                   "Bash(git rev-parse*)", "Bash(git ls-files*)"}
        for t in ("dispatch_agy", "check_run", "cancel_run", "list_runs", "quota_status", "delegation_status"):
            allowed.add("mcp__plugin_agent-delegation_agy-wrapper__" + t)
        items = set(re.findall(r"(?:Bash|PowerShell)\([^)]*\)|[A-Za-z_][\w\-]*", tools))
        self.assertTrue(items, tools)
        self.assertEqual(items - allowed, set(), "allowed-tools must stay within the approved list")
        for forbidden in ("Edit", "Write", "NotebookEdit", "codex", "opencode"):
            self.assertNotIn(forbidden, tools)

    def test_skill_is_short_and_references_exist(self):
        skill_path = os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "SKILL.md")
        full_text = open(skill_path, encoding="utf-8").read()
        self.assertLessEqual(len(full_text.splitlines()), 80, "SKILL.md must be <= 80 lines")
        fm, body = self.frontmatter()
        self.assertLess(len(body.splitlines()), 120, "keep SKILL.md short; detail goes to references/")
        refs = re.findall(r"references/([\w\-]+\.md)", body)
        self.assertTrue(refs)
        for r in set(refs):
            self.assertTrue(os.path.isfile(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "references", r)), r)
        for rule in ("force=True", "security-check", "quota-gate", "verify", "never"):
            self.assertIn(rule, body)

    def test_uninstall_skill_present_and_valid(self):
        upath = os.path.join(H.PLUGIN_ROOT, "skills", "uninstall", "SKILL.md")
        self.assertTrue(os.path.isfile(upath), upath)
        utext = open(upath, encoding="utf-8").read()
        self.assertIn("disable-model-invocation: true", utext)
        self.assertIn("Bash(python *agyctl.py*)", utext)
        self.assertIn("PowerShell(python *agyctl.py*)", utext)
        self.assertIn("Bash tool", utext)
        for cmd in (
            "agyctl.py",
            "claude plugin uninstall antigravity-dev@antigravity-dev",
            "claude plugin prune -y",
            "claude plugin marketplace remove agent-delegation-mcp",
        ):
            self.assertIn(cmd, utext)

    def test_iteration18_skill_and_doc_wording(self):
        skill = open(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "SKILL.md"), encoding="utf-8").read()
        loop = open(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "references", "loop.md"),
                    encoding="utf-8").read()
        ug = open(os.path.join(H.REPO_ROOT, "docs", "USER-GUIDE.md"), encoding="utf-8").read()
        readme = open(os.path.join(H.REPO_ROOT, "README.md"), encoding="utf-8").read()
        # P-2: restart path
        for txt in (skill, ug, readme):
            self.assertIn("/antigravity-dev:antigravity-dev resume", txt)
            self.assertNotIn("claude --continue", txt)
        # P-3: quoting rule & argument-hint
        self.assertIn(r'[\"project path\"]', skill)
        self.assertIn("double quotes", readme)
        self.assertIn("double quotes", ug)
        # P-6: explicit model on every dispatch_agy + fallback documented
        self.assertIn("explicitly on every `dispatch_agy`", loop)
        self.assertIn("AGY_MCP_MODEL=gemini-4-hydrogen-medium", ug)
        # P-8: known limitations
        self.assertIn("mcp__plugin_agent-delegation_codex-wrapper", ug)
        self.assertIn("mcp__plugin_agent-delegation_opencode-wrapper", readme)

    def test_skill_token_and_quota_rules(self):
        skill = open(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "SKILL.md"), encoding="utf-8").read()
        loop = open(os.path.join(H.PLUGIN_ROOT, "skills", "antigravity-dev", "references", "loop.md"),
                    encoding="utf-8").read()
        combined = skill + "\n" + loop
        for needle in (
            "audit-pack",
            "graph context",
            ">50%",
            "usage-snapshot",
            "outcome",
            "not reasoning",
            "models --select",
            "DECISIONS.md",
            "never re-derive",
        ):
            self.assertIn(needle, combined, "missing token/quota rule: " + needle)

    def test_docs_present_and_user_guide_bounded(self):
        for rel in ("README.md", "docs/USER-GUIDE.md", "docs/SECURITY.md", "docs/RECOVERY.md",
                    "docs/INTEGRATION-TESTS-PENDING.md", "docs/development/audit-log.md"):
            self.assertTrue(os.path.isfile(os.path.join(H.REPO_ROOT, rel)), rel)
        ug = open(os.path.join(H.REPO_ROOT, "docs", "USER-GUIDE.md"), encoding="utf-8").read()
        self.assertLessEqual(len(ug.splitlines()), 120, "USER-GUIDE.md must be <= 120 lines")

    def test_python_is_stdlib_only(self):
        stdlib = sys.stdlib_module_names
        for p in glob.glob(os.path.join(H.PLUGIN_ROOT, "tools", "*.py")):
            tree = ast.parse(open(p, encoding="utf-8").read())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [(node.module or "").split(".")[0]]
                for n in names:
                    self.assertIn(n, stdlib, "{} imports {}".format(os.path.basename(p), n))

    def test_every_test_class_is_labelled(self):
        for p in glob.glob(os.path.join(H.REPO_ROOT, "tests", "test_*.py")):
            tree = ast.parse(open(p, encoding="utf-8").read())
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    doc = ast.get_docstring(node) or ""
                    self.assertTrue(doc.startswith(("SIMULATED", "REAL")), "{}::{}".format(p, node.name))

    def test_guard_source_matches_build(self):
        src = open(os.path.join(H.PLUGIN_ROOT, "guard", "AgyGuard.cs"), encoding="utf-8").read()
        for marker in ("AgyGuard-", "AgyGuardParallel", "AGY_GUARD_TARGET_PREFIX", "AGY_GUARD_MAX_PARALLEL"):
            self.assertIn(marker, src)
        exe = open(H.GUARD, "rb").read()
        for marker in ("AgyGuardParallel", "AGY_GUARD_TARGET_PREFIX"):
            self.assertTrue(marker.encode("utf-16-le") in exe, "agy-guard.exe is stale; run guard/build.cmd")

    def test_requirements_tracker_status_and_summary(self):
        import re
        valid = ("VERIFIED-REAL", "VERIFIED-SIMULATED", "OPEN", "REJECTED-WITH-EVIDENCE")
        text = open(os.path.join(H.REPO_ROOT, "docs", "REQUIREMENTS.md"), encoding="utf-8").read()
        counts = {k: 0 for k in valid}
        for line in text.splitlines():
            m = re.match(r"^\|\s*((?:R|CI)-\d+)\s*\|\s*.*?\s*\|\s*(.*?)\s*\|\s*.*?\s*\|\s*.*?\s*\|$", line)
            if not m:
                continue
            rid, status = m.groups()
            matched = [k for k in valid if status.startswith(k)]
            self.assertTrue(matched, f"{rid} invalid status: {status}")
            counts[matched[0]] += 1
        for k, v in counts.items():
            self.assertRegex(text, rf"\|\s*{re.escape(k)}\s*\|\s*{v}\s*\|")
        self.assertRegex(text, rf"\|\s*\*\*Total\*\*\s*\|\s*\*\*{sum(counts.values())}\*\*\s*\|")


if __name__ == "__main__":
    unittest.main()
