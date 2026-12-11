# Stop conditions and recovery

Always save the stop: `CTL state <dir> --status stopped --stop-reason <reason>` (finding/progress do it themselves).

| Trigger | What to do |
| --- | --- |
| budget reached | stop, show `CTL summary <dir>`, ask whether to extend the budget |
| exit 5 loop_detected | the same finding was reopened 3 times: stop, show `next_step`, ask the user to change approach |
| exit 5 no_progress | no change, or the same diff twice: stop, show `next_step`, ask the user |
| exit 8 / quota_exhausted | stop; show `next_step` with `reset_utc` and local time; never dispatch with force=True; never change billing |
| security-check exit 9 | do not dispatch; show `next_step` (restart Claude Code if settings were just updated, or fix flagged git config) |
| hook deny / incident block | hooks are authoritative and must not be bypassed; stop immediately, run `CTL repair --yes` (and restart Claude Desktop/Code) to resolve |
| exit 10 supervisor lock | another Claude session is already supervising this project: stop and show `next_step`; never run `CTL lock release <dir> --other --i-understand` unless the user explicitly requests it |
| TAMPERED (`summary`) | state integrity failed: stop, show the `Next:` line (`TAMPERED: ...`), compare `state.json` with mirror before continuing |
| audit alerts | protected file or state tamper or broken lock: security incident, stop, show evidence |
| run hangs | the guard kills it at AGY_GUARD_MAX_SECONDS; to stop earlier: `CTL cancel <run_id>` |
| connection closed | the run keeps going; `list_runs`, then `check_run`; never re-dispatch blindly |
| interrupted session | next session: `CTL summary <dir>`; `CTL preflight`; `CTL reap` for orphans; resume |
| invalid model | `CTL quota-record --from-run <id>` gives `next_model`; retry once |

Quota blocks clear automatically once `reset_utc` has passed (`quota-gate` removes the entry).
Partial, uncommitted changes after a crash show up in `audit-pack` (`uncommitted`); brief the developer to finish
or revert them, never fix them yourself.
