# Recovery guide

All commands: `python <plugin>\tools\agyctl.py <command> [--data-dir <data_dir>]`. Inside a session the skill uses
`${CLAUDE_PLUGIN_ROOT}` / `${CLAUDE_PLUGIN_DATA}`. `agyctl paths` prints every location.

| Situation | Do this |
| --- | --- |
| A run hangs | It is killed at `AGY_GUARD_MAX_SECONDS` (default 3900 s) by the guard. Earlier: `agyctl cancel <run_id>` (kills the guard tree, waits until tasklist shows it gone). Do not rely on `cancel_run` of agent-delegation 1.13.2 on Windows (it kills nothing). |
| "another agy dispatch is already running" (guard exit 75) | A dispatch for the same project is live, or the parallel limit is reached. `agyctl preflight`, then `check_run`/`list_runs`; if nothing should be running: `agyctl cancel --all-plugin-runs`. |
| Orphans after a crash / Claude restart | `agyctl preflight` (exit 3 = something alive), `agyctl reap` (kills processes of runs whose record says finished), `agyctl procs` to inspect. |
| Run record says running but nothing runs | `agyctl status <run_id>` shows `MISMATCH`; agent-delegation reconciles on its next `list_runs`. |
| Quota wall (429 "Individual quota reached") | `agyctl quota-record --from-run <run_id>` stores the reset time; `agyctl quota-gate` exits 8 until then and unblocks automatically afterwards. Never dispatch with `force=True`, never change billing. |
| "invalid model selection" | `agyctl quota-record --from-run <run_id>` marks the model invalid and returns `next_model`; `agyctl models --tier complex` excludes it from then on. Delete `<data_dir>\invalid-models.json` to reset. |
| Session interrupted mid-iteration | New session: `/antigravity-dev:antigravity-dev <dir> resume` (or `agyctl summary <dir>`). Uncommitted partial work shows in `agyctl audit-pack <dir> --since <last commit>`. |
| `summary` says TAMPERED | Compare `<project>\.agent-runs\antigravity-dev\state.json` with `<data_dir>\projects\<sha16>\state.json` (sha16 = `agyctl` workspace key). Decide which is right; copy it over the other only after review. |
| Protected file changed alert | Inspect `git diff -- CLAUDE.md .claude`; restore from git if unrequested; treat as an incident. |
| Loop detected / no progress (exit 5) | The workflow stopped itself. Change the approach (split the requirement, give precise instructions) and raise the budget: `agyctl state <dir> --status running --budget N`. |
| Settings broken after setup | Backups: `<data_dir>\backups\settings-*.json`. `agyctl uninstall` restores the values it set (manifest `<data_dir>\setup-manifest.json`). setup/uninstall never write when settings.json is invalid JSON. |
| Locked config must change | `agyctl unlock-config <dir>` (UAC prompt, runs `icacls ... /reset`), edit, then `agyctl lock-config <dir>` again. |
| Guard exe in use during setup | Close running dispatches; re-run `agyctl setup`. |
