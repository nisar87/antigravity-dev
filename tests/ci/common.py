"""Shared helpers for CI verification scripts (stdlib only, <home> redaction, step summaries)."""

import getpass
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time


CI_REFUSAL_MSG = (
    "Refusing to mutate real HKCU registry outside CI "
    "(set CI=true and GITHUB_ACTIONS=true, or pass --fake-registry)."
)


def is_disposable_ci_runner():
    return os.environ.get("CI") == "true" and os.environ.get("GITHUB_ACTIONS") == "true"


def require_fake_registry_or_ci(fake_registry):
    """Refuse real HKCU mutation outside GitHub Actions unless --fake-registry is set."""
    if not fake_registry and not is_disposable_ci_runner():
        print(json.dumps({"ok": False, "error": CI_REFUSAL_MSG}))
        return False
    return True


def _redaction_pairs():
    pairs = []
    home = os.path.abspath(os.path.expanduser("~"))
    if home and len(home) > 3:
        pairs.append((home, "<home>"))
        pairs.append((home.replace("\\", "/"), "<home>"))
        pairs.append((home.replace("\\", "\\\\"), "<home>"))
    for env_key, label in (
        ("USERPROFILE", "<home>"),
        ("HOME", "<home>"),
        ("LOCALAPPDATA", "<localappdata>"),
        ("APPDATA", "<appdata>"),
    ):
        val = os.environ.get(env_key, "").strip()
        if val and len(val) > 3:
            ab = os.path.abspath(val)
            pairs.append((ab, label))
            pairs.append((ab.replace("\\", "/"), label))
            pairs.append((ab.replace("\\", "\\\\"), label))
    user = os.environ.get("USERNAME") or getpass.getuser()
    if user and len(user) > 2:
        pairs.append((user, "<user>"))
    # Sort longest first so <home> matches before <user>
    seen = set()
    uniq = []
    for src, dst in sorted(pairs, key=lambda kv: len(kv[0]), reverse=True):
        key = (src.lower(), dst)
        if key not in seen:
            seen.add(key)
            uniq.append((src, dst))
    return uniq


def redact_text(text):
    if text is None:
        return None
    out = str(text)
    for src, dst in _redaction_pairs():
        out = re.sub(re.escape(src), dst, out, flags=re.I)
    out = re.sub(r"[Cc]:[/\\]{1,2}Users[/\\]{1,2}[^/\\\r\n\"'`]+", r"<home>", out)
    return out


def redact_obj(obj):
    if isinstance(obj, dict):
        return {redact_text(str(k)): redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def write_step_summary(markdown_text):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(summary_path)), exist_ok=True)
    with open(summary_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(redact_text(markdown_text.rstrip()) + "\n\n")


def write_evidence(evidence_dir, job_name, summary, copy_files=None, markdown_lines=None):
    os.makedirs(evidence_dir, exist_ok=True)
    redacted_summary = redact_obj(summary)
    summary_file = os.path.join(evidence_dir, f"{job_name}-summary.json")
    with open(summary_file, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(redacted_summary, fh, indent=2)
        fh.write("\n")

    for dest_name, src_path in (copy_files or {}).items():
        if not src_path or not os.path.isfile(src_path):
            continue
        dst = os.path.join(evidence_dir, dest_name)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(src_path, "r", encoding="utf-8", errors="replace") as sf:
            txt = sf.read()
        with open(dst, "w", encoding="utf-8", newline="\n") as df:
            df.write(redact_text(txt))

    lines = list(markdown_lines or [])
    if not lines:
        lines = [
            f"### CI Job: `{job_name}`",
            f"- **Status**: `{'PASS' if summary.get('ok') else 'FAIL'}`",
        ]
        for k, v in redacted_summary.items():
            if k in ("ok", "job"):
                continue
            lines.append(f"- **{k}**: `{json.dumps(v) if isinstance(v, (dict, list)) else v}`")
    md_text = "\n".join(lines)
    with open(os.path.join(evidence_dir, f"{job_name}-summary.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(redact_text(md_text) + "\n")
    write_step_summary(md_text)
    return summary_file


def run_guard_selftest(exe_path):
    """Run agy-guard.exe through a real Windows Job Object and verify state file + ended_utc."""
    if not exe_path or not os.path.isfile(exe_path):
        return False, {"error": f"guard missing: {exe_path}"}
    st_dir = tempfile.mkdtemp(prefix="ci-guard-st-")
    try:
        st_py = os.path.join(st_dir, "selftest.py")
        with open(st_py, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("print('AGY_GUARD_SELFTEST_OK')\n")
        state_dir = os.path.join(st_dir, "state")
        os.makedirs(state_dir, exist_ok=True)
        env = os.environ.copy()
        env["AGY_GUARD_REAL_AGY"] = sys.executable
        env["AGY_GUARD_TARGET_PREFIX"] = ""
        env["AGY_GUARD_STATE_DIR"] = state_dir
        env["AGY_GUARD_LOCK_NAMESPACE"] = f"ci-selftest-{os.getpid()}-{int(time.time() * 1000)}"
        env["AGY_GUARD_FORCE_JSON"] = "0"
        env.pop("AGY_GUARD_MAX_SECONDS", None)
        p = subprocess.run(
            [exe_path, "-B", st_py, "--print", "selftest"],
            cwd=st_dir, env=env, capture_output=True, text=True, timeout=30, check=False,
        )
        state_files = glob.glob(os.path.join(state_dir, "*.json"))
        st_data = json.load(open(state_files[0], "r", encoding="utf-8")) if state_files else {}
        ok = (
            p.returncode == 0
            and "AGY_GUARD_SELFTEST_OK" in (p.stdout or "")
            and st_data.get("state") == "exited"
            and st_data.get("exit_code") == 0
            and bool(st_data.get("ended_utc"))
        )
        return ok, {
            "rc": p.returncode,
            "stdout": (p.stdout or "").strip()[:300],
            "state": st_data.get("state"),
            "exit_code": st_data.get("exit_code"),
            "has_ended_utc": bool(st_data.get("ended_utc")),
        }
    finally:
        shutil.rmtree(st_dir, ignore_errors=True)
