"""Brief generation for R2 arms A (baseline) and C (baseline + efficiency principles)."""

import json
import os
import subprocess
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
AGYCTL = os.path.join(REPO_ROOT, "plugins", "antigravity-dev", "tools", "agyctl.py")

EFFICIENCY_PRINCIPLES = """EFFICIENCY PRINCIPLES (apply after you understand the task):
1. Read the code you will touch. List every caller, test, fixture and config the change must reach, and update all of them.
2. Reuse first: an existing helper or pattern, then the standard library, then an installed dependency. Add no new dependency for a few lines.
3. Write the smallest complete change. No new abstraction, wrapper, option or 'for later' code unless the acceptance criteria require it.
4. Keep the existing structure: layers, interfaces, DI registration and naming conventions.
5. Bug fix: search every caller first, then fix the root cause once in shared code.
6. Between two options of similar size, choose the one that handles edge cases correctly. Do not trade clarity for fewer lines.
7. NEVER reduce: input validation at trust boundaries, error handling, security, accessibility, existing functionality, or tests. Moved or merged code keeps its checks.
8. New branching, parsing, money or security logic gets at least one test, and every changed behavior stays covered. Do not delete or weaken tests.
9. Mark any shortcut with a comment 'shortcut: <limit>, <when to upgrade>'.
10. End the report with: what you skipped or did not verify, and any risk."""


def generate_brief(project_dir, task_id, task_text, test_cmd, arm, env=None):
    """Initialize workflow state in project_dir and produce brief for arm 'A' or 'C'."""
    if arm not in ("A", "C"):
        raise ValueError(f"Unknown arm: {arm!r} (expected 'A' or 'C')")

    run_env = dict(env or os.environ)
    ctl_cmd = [sys.executable, "-B", AGYCTL]

    # Initialize project workflow state if not already initialized
    init_p = subprocess.run(
        ctl_cmd + ["init-project", project_dir],
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if init_p.returncode != 0:
        raise RuntimeError(f"agyctl init-project failed: {init_p.stderr or init_p.stdout}")

    req_text = f"[{task_id}] {task_text.strip()}"
    add_p = subprocess.run(
        ctl_cmd + ["state", project_dir, "--req", "R1", "--text", req_text],
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if add_p.returncode != 0:
        raise RuntimeError(f"agyctl state failed: {add_p.stderr or add_p.stdout}")

    brief_p = subprocess.run(
        ctl_cmd + ["brief", project_dir, "--iteration", "1", "--req", "R1", "--set-iteration"],
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if brief_p.returncode != 0:
        raise RuntimeError(f"agyctl brief failed: {brief_p.stderr or brief_p.stdout}")

    data = json.loads(brief_p.stdout)
    brief_path = data["brief_path"]
    brief_text = data["brief"]

    if arm == "C":
        brief_text = brief_text.rstrip("\n") + "\n\n" + EFFICIENCY_PRINCIPLES + "\n"
        with open(brief_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(brief_text)

    return brief_path, brief_text
