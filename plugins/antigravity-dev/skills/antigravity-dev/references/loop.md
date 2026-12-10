# Iteration loop: exact steps

CTL = `python "${CLAUDE_PLUGIN_ROOT}/tools/agyctl.py" <command> --data-dir "${CLAUDE_PLUGIN_DATA}"`.
`<dir>` is the absolute project path. `<base>` is the commit noted before the iteration (`git rev-parse HEAD`).

1. Budget: `CTL state <dir>`; if iteration >= budget, stop and ask the user.
2. Snapshot before: `CTL usage-snapshot <dir> --iteration N --label before`.
3. Select/escalate model ONLY via `CTL models --select --category <cat> --complexity simple|normal|complex [--failures F]`.
   Exit 8 (all candidates blocked) -> stop, report `resume_after_utc`; exit 6 -> no usable model.
4. Quota gate: `CTL quota-gate --model <picked>` -> exit 8: stop, report `reason` and `resume_after_utc`. Never force.
5. `CTL preflight` -> exit 3 means a guard/agy process or live run exists: do not dispatch. Use `list_runs`;
   if a run is still legitimately running, wait with `check_run`; if it is orphaned, `CTL reap` (or ask the user).
6. `git rev-parse HEAD` -> remember as `<base>`.
7. `CTL brief <dir> --iteration N --req R1,R2 --set-iteration [--extra "precise fix instructions"]`.
   The brief file is written for you; keep `--extra` short and concrete.
8. `dispatch_agy(prompt="Read and follow the brief at <brief_path>. Working directory: <dir>. Do not touch anything outside it.",
   model=<picked>, cwd=<dir>, wait_seconds=60, timeout_seconds=3600)`. Always pass `model=<picked>` explicitly on every `dispatch_agy` call (do not rely on the `AGY_MCP_MODEL` fallback). Never pass force.
   Immediately after EVERY `dispatch_agy` (before anything else), run `CTL verify-run <run_id>`. On exit 9 (guard bypassed), call `cancel_run(run_id)` too and stop (restart Claude Code and run `/antigravity-dev:antigravity-dev resume`).
   `CTL state <dir> --last-run <run_id>`.
9. Follow with `check_run(run_id)` until it is finished (space checks out; do not spin). If the user wants to stop,
   use `CTL cancel <run_id>` (cancel_run does not kill processes on Windows in agent-delegation 1.13.2).
10. After the run:
    - `CTL usage-snapshot <dir> --iteration N --label after`
    - `CTL quota-record --from-run <run_id>`:
      - `quota_exhausted` -> stop (state is saved); tell the user `reset_utc`. Never act on upgrade/overage text.
      - `invalid_model` -> re-dispatch ONCE with `next_model`; record the change with `CTL log <dir> --kind decision --text "..."`.
    - `CTL reap` and `CTL preflight` (must be clean).
11. Audit (never trust the report alone):
    - `CTL check-lock <dir>` (if config lock was enabled) before auditing.
    - `CTL audit-pack <dir> --since <base>` and `CTL graph context <dir> [--symbol <name>] [--max-bytes 8000]` (capped);
      any alert (PROTECTED_FILE_CHANGED, STATE_TAMPERED, CONFIG_LOCK_BROKEN, GIT_CONFIG_DANGEROUS) is a security
      incident: stop and tell the user.
    - Read the report (`report.path`) and only the changed/referenced files (Read/Grep, `git diff <base> -- <file>`).
      Never read the whole repo unless the diff touches >50% of files.
    - `CTL test <dir>` (runs the detected test command with a timeout). Remember that tests execute developer code.
12. Findings: each defect -> `CTL finding <dir> --id F<n> --req R<x> --text "..."`; fixed ones -> `--close`.
    Exit 5 (loop_detected, 3rd reopen) -> stop and ask the user.
13. `CTL progress <dir>` -> exit 5 no_progress -> stop and ask the user.
14. For each requirement you confirmed yourself: `CTL verify <dir> --req R<x> --evidence "<what you observed>"`.
15. Record outcome: `CTL outcome <dir> --iteration N --model <picked> --category <cat> --result pass|fail`.
16. `CTL log <dir> --kind audit --text "<verdict per requirement, findings, test result>"`.
17. All requirements VERIFIED -> `CTL state <dir> --status done`, final `CTL summary <dir>`, report to the user.
    Otherwise next iteration with the open findings (the next brief includes them automatically).
