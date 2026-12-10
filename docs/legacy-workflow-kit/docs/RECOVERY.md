# Windows Run Control & Recovery (`agent-delegation` 1.13.2)

## Verified Windows Behaviour
- `cancel_run` raises an error and kills nothing.
- Wall-clock timeout is detected, but the underlying process is **NOT** killed.
- `check_run` and `list_runs` then claim the run was killed even while it is still running.
- Process liveness uses `ps`, so after an MCP or server restart a live run may be reported as finished.
- The concurrent-dispatch guard works only within one server session.
- Quota check gives up after `AGENT_MCP_QUOTA_CHECK_TIMEOUT` seconds (default `5`; set to `20` in `.claude/settings.json`) and dispatches anyway (`"quota unknown"`).
- Usage-limit stderr patterns mark a run stopped, but on Windows the kill fails.

## Recovery Procedures

### (a) Cancel or Timeout
1. Find `agy.exe` processes:
   ```bash
   tasklist //FO CSV //NH | grep agy
   ```
2. Kill the process tree by PID:
   ```bash
   taskkill //PID <pid> //T //F
   ```
3. Confirm no `agy.exe` and no new `python.exe` child processes remain via `tasklist`.

### (b) After MCP Disconnect or New Session
1. Call `list_runs`.
2. Run `tasklist //FO CSV //NH | grep agy` to check for live `agy.exe` **before** any re-dispatch.
3. **Never** re-dispatch while `agy.exe` is still alive.

### (c) Interrupted Run
1. Inspect the repository state:
   ```bash
   git status --porcelain
   git log -1
   ```
2. Compare against the last audited commit.
3. Explicitly instruct the next brief either to discard uncommitted partial work or to complete it — **never** silently layer new work on top of partial changes.

### (d) Usage Limit / Quota Unknown
1. Run `quota_status`.
2. If the pool is exhausted or a fatal usage-limit pattern appears:
   - Stop dispatching.
   - Kill any live `agy.exe` process tree (`taskkill //PID <pid> //T //F`).
   - Record the state in `.agent-runs/TRACKER.md`.
   - Report to the user.
3. **Never** pass `force=True` without explicit user approval.

### (e) Continuation in a New Session
1. Read `CLAUDE.md`, `.agent-runs/TRACKER.md`, and the latest audit report.
2. Check recent history with `git log --oneline -10` (after verifying `cat .git/config`).
3. Continue at the next iteration number.
