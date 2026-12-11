"""Deterministic code, diff, complexity, duplication, and audit-proxy metrics for R2."""

import ast
import os
import re
import subprocess
import sys
from collections import Counter

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
AGYCTL = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools", "agyctl.py")

SKIP_DIRS = {".git", ".agent-runs", ".mock-agy", "__pycache__", "bin", "obj", "node_modules"}
CODE_EXTS = {".py", ".ts", ".cs"}

REMOVED_VALIDATION_RE = re.compile(
    r"\b(?:throw|raise|catch|except|ArgumentException|ArgumentNullException|ValueError|validate|assert)\b"
)
BRANCH_CS_TS_RE = re.compile(
    r"\b(?:else\s+if|if|for|foreach|while|case|catch)\b|&&|\|\||\?:"
)
TEST_DEF_PY_RE = re.compile(r"^\s*(?:async\s+)?def\s+test_")
TEST_DEF_TS_RE = re.compile(r"\b(?:test|it)\s*\(")
TEST_DEF_CS_RE = re.compile(r"\bCheck\s*\(")


def _iter_code_files(proj_dir):
    out = []
    for root, dirs, files in os.walk(proj_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1].lower()
            if ext in CODE_EXTS:
                out.append(os.path.join(root, fn))
    return out


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def compute_diff_stats(proj_dir, base_ref="HEAD"):
    """Return files_changed, lines_added, lines_removed against base_ref (plus untracked)."""
    p = subprocess.run(
        ["git", "-C", proj_dir, "diff", "--numstat", base_ref, "--"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    files_changed = 0
    added = 0
    removed = 0
    for line in p.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            files_changed += 1
            if parts[0].isdigit():
                added += int(parts[0])
            if parts[1].isdigit():
                removed += int(parts[1])

    st = subprocess.run(
        ["git", "-C", proj_dir, "status", "--porcelain", "-uall"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    for line in st.stdout.splitlines():
        if line.startswith("?? "):
            rel = line[3:].strip().strip('"')
            if any(rel.startswith(s + "/") or rel == s for s in SKIP_DIRS):
                continue
            full = os.path.join(proj_dir, rel)
            if os.path.isfile(full):
                files_changed += 1
                added += len(_read(full).splitlines())

    return {"files_changed": files_changed, "lines_added": added, "lines_removed": removed}


def compute_duplication(proj_dir, window=4):
    """Count duplicated normalized non-empty N-line windows across project code files."""
    counts = Counter()
    for path in _iter_code_files(proj_dir):
        lines = []
        for raw in _read(path).splitlines():
            norm = re.sub(r"\s+", " ", raw.strip())
            if norm:
                lines.append(norm)
        if len(lines) < window:
            continue
        for i in range(len(lines) - window + 1):
            counts[tuple(lines[i : i + window])] += 1

    duplicate_windows = sum(1 for c in counts.values() if c > 1)
    duplicate_occurrences = sum(c - 1 for c in counts.values() if c > 1)
    return {
        "duplicate_windows": duplicate_windows,
        "duplicate_occurrences": duplicate_occurrences,
    }


def _python_ast_branches(src):
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return 0
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)):
            count += 1
        elif isinstance(node, ast.BoolOp):
            count += max(0, len(node.values) - 1)
        elif hasattr(ast, "Match") and isinstance(node, ast.Match):
            count += len(node.cases)
    return count


def compute_complexity(proj_dir, language):
    """Compute branch complexity across project code files."""
    total = 0
    for path in _iter_code_files(proj_dir):
        src = _read(path)
        if language == "python" and path.endswith(".py"):
            total += _python_ast_branches(src)
        elif language in ("typescript", "csharp"):
            total += len(BRANCH_CS_TS_RE.findall(src))
    return total


def compute_removed_validation_lines(proj_dir, base_ref="HEAD"):
    """Count removed lines matching validation/error-handling keywords."""
    p = subprocess.run(
        ["git", "-C", proj_dir, "diff", "-U0", base_ref, "--"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    count = 0
    for line in p.stdout.splitlines():
        if line.startswith("-") and not line.startswith("---"):
            if REMOVED_VALIDATION_RE.search(line[1:]):
                count += 1
    return count


def compute_tests_delta(proj_dir, language, base_ref="HEAD"):
    """Count test cases added and removed in test directories."""
    pat = TEST_DEF_PY_RE if language == "python" else (TEST_DEF_TS_RE if language == "typescript" else TEST_DEF_CS_RE)
    test_dir = "Tests" if language == "csharp" else "tests"
    p = subprocess.run(
        ["git", "-C", proj_dir, "diff", "-U0", base_ref, "--", test_dir],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    added = 0
    removed = 0
    for line in p.stdout.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            if pat.search(line[1:]):
                added += 1
        elif line.startswith("-") and not line.startswith("---"):
            if pat.search(line[1:]):
                removed += 1

    st = subprocess.run(
        ["git", "-C", proj_dir, "status", "--porcelain", "-uall", "--", test_dir],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    for line in st.stdout.splitlines():
        if line.startswith("?? "):
            rel = line[3:].strip().strip('"')
            txt = _read(os.path.join(proj_dir, rel))
            for ln in txt.splitlines():
                if pat.search(ln):
                    added += 1
    return {"tests_added": added, "tests_removed": removed}


def compute_audit_input_proxy(proj_dir, base_ref="HEAD", env=None):
    """Measure bytes of agyctl audit-pack + agyctl graph context, and Claude token proxy (bytes/4)."""
    run_env = dict(env or os.environ)
    ctl = [sys.executable, "-B", AGYCTL]
    p_audit = subprocess.run(
        ctl + ["audit-pack", proj_dir, "--since", base_ref],
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        check=False,
    )
    p_graph = subprocess.run(
        ctl + ["graph", "context", proj_dir],
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        check=False,
    )
    audit_bytes = len((p_audit.stdout or "").encode("utf-8"))
    graph_bytes = len((p_graph.stdout or "").encode("utf-8"))
    total_bytes = audit_bytes + graph_bytes
    return {
        "audit_pack_bytes": audit_bytes,
        "graph_context_bytes": graph_bytes,
        "total_bytes": total_bytes,
        "claude_token_proxy": round(total_bytes / 4.0, 2),
        "is_proxy": True,
    }


_HOME_PATH_RE = re.compile(
    r"(?i)(?:[a-z]:[/\\]+users[/\\]+[^/\\\"\'\s]+|/(?:home|users)/[^/\"\'\s]+)"
)


def redact_home_paths(obj):
    """Recursively redact user-home paths in strings, lists, and dicts to <home>."""
    if isinstance(obj, str):
        home = os.path.expanduser("~")
        out = obj
        if home and home != "~":
            for variant in (home, home.replace("\\", "/"), home.replace("/", "\\")):
                if variant:
                    out = re.sub(re.escape(variant), "<home>", out, flags=re.IGNORECASE)
        return _HOME_PATH_RE.sub("<home>", out)
    if isinstance(obj, list):
        return [redact_home_paths(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_home_paths(v) for v in obj)
    if isinstance(obj, dict):
        return {redact_home_paths(k): redact_home_paths(v) for k, v in obj.items()}
    return obj


def collect_all_metrics(proj_dir, language, base_ref="HEAD", env=None):
    return redact_home_paths({
        "diff": compute_diff_stats(proj_dir, base_ref=base_ref),
        "duplication": compute_duplication(proj_dir),
        "complexity_branches": compute_complexity(proj_dir, language),
        "removed_validation_lines": compute_removed_validation_lines(proj_dir, base_ref=base_ref),
        "tests_delta": compute_tests_delta(proj_dir, language, base_ref=base_ref),
        "supervisor_audit_proxy": compute_audit_input_proxy(proj_dir, base_ref=base_ref, env=env),
    })
