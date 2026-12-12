"""Deterministic model analytics, task classification, full-cycle cost, and adaptive advice (stdlib only)."""

import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

from .redact import redact_text
from .report import project_display_map

MIN_SAMPLE_SIZE = 3
MIN_VERIFIED_FOR_DOWNGRADE = 5

_SAFE_GIT_FLAGS = (
    "-c", "core.fsmonitor=",
    "-c", "core.hooksPath=NUL",
    "-c", "core.pager=cat",
    "-c", "diff.external=",
    "-c", "core.attributesFile=NUL",
)
_DANGEROUS_GIT_KEYS = (
    "fsmonitor",
    "hookspath",
    "pager",
    "external",
    "textconv",
    "alias",
    "include",
    "sshcommand",
    "askpass",
    "editor",
)
COMMIT_SHA_RE = re.compile(r"\A[0-9a-f]{7,40}\Z")
COMMIT_RANGE_RE = re.compile(r"\A[0-9a-f]{7,40}(?:\.\.[0-9a-f]{7,40})?\Z")

_EXT_TO_LANG = {
    ".py": "python",
    ".pyw": "python",
    ".ps1": "powershell",
    ".psm1": "powershell",
    ".psd1": "powershell",
    ".cs": "csharp",
    ".csx": "csharp",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "cpp",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".h": "cpp",
    ".hpp": "cpp",
    ".sql": "sql",
    ".md": "markdown",
    ".json": "config",
    ".yaml": "config",
    ".yml": "config",
    ".toml": "config",
    ".html": "web",
    ".htm": "web",
    ".css": "web",
    ".sh": "shell",
    ".cmd": "shell",
    ".bat": "shell",
}

_HIGH_RISK_PATH_HINTS = (
    "install",
    "guard",
    "hook",
    "security",
    "concurren",
    "mutex",
    "semaphore",
    "lock",
    "auth",
    "secret",
    "credential",
    "acl",
    "permission",
)

_CODE_EXTS = (
    ".py", ".ps1", ".cs", ".ts", ".tsx", ".js", ".jsx",
    ".go", ".rs", ".java", ".kt", ".kts", ".cmd", ".sh", ".json",
)

_SECURITY_CATEGORIES = frozenset({
    "security", "auth", "guard", "installer", "hooks", "acl", "permissions", "secrets",
})

_DEFAULT_POLICY = {
    "schema_version": 1,
    "policy_version": "2026-12-11.1",
    "status": "proposed",
    "approved_utc": None,
    "approved_by": None,
    "min_sample_size": MIN_SAMPLE_SIZE,
    "min_verified_successes_for_downgrade": MIN_VERIFIED_FOR_DOWNGRADE,
    "security_categories": sorted(_SECURITY_CATEGORIES),
    "tier_ladder": [
        "gemini-4-hydrogen-low",
        "gemini-4-hydrogen-medium",
        "gemini-4-hydrogen-high",
        "gemini-4-hydrogen-xhigh",
    ],
    "rules": [
        {"task_category": "docs", "risk_class": "low", "target_model": "gemini-4-hydrogen-low"},
        {"task_category": "testing", "risk_class": "low", "target_model": "gemini-4-hydrogen-low"},
        {"task_category": "general", "risk_class": "low", "target_model": "gemini-4-hydrogen-low"},
        {"task_category": "feature", "risk_class": "medium", "target_model": "gemini-4-hydrogen-medium"},
        {"task_category": "bugfix", "risk_class": "medium", "target_model": "gemini-4-hydrogen-medium"},
        {"task_category": "refactor", "risk_class": "medium", "target_model": "gemini-4-hydrogen-medium"},
        {"task_category": "security", "risk_class": "high", "target_model": "gemini-4-hydrogen-high"},
        {"task_category": "*", "risk_class": "high", "target_model": "gemini-4-hydrogen-high"},
        {"task_category": "*", "risk_class": "medium", "target_model": "gemini-4-hydrogen-medium"},
        {"task_category": "*", "risk_class": "low", "target_model": "gemini-4-hydrogen-low"},
    ],
}


def default_policy_path():
    """Return default path to docs/dashboard/model-policy.json if present in repo."""
    here = os.path.abspath(os.path.dirname(__file__))
    # plugins/antigravity-dev/tools/telemetry -> repo root is 4 levels up
    repo_root = os.path.abspath(os.path.join(here, "..", "..", "..", ".."))
    return os.path.join(repo_root, "docs", "dashboard", "model-policy.json")


def load_model_policy(policy_path=None):
    """Load versioned model policy table without modifying anything."""
    cand = policy_path or default_policy_path()
    if cand and os.path.isfile(cand):
        try:
            with open(cand, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("rules"), list):
                merged = dict(_DEFAULT_POLICY)
                merged.update(data)
                merged["policy_path"] = redact_text(os.path.abspath(cand))
                return merged
        except (OSError, ValueError):
            pass
    fallback = dict(_DEFAULT_POLICY)
    fallback["policy_path"] = "builtin-default"
    return fallback


def _is_workflow_meta_path(path_str):
    norm = str(path_str or "").replace("\\", "/").lstrip("./").lower()
    return norm.startswith(".agent-runs/") or norm.startswith(".mock-agy/")


def _is_test_path(path_str):
    norm = str(path_str or "").replace("\\", "/").lower()
    base = norm.rsplit("/", 1)[-1]
    return (
        "/tests/" in ("/" + norm)
        or "/test/" in ("/" + norm)
        or base.startswith("test_")
        or "_test." in base
        or ".test." in base
        or ".spec." in base
    )


def is_valid_commit_sha(value):
    """Return True iff value matches ^[0-9a-f]{7,40}$."""
    return isinstance(value, str) and bool(COMMIT_SHA_RE.match(value))


def is_valid_commit_range(value):
    """Return True iff value matches ^[0-9a-f]{7,40}(\\.\\.[0-9a-f]{7,40})?$."""
    return isinstance(value, str) and bool(COMMIT_RANGE_RE.match(value))


