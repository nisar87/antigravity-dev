# Iteration loop: exact steps

CTL = `python "${CLAUDE_PLUGIN_ROOT}/bin/agyctl.py" <command> --data-dir "${CLAUDE_PLUGIN_DATA}"`.
`<dir>` is the absolute project path. `<base>` is the commit noted before the iteration (`git rev-parse HEAD`).

1. Budget: `CTL state <dir>`; if iteration >= budget, stop and ask the user.
2. `CTL quota-gate` -> exit 8: stop, report `reset_utc` / `resume_after_local`. Never force.
3. `CTL preflight` -> exit 3 means a guard/agy process or live run exists: do not dispatch. Use `list_runs`;
   if a run is still legitimately running, wait with `check_run`; if it is orphaned, `CTL reap` (or ask the user).
4. `git rev-parse HEAD` -> remember as `<base>`.
5. `CTL brief <dir> --iteration N --req R1,R2 --set-iteration [--extra "precise fix instructions"]`.
   The brief file is written for you; keep `--extra` short and concrete.
6. Model: `CTL models --tier complex` (multi-file/design work) or `--tier simple` (small, mechanical fixes).
   Exit 6 -> no usable model (all blocked/invalid): stop and tell the user.
7. `dispatch_agy(prompt="Read and follow the brief at <brief_path>. Working directory: <dir>. Do not touch anything outside it.",
   model=<picked>, cwd=<dir>, wait_seconds=60, timeout_seconds=3600)`. Never pass force.
   `CTL state <dir> --last-run <run_id>`.
8. Follow with `check_run(run_id)` until it is finished (space checks out; do not spin). If the user wants to stop,
   use `CTL cancel <run_id>` (cancel_run does not kill processes on Windows in agent-delegation 1.13.2).
9. After the run: `CTL quota-record --from-run <run_id>`:
   - `quota_exhausted` -> stop (state is saved); tell the user the reset time.
   - `invalid_model` -> re-dispatch ONCE with `next_model`; record the change with `CTL log <dir> --kind decision`.
   Then `CTL reap` and `CTL preflight` (must be clean).
10. Audit (never trust the report alone):
    - `CTL audit-pack <dir> --since <base>`; any alert (PROTECTED_FILE_CHANGED, STATE_TAMPERED, CONFIG_LOCK_BROKEN,
      GIT_CONFIG_DANGEROUS) is a security incident: stop and tell the user.
    - Read the report (`report.path`) and the changed files that matter (Read/Grep, `git diff <base> -- <file>`).
    - `CTL test <dir>` (runs the detected test command with a timeout). Remember that tests execute developer code.
11. Findings: each defect -> `CTL finding <dir> --id F<n> --req R<x> --text "..."`; fixed ones -> `--close`.
    Exit 5 (loop_detected, 3rd reopen) -> stop and ask the user.
12. `CTL progress <dir>` -> exit 5 no_progress -> stop and ask the user.
13. For each requirement you confirmed yourself: `CTL verify <dir> --req R<x> --evidence "<what you observed>"`.
14. `CTL log <dir> --kind audit --text "<verdict per requirement, findings, test result>"`.
15. All requirements VERIFIED -> `CTL state <dir> --status done`, final `CTL summary <dir>`, report to the user.
    Otherwise next iteration with the open findings (the next brief includes them automatically).