def _git_config_problems(repo_path):
    """Inspect <repo>/.git/config for dangerous keys without invoking git."""
    dot_git = os.path.join(repo_path, ".git")
    if os.path.isfile(dot_git):
        return ["worktree/gitfile .git (config not inspected)"]
    cfgp = os.path.join(dot_git, "config")
    bad = []
    if os.path.isfile(cfgp):
        try:
            with open(cfgp, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    low = line.strip().lower()
                    if low.startswith(("#", ";")):
                        continue
                    for key in _DANGEROUS_GIT_KEYS:
                        if re.match(r"^\[?\s*" + key + r"\b", low) or re.search(r"\b" + key + r"\s*=", low):
                            bad.append(line.strip()[:120])
                            break
        except OSError as exc:
            bad.append(f"unreadable .git/config: {exc}")
    return bad


def _git_numstat_for_range_checked(repo_path, commit_range=None, head_commit=None, registered_projects=None):
    """Validate range/head_commit, registered repo, and .git/config, then run safe git diff --numstat."""
    if commit_range is not None and commit_range != "":
        if not is_valid_commit_range(commit_range):
            return [], ("invalid_git_range", f"invalid git commit range skipped: {redact_text(str(commit_range)[:80])}")
    if head_commit is not None and head_commit != "":
        if not is_valid_commit_sha(head_commit):
            return [], ("invalid_git_range", f"invalid git head_commit skipped: {redact_text(str(head_commit)[:80])}")

    rng = commit_range if (commit_range is not None and commit_range != "") else None
    if not rng and head_commit:
        rng = f"{head_commit}~1..{head_commit}"
    if not rng:
        return [], None

    if not repo_path:
        return [], None
    if registered_projects is not None:
        reg_set = {os.path.normcase(os.path.abspath(p)) for p in registered_projects if p}
        if os.path.normcase(os.path.abspath(repo_path)) not in reg_set:
            return [], ("unregistered_git_repo", f"skipped git diff in unregistered repo: {redact_text(repo_path)}")

    dot_git = os.path.join(repo_path, ".git")
    if not os.path.exists(dot_git):
        return [], None

    bad_cfg = _git_config_problems(repo_path)
    if bad_cfg:
        return [], ("unsafe_git_config", "unsafe git config: " + "; ".join(bad_cfg[:3]))
    if not os.path.isdir(dot_git):
        return [], ("unsafe_git_config", "unsafe git config: .git is not a directory")

    try:
        cp = subprocess.run(
            [
                "git", "-C", repo_path, *_SAFE_GIT_FLAGS,
                "diff", "--no-ext-diff", "--no-textconv", "--numstat", rng, "--",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return [], None
    if cp.returncode != 0:
        return [], None
    out = []
    for line in cp.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        add_s, del_s, rel = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not rel:
            continue
        added = int(add_s) if add_s.isdigit() else 0
        deleted = int(del_s) if del_s.isdigit() else 0
        out.append((rel.replace("\\", "/"), added + deleted))
    return out, None


def _git_numstat_for_range(repo_path, commit_range=None, head_commit=None, registered_projects=None):
    """Return list of (path, lines_changed) from git diff --numstat when repo/range is valid and safe."""
    items, _err = _git_numstat_for_range_checked(
        repo_path,
        commit_range=commit_range,
        head_commit=head_commit,
        registered_projects=registered_projects,
    )
    return items


def parse_diff_stat_text(text):
    """Parse git diff --stat text into (files_changed, lines_changed, file_paths)."""
    if not text or not isinstance(text, str):
        return None, None, []
    paths = []
    total_lines = 0
    for line in text.splitlines():
        m = re.match(r"^\s*(.+?)\s+\|\s+(\d+|Bin\b.*)\s*$", line)
        if not m:
            continue
        rel = m.group(1).strip().replace("\\", "/")
        if rel:
            paths.append(rel)
        rhs = m.group(2).strip()
        num_m = re.match(r"^(\d+)", rhs)
        if num_m:
            total_lines += int(num_m.group(1))
    m_sum = re.search(r"(\d+)\s+files?\s+changed(?:,\s+(\d+)\s+insertions?\(\+\))?(?:,\s+(\d+)\s+deletions?\(-\))?", text)
    files_cnt = int(m_sum.group(1)) if m_sum else (len(paths) if paths else None)
    if m_sum and (m_sum.group(2) or m_sum.group(3)):
        total_lines = int(m_sum.group(2) or 0) + int(m_sum.group(3) or 0)
    lines_cnt = total_lines if (m_sum or paths) else None
    return files_cnt, lines_cnt, paths


def compute_size_band(files_changed=None, lines_changed=None):
    """Deterministic S / M / L size band from changed file and line counts."""
    if files_changed is None and lines_changed is None:
        return "unavailable"
    f = int(files_changed or 0)
    l = int(lines_changed or 0)
    if f <= 0 and l <= 0:
        return "unavailable"
    if f <= 2 and l <= 80:
        return "S"
    if f <= 6 and l <= 350:
        return "M"
    return "L"


def classify_task(
    repo_path=None,
    commit_range=None,
    head_commit=None,
    evidence_diff_stat=None,
    declared_paths=None,
    declared_risk=None,
    declared_category=None,
    selection_reason=None,
    commits=None,
    registered_projects=None,
):
    """Deterministically classify task language, size band, risk, and category (computed vs declared separate)."""
    git_items, git_skip_error = _git_numstat_for_range_checked(
        repo_path,
        commit_range=commit_range,
        head_commit=head_commit,
        registered_projects=registered_projects,
    )
    ev_files, ev_lines, ev_paths = parse_diff_stat_text(evidence_diff_stat)

    path_weights = {}
    files_changed = None
    lines_changed = None
    class_quality = "unavailable"

    if git_items:
        code_items = [(p, w) for p, w in git_items if not _is_workflow_meta_path(p)]
        use_items = code_items if code_items else git_items
        files_changed = len(use_items)
        lines_changed = sum(w for _, w in use_items)
        for p, w in use_items:
            path_weights[p] = path_weights.get(p, 0) + max(1, w)
        class_quality = "measured"
    elif ev_paths or ev_files is not None:
        code_ev = [p for p in ev_paths if not _is_workflow_meta_path(p)]
        use_ev = code_ev if code_ev else ev_paths
        files_changed = len(use_ev) if use_ev else ev_files
        lines_changed = ev_lines
        for p in use_ev:
            path_weights[p] = path_weights.get(p, 0) + 1
        class_quality = "measured"

    if not path_weights and declared_paths:
        for p in declared_paths:
            np = str(p or "").strip().replace("\\", "/")
            if np:
                path_weights[np] = path_weights.get(np, 0) + 1
        if path_weights:
            files_changed = len(path_weights)
            class_quality = "declared"

    all_paths = sorted(path_weights.keys())

    # Primary language from changed file extensions
    lang_scores = {}
    for p, w in path_weights.items():
        ext = os.path.splitext(p.lower())[1]
        lang = _EXT_TO_LANG.get(ext)
        if lang:
            lang_scores[lang] = lang_scores.get(lang, 0) + w
    if lang_scores:
        # Prefer code languages over markdown/config when present alongside code
        non_meta = {k: v for k, v in lang_scores.items() if k not in ("markdown", "config")}
        pick_from = non_meta if non_meta else lang_scores
        primary_lang = sorted(pick_from.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        lang_quality = class_quality
    else:
        primary_lang = None
        lang_quality = "unavailable"

    # Risk hints from paths
    risk_hints = []
    for p in all_paths:
        low_p = p.lower()
        for hint in _HIGH_RISK_PATH_HINTS:
            if hint in low_p:
                risk_hints.append(redact_text(f"{p} ({hint})"))
                break

    if risk_hints:
        computed_risk = "high"
    elif all_paths:
        if any(p.lower().endswith(_CODE_EXTS) for p in all_paths) or len(all_paths) > 3:
            computed_risk = "medium"
        else:
            computed_risk = "low"
    else:
        computed_risk = None

    # Computed category from paths and commit/reason hints
    reason_low = f"{selection_reason or ''} {' '.join(commits or [])}".lower()
    if risk_hints:
        computed_category = "security"
    elif all_paths and all(_is_test_path(p) for p in all_paths):
        computed_category = "testing"
    elif all_paths and all(p.lower().endswith(".md") or "/docs/" in ("/" + p.lower()) for p in all_paths):
        computed_category = "docs"
    elif re.search(r"\b(fix|bug|hotfix|defect|regression|repair|patch)\b", reason_low):
        computed_category = "bugfix"
    elif re.search(r"\b(refactor|cleanup|simplif|dedup)\b", reason_low):
        computed_category = "refactor"
    elif all_paths:
        computed_category = "feature"
    else:
        computed_category = "general"

    size_band = compute_size_band(files_changed, lines_changed)
    class_source = "computed" if (all_paths or files_changed is not None) else "unavailable"

    return {
        "language": primary_lang,
        "language_quality": lang_quality,
        "size_band": size_band,
        "files_changed": files_changed,
        "lines_changed": lines_changed,
        "computed_risk": computed_risk,
        "risk_hints": risk_hints,
        "declared_risk": declared_risk,
        "computed_category": computed_category,
        "declared_category": declared_category,
        "classification_source": class_source,
        "classification_quality": class_quality,
        "git_skip_error": git_skip_error,
    }


def evaluate_quality_gate(act_row):
    """Evaluate verified quality gate for an activity row (bool, reasons)."""
    reasons = []
    verified_by_claude = int(act_row.get("verified_by_claude") or 0)
    outcome = (act_row.get("verified_outcome") or "").lower()
    if not verified_by_claude and outcome != "verified":
        reasons.append("unverified")
    if int(act_row.get("test_fail") or 0) > 0:
        reasons.append("tests_failed")
    if int(act_row.get("defect_count") or 0) > 0:
        reasons.append("open_or_recorded_defects")
    if int(act_row.get("security_flag") or 0) > 0:
        reasons.append("security_flag")
    if int(act_row.get("disagreement_flag") or 0) > 0:
        reasons.append("guard_wrapper_disagreement")
    return (len(reasons) == 0), reasons


def compute_activity_full_cycle(act_row):
    """Build full-cycle cost & quality breakdown for one normalized activity."""
    passed_gate, gate_reasons = evaluate_quality_gate(act_row)
    dev_tok = act_row.get("dev_tokens")
    sup_tok = act_row.get("supervision_tokens")
    total_tok = (
        int(dev_tok or 0) + int(sup_tok or 0)
        if (dev_tok is not None or sup_tok is not None)
        else None
    )
    return {
        "activity_id": act_row.get("activity_id"),
        "project_id": act_row.get("project_id"),
        "project_name": act_row.get("project_name"),
        "iteration_id": act_row.get("iteration_id"),
        "dispatch_id": act_row.get("dispatch_id"),
        "model": act_row.get("actual_model") or act_row.get("requested_model") or "unknown",
        "requested_model": act_row.get("requested_model"),
        "actual_model": act_row.get("actual_model"),
        "decision_id": act_row.get("decision_id"),
        "selection_decision": act_row.get("selection_decision"),
        "selection_decision_note": None if act_row.get("selection_decision") else "No selection decision recorded (manual choice)",
        "language": act_row.get("language") or "unavailable",
        "language_quality": act_row.get("language_quality") or "unavailable",
        "category": act_row.get("computed_category") or act_row.get("task_category") or "general",
        "declared_category": act_row.get("declared_category"),
        "computed_risk": act_row.get("computed_risk") or "unavailable",
        "declared_risk": act_row.get("declared_risk") or "unavailable",
        "size_band": act_row.get("size_band") or "unavailable",
        "files_changed": act_row.get("files_changed"),
        "lines_changed": act_row.get("lines_changed"),
        "plugin_version": act_row.get("plugin_version") or "unavailable",
        "classification_source": act_row.get("classification_source") or "unavailable",
        "quality_gate_passed": passed_gate,
        "quality_gate_reasons": gate_reasons,
        "verified_outcome": act_row.get("verified_outcome") or "unverified",
        "verified_by_claude": bool(act_row.get("verified_by_claude")),
        "dev_tokens": dev_tok,
        "dev_tokens_quality": act_row.get("dev_tokens_quality") or "unavailable",
        "supervision_tokens": sup_tok,
        "supervision_tokens_quality": act_row.get("supervision_tokens_quality") or "unavailable",
        "supervision_responses": act_row.get("supervision_responses"),
        "supervision_cache_read_tokens": act_row.get("supervision_cache_read_tokens"),
        "total_tokens": total_tok,
        "correction_iterations": int(act_row.get("correction_iterations") or 0),
        "test_pass": act_row.get("test_pass"),
        "test_fail": act_row.get("test_fail"),
        "test_duration_s": act_row.get("test_duration_s"),
        "test_quality": act_row.get("test_quality") or "unavailable",
        "defect_count": int(act_row.get("defect_count") or 0),
        "intervention_count": int(act_row.get("intervention_count") or 0),
        "guard_duration_s": act_row.get("guard_duration_s"),
        "guard_duration_quality": act_row.get("guard_duration_quality") or "unavailable",
        "quota_delta_5h": act_row.get("quota_delta_5h"),
        "quota_delta_weekly": act_row.get("quota_delta_weekly"),
        "quota_attribution": act_row.get("quota_attribution") or "unattributable",
        "quota_quality": act_row.get("quota_quality") or "unavailable",
        "wall_clock_s": act_row.get("wall_clock_s"),
        "brief_utc": act_row.get("brief_utc"),
        "verdict_utc": act_row.get("verdict_utc"),
        "recorded_utc": act_row.get("recorded_utc"),
        "quality": act_row.get("quality") or "unavailable",
    }


def _decode_decision_row(r, prefix=""):
    did_key = f"{prefix}decision_id"
    if did_key not in r.keys() or not r[did_key]:
        return None
    try:
        cands = json.loads(r[f"{prefix}candidates_json"] or "[]")
    except ValueError:
        cands = []
    try:
        qsnap = json.loads(r[f"{prefix}quota_snapshot_json"] or "{}")
    except ValueError:
        qsnap = {}
    return {
        "decision_id": r[did_key],
        "utc": r[f"{prefix}utc"],
        "policy_version": r[f"{prefix}policy_version"],
        "complexity": r[f"{prefix}complexity"],
        "failures": r[f"{prefix}failures"],
        "category": r[f"{prefix}category"],
        "learned_from": r[f"{prefix}learned_from"],
        "start_index": r[f"{prefix}start_index"],
        "selected_model": r[f"{prefix}selected_model"],
        "selected_pool": r[f"{prefix}selected_pool"],
        "selection_reason": r[f"{prefix}selection_reason"],
        "outcome": r[f"{prefix}outcome"],
        "resume_after_utc": r[f"{prefix}resume_after_utc"],
        "candidates": cands,
        "quota_snapshot": qsnap,
    }


def fetch_enriched_activities(conn, project_id=None):
    """Fetch activities joined with dispatch flags, selection decisions, and project display names."""
    disp_names = project_display_map(conn)
    where = "WHERE a.project_id = ?" if project_id is not None else ""
    params = (project_id,) if project_id is not None else ()
    has_md = (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_decisions'").fetchone()
        is not None
    )
    a_cols = {r[1] for r in conn.execute("PRAGMA table_info(activities)").fetchall()}
    d_cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatches)").fetchall()}
    if has_md and "decision_id" in a_cols:
        dec_expr = "COALESCE(a.decision_id, d.decision_id)" if "decision_id" in d_cols else "a.decision_id"
        md_select = (
            f", {dec_expr} AS eff_decision_id, "
            "md.decision_id AS md_decision_id, md.utc AS md_utc, md.policy_version AS md_policy_version, "
            "md.complexity AS md_complexity, md.failures AS md_failures, md.category AS md_category, "
            "md.learned_from AS md_learned_from, md.start_index AS md_start_index, "
            "md.selected_model AS md_selected_model, md.selected_pool AS md_selected_pool, "
            "md.selection_reason AS md_selection_reason, md.outcome AS md_outcome, "
            "md.resume_after_utc AS md_resume_after_utc, md.candidates_json AS md_candidates_json, "
            "md.quota_snapshot_json AS md_quota_snapshot_json"
        )
        md_join = f"LEFT JOIN model_decisions md ON md.decision_id = {dec_expr}"
    else:
        md_select = ""
        md_join = ""
    rows = conn.execute(
        f"""
        SELECT a.*,
               COALESCE(d.security_flag, 0) AS security_flag,
               COALESCE(d.disagreement_flag, 0) AS disagreement_flag,
               COALESCE(d.dispatch_kind, 'dispatch') AS dispatch_kind,
               p.name AS raw_project_name,
               p.primary_language AS project_primary_language
               {md_select}
        FROM activities a
        LEFT JOIN dispatches d ON d.dispatch_id = a.dispatch_id
        LEFT JOIN projects p ON p.project_id = a.project_id
        {md_join}
        {where}
        ORDER BY COALESCE(a.recorded_utc, '') DESC, a.activity_id
        """,
        params,
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        if "eff_decision_id" in item:
            item["decision_id"] = item.pop("eff_decision_id")
        item["selection_decision"] = _decode_decision_row(r, prefix="md_")
        for k in list(item.keys()):
            if k.startswith("md_"):
                item.pop(k, None)
        if item.get("dispatch_id") and item.get("dispatch_kind") == "utility":
            continue
        pid = item.get("project_id")
        item["project_name"] = disp_names.get(pid, item.get("raw_project_name") or pid or "global")
        if not item.get("language") and item.get("project_primary_language"):
            item["language"] = item["project_primary_language"]
            item["language_quality"] = "declared"
        out.append(item)
    return out


def _avg_non_none(vals):
    nums = [float(v) for v in vals if v is not None]
    if not nums:
        return None
    return round(sum(nums) / len(nums), 2)


def compute_model_comparisons(conn, project_id=None, group_by="model", min_sample_size=MIN_SAMPLE_SIZE):
    """Compare slices across model/language/category/project/plugin_version within size bands.

    Quality gate pass rate always ranks before full-cycle cost. Sample sizes < min_sample_size
    are explicitly marked 'insufficient data'.
    """
    valid_dims = ("model", "language", "category", "project", "plugin_version")
    dim = group_by if group_by in valid_dims else "model"

    raw_rows = fetch_enriched_activities(conn, project_id=project_id)
    cycles = [compute_activity_full_cycle(r) for r in raw_rows]

    buckets = {}
    for c in cycles:
        sb = c["size_band"] or "unavailable"
        if dim == "model":
            key_val = c["model"]
        elif dim == "language":
            key_val = c["language"]
        elif dim == "category":
            key_val = c["category"]
        elif dim == "project":
            key_val = c["project_name"]
        else:
            key_val = c["plugin_version"]
        bkey = (key_val, sb, c["model"] if dim != "model" else key_val)
        buckets.setdefault(bkey, []).append(c)

    results = []
    for (dim_val, sb, model_val), items in buckets.items():
        n = len(items)
        insuff = n < int(min_sample_size)
        gate_passes = sum(1 for x in items if x["quality_gate_passed"])
        verified_cnt = sum(1 for x in items if x["verified_by_claude"])
        gate_rate = round(gate_passes / n, 4) if n > 0 else 0.0

        qualities = [x["quality"] for x in items]
        if any(q == "measured" for q in qualities):
            slice_q = "measured"
        elif any(q == "reported" for q in qualities):
            slice_q = "reported"
        elif any(q == "imported" for q in qualities):
            slice_q = "imported"
        elif any(q == "estimated" for q in qualities):
            slice_q = "estimated"
        elif any(q == "declared" for q in qualities):
            slice_q = "declared"
        else:
            slice_q = "unavailable"

        results.append({
            "dimension": dim,
            "dimension_value": dim_val,
            "model": model_val,
            "size_band": sb,
            "sample_size": n,
            "insufficient_data": insuff,
            "data_status": "insufficient data" if insuff else "sufficient",
            "quality_gate_passes": gate_passes,
            "quality_gate_pass_rate": gate_rate,
            "verified_count": verified_cnt,
            "avg_dev_tokens": _avg_non_none([x["dev_tokens"] for x in items]),
            "avg_supervision_tokens": _avg_non_none([x["supervision_tokens"] for x in items]),
            "avg_total_tokens": _avg_non_none([x["total_tokens"] for x in items]),
            "avg_correction_iterations": _avg_non_none([x["correction_iterations"] for x in items]),
            "avg_test_duration_s": _avg_non_none([x["test_duration_s"] for x in items]),
            "avg_interventions": _avg_non_none([x["intervention_count"] for x in items]),
            "avg_guard_duration_s": _avg_non_none([x["guard_duration_s"] for x in items]),
            "avg_wall_clock_s": _avg_non_none([x["wall_clock_s"] for x in items]),
            "quality": slice_q,
        })

    # Rank: quality gate pass rate DESC first, sufficient sample size first, full-cycle token cost ASC
    results.sort(
        key=lambda r: (
            -r["quality_gate_pass_rate"],
            1 if r["insufficient_data"] else 0,
            r["avg_total_tokens"] if r["avg_total_tokens"] is not None else float("inf"),
            r["avg_wall_clock_s"] if r["avg_wall_clock_s"] is not None else float("inf"),
            r["dimension_value"],
            r["size_band"],
        )
    )
    return results


def _policy_approval_note(policy):
    """Return (is_approved, status_text); default/shipped policy is proposed until user-approved."""
    status = str(policy.get("status") or "").strip().lower()
    approved_by = policy.get("approved_by")
    approved_utc = policy.get("approved_utc")
    is_approved = (
        status == "approved"
        and bool(approved_by and str(approved_by).strip())
        and bool(approved_utc and str(approved_utc).strip())
    )
    if is_approved:
        return True, f"approved by {approved_by} at {approved_utc}"
    return False, "proposed policy - not approved by the user"


def _policy_target_model(policy, category, risk_class):
    cat = (category or "general").strip().lower()
    risk = (risk_class or "medium").strip().lower()
    for rule in policy.get("rules") or ():
        if rule.get("task_category") == cat and rule.get("risk_class") == risk:
            return rule.get("target_model")
    for rule in policy.get("rules") or ():
        if rule.get("task_category") == "*" and rule.get("risk_class") == risk:
            return rule.get("target_model")
    return "gemini-4-hydrogen-medium"


def _step_tier(ladder, current_model, delta):
    if current_model not in ladder:
        return current_model
    idx = ladder.index(current_model)
    # Never step automatically into -xhigh unless current is already there
    max_idx = len(ladder) - 2 if (len(ladder) >= 2 and ladder[-1].endswith("-xhigh")) else len(ladder) - 1
    nxt = max(0, min(max_idx, idx + delta))
    return ladder[nxt]


def compute_model_advice(
    conn,
    policy_path=None,
    project_id=None,
    category=None,
    risk_class=None,
    size_band=None,
):
    """Produce SUGGESTIONS ONLY adaptive model-selection advice without changing any config."""
    policy = load_model_policy(policy_path=policy_path)
    min_n = int(policy.get("min_sample_size") or MIN_SAMPLE_SIZE)
    min_downgrade = int(policy.get("min_verified_successes_for_downgrade") or MIN_VERIFIED_FOR_DOWNGRADE)
    sec_cats = set(policy.get("security_categories") or _SECURITY_CATEGORIES)
    ladder = list(policy.get("tier_ladder") or _DEFAULT_POLICY["tier_ladder"])

    raw_rows = fetch_enriched_activities(conn, project_id=project_id)
    cycles = [compute_activity_full_cycle(r) for r in raw_rows]

    slices = {}
    for c in cycles:
        cat = (c["category"] or "general").lower()
        rc = (c["computed_risk"] if c["computed_risk"] != "unavailable" else c["declared_risk"]) or "medium"
        if rc == "unavailable":
            rc = "medium"
        rc = rc.lower()
        sb = c["size_band"] or "unavailable"
        if category and cat != category.strip().lower():
            continue
        if risk_class and rc != risk_class.strip().lower():
            continue
        if size_band and sb != size_band.strip().upper():
            continue
        slices.setdefault((cat, rc, sb), []).append(c)

    if category or risk_class or size_band:
        req_key = (
            (category or "general").strip().lower(),
            (risk_class or "medium").strip().lower(),
            (size_band or "unavailable").strip().upper() if size_band else "unavailable",
        )
        if not slices:
            slices[req_key] = []

    suggestions = []
    for (cat, rc, sb), items in sorted(slices.items()):
        n = len(items)
        insuff = n < min_n
        base_model = _policy_target_model(policy, cat, rc)
        is_security = (rc == "high") or (cat in sec_cats)

        verified_clean = sum(
            1 for x in items
            if x["verified_by_claude"]
            and x["quality_gate_passed"]
            and x["correction_iterations"] == 0
            and int(x["defect_count"] or 0) == 0
            and int(x["test_fail"] or 0) == 0
        )
        has_failed_audit = any(
            (x["verified_outcome"] in ("not_verified", "failed")) or not x["quality_gate_passed"]
            for x in items
        )
        has_corrections = any(x["correction_iterations"] > 0 for x in items)

        reasons = []
        recommended = base_model
        action = "keep"
        never_downgrade_reason = None

        if is_security:
            never_downgrade_reason = "high-risk or security category cannot be downgraded"

        if rc == "high" or has_failed_audit or has_corrections:
            cand = _step_tier(ladder, base_model, +1)
            if rc == "high" and base_model.endswith("-low"):
                cand = _step_tier(ladder, "gemini-4-hydrogen-medium", +1)
            if cand != base_model:
                recommended = cand
                action = "escalate"
            elif has_failed_audit or has_corrections:
                action = "escalate"
            if rc == "high":
                reasons.append("high risk class")
            if has_failed_audit:
                reasons.append("failed audit or quality gate")
            if has_corrections:
                reasons.append("prior correction iterations")
        elif not is_security and verified_clean >= min_downgrade:
            cand = _step_tier(ladder, base_model, -1)
            if cand != base_model:
                recommended = cand
                action = "downgrade_candidate"
                reasons.append(f"{verified_clean} verified clean successes (>= {min_downgrade}) with 0 corrections")
            else:
                action = "keep"
                reasons.append(f"already at lowest tier ({verified_clean} verified clean successes)")
        else:
            if insuff:
                reasons.append(f"insufficient data (n={n} < {min_n})")
            else:
                reasons.append(f"verified clean successes={verified_clean}/{min_downgrade} required for downgrade")
            if is_security:
                reasons.append("security/high-risk downgrade prohibited")

        suggestions.append({
            "task_category": cat,
            "risk_class": rc,
            "size_band": sb,
            "sample_size": n,
            "insufficient_data": insuff,
            "data_status": "insufficient data" if insuff else "sufficient",
            "verified_clean_successes": verified_clean,
            "current_policy_model": base_model,
            "recommended_model": recommended,
            "action": action,
            "never_downgrade_reason": never_downgrade_reason,
            "reasons": reasons,
            "requires_user_approval": True,
            "quality": "measured" if any(x["quality"] == "measured" for x in items) else ("reported" if items else "unavailable"),
        })

    is_approved, approval_note = _policy_approval_note(policy)
    return {
        "ok": True,
        "suggestions_only": True,
        "config_modified": False,
        "policy_version": policy.get("policy_version"),
        "policy_status": policy.get("status") or ("approved" if is_approved else "proposed"),
        "policy_approved": is_approved,
        "policy_approved_by": policy.get("approved_by"),
        "policy_approved_utc": policy.get("approved_utc"),
        "policy_approval_status": approval_note,
        "policy_path": policy.get("policy_path"),
        "min_sample_size": min_n,
        "min_verified_successes_for_downgrade": min_downgrade,
        "advice": suggestions,
    }


def build_models_analytics_payload(conn, project_id=None, policy_path=None):
    """Build full /api/models payload: comparisons, full-cycle tasks, and adaptive policy advice."""
    raw_rows = fetch_enriched_activities(conn, project_id=project_id)
    cycles = [compute_activity_full_cycle(r) for r in raw_rows]
    # Rank tasks with verified quality-gate-passing tasks shown first
    cycles.sort(
        key=lambda x: (
            0 if x["quality_gate_passed"] else 1,
            x["total_tokens"] if x["total_tokens"] is not None else float("inf"),
            x["activity_id"] or "",
        )
    )
    comparisons = {
        dim: compute_model_comparisons(conn, project_id=project_id, group_by=dim)
        for dim in ("model", "language", "category", "project", "plugin_version")
    }
    advice_doc = compute_model_advice(conn, policy_path=policy_path, project_id=project_id)
    policy = load_model_policy(policy_path=policy_path)
    is_approved, approval_note = _policy_approval_note(policy)
    decisions = []
    has_md = (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_decisions'").fetchone()
        is not None
    )
    if has_md:
        if project_id is not None:
            md_rows = conn.execute(
                """
                SELECT md.* FROM model_decisions md
                WHERE EXISTS (
                    SELECT 1 FROM activities a
                    WHERE a.decision_id = md.decision_id AND a.project_id = ?
                )
                OR EXISTS (
                    SELECT 1 FROM dispatches d
                    WHERE d.decision_id = md.decision_id AND d.project_id = ?
                )
                ORDER BY md.utc DESC, md.decision_id DESC
                LIMIT 100
                """,
                (project_id, project_id),
            ).fetchall()
        else:
            md_rows = conn.execute(
                "SELECT * FROM model_decisions ORDER BY utc DESC, decision_id DESC LIMIT 100"
            ).fetchall()
        for r in md_rows:
            dec = _decode_decision_row(r, prefix="")
            if dec is not None:
                decisions.append(dec)
    return {
        "ok": True,
        "project_id": project_id,
        "min_sample_size": MIN_SAMPLE_SIZE,
        "policy": {
            "policy_version": policy.get("policy_version"),
            "status": policy.get("status") or ("approved" if is_approved else "proposed"),
            "approved": is_approved,
            "approved_by": policy.get("approved_by"),
            "approved_utc": policy.get("approved_utc"),
            "approval_status": approval_note,
            "min_verified_successes_for_downgrade": policy.get("min_verified_successes_for_downgrade"),
            "rules": policy.get("rules") or [],
        },
        "comparisons": comparisons,
        "full_cycle_tasks": cycles[:200],
        "advice": advice_doc["advice"],
        "model_decisions": decisions,
        "suggestions_only": True,
    }


def build_quality_payload(conn, project_id=None):
    """Build /api/quality payload: final_verified vs intermediate/developer runs, failures, findings, corrections, interventions, verification."""
    disp_names = project_display_map(conn)
    p_where = "WHERE project_id = ?" if project_id is not None else ""
    p_params = (project_id,) if project_id is not None else ()

    tr_cols = {r[1] for r in conn.execute("PRAGMA table_info(test_runs)").fetchall()}
    has_role = "role" in tr_cols
    role_sel = (
        "t.role, t.recorded_utc, t.verified_ref,"
        if has_role
        else "'supervisor_intermediate' AS role, NULL AS recorded_utc, NULL AS verified_ref,"
    )
    tr_rows = conn.execute(
        f"""
        SELECT t.test_run_id, t.iteration_id, t.project_id, t.command, t.execution_kind,
               t.passed, t.failed, t.errors, t.skipped, t.duration_s, t.exit_code,
               {role_sel} t.quality, i.iter_num
        FROM test_runs t
        LEFT JOIN iterations i ON i.iteration_id = t.iteration_id
        {("WHERE t.project_id = ?" if project_id is not None else "")}
        ORDER BY COALESCE(t.project_id, ''), COALESCE(i.iter_num, 0) ASC, COALESCE(t.recorded_utc, '') ASC, t.test_run_id ASC
        """,
        p_params,
    ).fetchall()
    parts_by_run = {}
    has_parts_tbl = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='test_run_parts'"
    ).fetchone() is not None
    if has_parts_tbl:
        for pr in conn.execute(
            "SELECT part_id, test_run_id, part_index, assembly, passed, failed, errors, skipped, total, duration_s, quality "
            "FROM test_run_parts ORDER BY test_run_id, part_index ASC"
        ).fetchall():
            parts_by_run.setdefault(pr["test_run_id"], []).append({
                "part_id": pr["part_id"],
                "test_run_id": pr["test_run_id"],
                "part_index": int(pr["part_index"]),
                "assembly": pr["assembly"],
                "passed": int(pr["passed"]) if pr["passed"] is not None else None,
                "failed": int(pr["failed"]) if pr["failed"] is not None else None,
                "errors": int(pr["errors"]) if pr["errors"] is not None else None,
                "skipped": int(pr["skipped"]) if pr["skipped"] is not None else None,
                "total": int(pr["total"]) if pr["total"] is not None else None,
                "duration_s": pr["duration_s"],
                "quality": pr["quality"],
            })

    test_runs = []
    by_proj_tr = {}
    by_role = {"final_verified": [], "supervisor_intermediate": [], "developer_reported": []}
    for r in tr_rows:
        pid = r["project_id"]
        pname = disp_names.get(pid, pid or "global")
        p_cnt = int(r["passed"]) if r["passed"] is not None else None
        f_cnt = int(r["failed"]) if r["failed"] is not None else None
        e_cnt = int(r["errors"]) if r["errors"] is not None else None
        s_cnt = int(r["skipped"]) if r["skipped"] is not None else None
        tr_parts = parts_by_run.get(r["test_run_id"], [])
        tot_cnt = (p_cnt + f_cnt + (e_cnt or 0) + (s_cnt or 0)) if (p_cnt is not None and f_cnt is not None) else None
        role_val = r["role"] if r["role"] in ("developer_reported", "supervisor_intermediate", "final_verified") else "supervisor_intermediate"
        item = {
            "test_run_id": r["test_run_id"],
            "project_id": pid,
            "project_name": pname,
            "iteration_id": r["iteration_id"],
            "iter_num": r["iter_num"],
            "command": r["command"],
            "execution_kind": r["execution_kind"],
            "role": role_val,
            "recorded_utc": r["recorded_utc"],
            "verified_ref": r["verified_ref"],
            "passed": p_cnt,
            "failed": f_cnt,
            "errors": e_cnt,
            "skipped": s_cnt,
            "total": tot_cnt,
            "counts_available": p_cnt is not None and f_cnt is not None,
            "duration_s": r["duration_s"],
            "exit_code": r["exit_code"],
            "quality": r["quality"],
            "parts": tr_parts,
        }
        test_runs.append(item)
        by_proj_tr.setdefault(pid, []).append(item)
        by_role[role_val].append(item)

    baseline_final = []
    for pid, items in sorted(by_proj_tr.items(), key=lambda kv: str(kv[0] or "")):
        sup_runs = [x for x in items if x["role"] != "developer_reported"]
        final_runs = [x for x in items if x["role"] == "final_verified"]
        inter_runs = [x for x in items if x["role"] == "supervisor_intermediate"]
        dev_runs = [x for x in items if x["role"] == "developer_reported"]

        latest = sup_runs[-1] if sup_runs else items[-1]
        latest_failed = (latest["failed"] + (latest["errors"] or 0)) if latest["counts_available"] else None
        final = final_runs[-1] if final_runs else None
        base = sup_runs[0] if (final is not None and len(sup_runs) >= 2 and sup_runs[0]["test_run_id"] != final["test_run_id"]) else None
        has_bf = base is not None and final is not None
        final_failed = (final["failed"] + (final["errors"] or 0)) if (final is not None and final["counts_available"]) else None
        base_failed = (base["failed"] + (base["errors"] or 0)) if (base is not None and base["counts_available"]) else None
        delta_passed = (final["passed"] - base["passed"]) if (has_bf and base["counts_available"] and final["counts_available"]) else None
        delta_failed = (final_failed - base_failed) if (has_bf and base_failed is not None and final_failed is not None) else None

        baseline_final.append({
            "project_id": pid,
            "project_name": latest["project_name"],
            "runs_count": len(items),
            "intermediate_runs_count": len(inter_runs),
            "developer_reported_count": len(dev_runs),
            "has_final_verified": final is not None,
            "final_status_label": "final_verified" if final is not None else "No final verified test result recorded",
            "final_test_run_id": final["test_run_id"] if final is not None else None,
            "final_role": final["role"] if final is not None else None,
            "final_recorded_utc": final["recorded_utc"] if final is not None else None,
            "final_verified_ref": final["verified_ref"] if final is not None else None,
            "final_passed": final["passed"] if final is not None else None,
            "final_failed": final_failed,
            "final_skipped": final["skipped"] if final is not None else None,
            "final_total": final["total"] if final is not None else None,
            "final_exit_code": final["exit_code"] if final is not None else None,
            "final_counts_available": final["counts_available"] if final is not None else False,
            "final_parts": final["parts"] if final is not None else [],
            "final_quality": final["quality"] if final is not None else "unavailable",
            "has_baseline_final": has_bf,
            "baseline_passed": base["passed"] if has_bf else None,
            "baseline_failed": base_failed if has_bf else None,
            "baseline_exit_code": base["exit_code"] if has_bf else None,
            "baseline_counts_available": base["counts_available"] if has_bf else False,
            "latest_test_run_id": latest["test_run_id"],
            "latest_role": latest["role"],
            "latest_recorded_utc": latest["recorded_utc"],
            "latest_passed": latest["passed"],
            "latest_failed": latest_failed,
            "latest_skipped": latest["skipped"],
            "latest_total": latest["total"],
            "latest_exit_code": latest["exit_code"],
            "latest_counts_available": latest["counts_available"],
            "latest_parts": latest["parts"],
            "delta_passed": delta_passed,
            "delta_failed": delta_failed,
            "quality": final["quality"] if final is not None else latest["quality"],
        })

    tf_where = "WHERE t.project_id = ?" if project_id is not None else ""
    tf_rows = conn.execute(
        f"""
        SELECT f.*, t.project_id, t.iteration_id
        FROM test_failures f
        JOIN test_runs t ON t.test_run_id = f.test_run_id
        {tf_where}
        ORDER BY f.failure_id DESC
        """,
        p_params,
    ).fetchall()
    fail_counts = {"new": 0, "pre-existing": 0, "environmental": 0}
    test_failures = []
    for r in tf_rows:
        cls = r["classification"] or "new"
        if cls in fail_counts:
            fail_counts[cls] += 1
        pid = r["project_id"]
        test_failures.append({
            "failure_id": r["failure_id"],
            "test_run_id": r["test_run_id"],
            "project_id": pid,
            "project_name": disp_names.get(pid, pid or "global"),
            "test_name": r["test_name"],
            "classification": cls,
            "summary": r["summary"],
            "quality": r["quality"],
        })

    f_rows = conn.execute(
        f"""
        SELECT * FROM findings
        {p_where}
        ORDER BY CASE WHEN status='open' THEN 0 ELSE 1 END, finding_id DESC
        """,
        p_params,
    ).fetchall()
    findings_list = []
    for r in f_rows:
        pid = r["project_id"]
        findings_list.append({
            "finding_id": r["finding_id"],
            "project_id": pid,
            "project_name": disp_names.get(pid, pid or "global"),
            "iteration_id": r["iteration_id"],
            "finding_code": r["finding_code"],
            "severity": r["severity"] or "medium",
            "category": r["category"] or "general",
            "origin": r["origin"] or "unknown",
            "status": r["status"] or "open",
            "reopen_count": int(r["reopen_count"] or 0),
            "file_ref": r["file_ref"],
            "summary": r["summary"],
            "quality": r["quality"],
        })

    corr_rows = conn.execute(
        f"""
        SELECT iteration_id, project_id, iter_num, correction_count, outcome, quality
        FROM iterations
        WHERE correction_count > 0 {"AND project_id = ?" if project_id is not None else ""}
        ORDER BY project_id, iter_num
        """,
        p_params,
    ).fetchall()
    corrections = [
        {
            "iteration_id": r["iteration_id"],
            "project_id": r["project_id"],
            "project_name": disp_names.get(r["project_id"], r["project_id"]),
            "iter_num": r["iter_num"],
            "correction_count": int(r["correction_count"]),
            "outcome": r["outcome"] or "recorded",
            "quality": r["quality"],
        }
        for r in corr_rows
    ]

    iv_rows = conn.execute(
        f"""
        SELECT * FROM interventions
        {p_where}
        ORDER BY COALESCE(timestamp_utc, '') DESC, intervention_id
        """,
        p_params,
    ).fetchall()
    interventions = [
        {
            "intervention_id": r["intervention_id"],
            "project_id": r["project_id"],
            "project_name": disp_names.get(r["project_id"], r["project_id"] or "global"),
            "iteration_id": r["iteration_id"],
            "kind": r["kind"],
            "actor": r["actor"],
            "reason": r["reason"],
            "timestamp_utc": r["timestamp_utc"],
            "quality": r["quality"],
        }
        for r in iv_rows
    ]

    task_rows = conn.execute(
        f"""
        SELECT task_id, project_id, external_ref, title, status, quality
        FROM tasks
        {p_where}
        ORDER BY project_id, external_ref, task_id
        """,
        p_params,
    ).fetchall()
    verifications = [
        {
            "task_id": r["task_id"],
            "project_id": r["project_id"],
            "project_name": disp_names.get(r["project_id"], r["project_id"]),
            "external_ref": r["external_ref"],
            "title": r["title"],
            "status": r["status"],
            "verified": r["status"] == "VERIFIED",
            "quality": r["quality"],
        }
        for r in task_rows
    ]

    return {
        "ok": True,
        "project_id": project_id,
        "baseline_vs_final": baseline_final,
        "test_runs": test_runs,
        "test_runs_by_role": by_role,
        "no_final_verified_message": "No final verified test result recorded",
        "test_failures_summary": fail_counts,
        "test_failures": test_failures,
        "findings": findings_list,
        "corrections": corrections,
        "interventions": interventions,
        "verifications": verifications,
        "quality": "measured" if any(x["quality"] == "measured" for x in test_runs + findings_list) else ("reported" if any(x["quality"] in ("reported", "imported", "declared", "estimated") for x in test_runs + findings_list + verifications) else "unavailable"),
    }

