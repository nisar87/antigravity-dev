# Security model (antigravity-dev 0.1.0, 2026-12-10)

Threat: the developer agent (agy with `--dangerously-skip-permissions`, set by agent-delegation) runs as the same
Windows user as Claude Code. It can be wrong, prompt-injected, or over-eager. The supervisor must notice, stop it,
and keep its own configuration intact. Mode reported by `agyctl security-check`: **supervised** (no isolation).

The guard is compiled locally from guard/AgyGuard.cs at setup; the prebuilt copy is a hash-checked fallback.

## Enforced

| Control | Mechanism | Evidence |
| --- | --- | --- |
| Credential env not inherited | guard builds an allowlisted environment block (`AGY_GUARD_ENV_MODE` != inherit) | `test_guard.test_t2_env_scrub_and_allow`, `test_guard_ext.test_scrub_mode_drops_secrets` (ANTHROPIC_API_KEY and a fake secret absent in the child); handoff: real `agy models` works with the scrubbed env |
| Whole tree killed on cancel / timeout / guard death | Job Object with KILL_ON_JOB_CLOSE; wall clock `AGY_GUARD_MAX_SECONDS` (default 3900 s) | `test_guard.test_t4/t5`, `test_scenarios.test_hang_timeout_kills_tree`, `test_hang_cancel_kills_tree`, `test_interrupted_crash_and_guard_kill` (tasklist) |
| One dispatch per workspace | named mutex `Local\AgyGuard-<sha16(lower full cwd)>` (only for `--print` runs; kernel-global per session, unaffected by MSIX virtualization) | `test_scenarios.test_duplicate_dispatch_same_workspace_refused`, `test_guard_ext.test_workspace_key_matches_agyctl` |
| Machine-wide parallel limit | named semaphore `Local\AgyGuardParallel`, `AGY_GUARD_MAX_PARALLEL` 1..4 (default 1) | `test_guard_ext.test_parallel_*` |
| Quota wall respected | `quota-record` parses the 429 text into `quota.json`; `quota-gate` checks `agy usage --json` + 15% reserve + 429 blocks and exits 8; skill forbids `force=True`; the plugin never enables paid overages or changes billing (stderr mentioning "upgrade your subscription" or "overage" is treated purely as a limit) | `test_scenarios.test_quota_exhaustion_blocks_and_auto_unblocks`, e2e quota run |
| No false completion | VERIFIED only via `verify` (evidence required, refused while findings are open); a new finding revokes it | `test_agyctl_ext.test_verified_only_via_verify`, `test_scenarios.test_incorrect_then_correction` |
| Loop / no-progress stop | 3rd reopen -> exit 5; same tree or same diff -> exit 5 | `test_scenarios.test_loop_detected_on_third_reopen`, `test_failure_exit_code_and_no_progress` |
| Supervisor config lock (opt-in) | `lock-config`: per file/dir: break inheritance, deny the user write/append/attrs/delete(-child)/WRITE_OWNER, user grant reduced to RX, `OWNER RIGHTS` (S-1-3-4) RX so the owner loses implicit WRITE_DAC; Administrators and SYSTEM keep F so an elevated `icacls /reset` can undo it. Blocks write, create-in, and re-ACL, but NOT renaming `.claude` via the parent or deleting `CLAUDE.md` (evidence: `docs/evidence/lock-probe-latest.json`), so it is **tamper-resistant plus detection** via `check-lock` before every audit, not isolation | `test_config_lock.*`, `docs/evidence/lock-probe-latest.json` |
| Fail-safe dispatch | skill refuses to dispatch when `security-check` exits 9 (guard not AGY_BIN, inherit mode, dangerous git config); `PreToolUse` (`hook-pre-dispatch`, 45 s hard deadline inside a 90 s timeout) denies before `dispatch_agy`; `PostToolUse` (`hook-post-dispatch`) is the backstop if a pre-hook ever fails to run (verifies the run record/tree, kills only processes proven to belong to the run, records any other unguarded `agy.exe` PIDs for inspection, and blocks further dispatches via incident) | `test_agyctl_ext.test_security_check_fail_safe`, `test_o3_fix.py` |
| Git config code-execution guard | agyctl refuses git commands when `.git/config` has fsmonitor/hooksPath/pager/external/textconv/alias/include/...; it always passes `-c core.fsmonitor= -c core.hooksPath=NUL -c core.pager=cat -c diff.external= --no-pager` | `test_agyctl_ext.test_detect_refuses_dangerous_git_config` |
| Tamper detection | state.json mirrored in `<data_dir>\projects\<sha16>\`; summary/audit-pack flag TAMPERED; protected-file hashes (CLAUDE.md, .claude/settings*.json) compared every audit | `test_agyctl_ext.test_tamper_detected_by_summary`, `test_protected_file_change_alert` |

## NOT enforced (by design or not possible here)

| Gap | Why | Mitigation |
| --- | --- | --- |
| Filesystem isolation | agy runs as the same user; can read/write anything that user can | separate account / Sandbox / container (below) |
| On-disk credentials | `~/.gemini` (agy's own login), `~/.claude`, `~/.ssh`, git credential stores are readable | isolation; keep no deploy keys on the dev machine |
| Network egress | not restricted | isolation; server-side controls |
| git push / history rewrite | agy can run any git command | server-side branch protection |
| Config lock gaps | **POSSIBLE after locking** (probe, 2026-12-10, `docs/evidence/lock-probe-latest.json`): renaming `.claude` through the parent folder; deleting `CLAUDE.md` (the parent grants delete-child). Write, create-in, re-ACL and take-owner are BLOCKED | tamper-resistant plus detection: run `check-lock` before every audit; `audit-pack` raises `PROTECTED_FILE_CHANGED` / `CONFIG_LOCK_BROKEN` |
| Same-user ACL tampering of the state mirror | the data dir is writable by the same user | detection only: a consistent forgery of both copies is not detected |
| Claude Code hooks disabled by user | hooks (`PreToolUse` / `PostToolUse`) run in Claude Code and are not a security boundary against a user who disables hooks | `PostToolUse` (`hook-post-dispatch`) acts as the backstop if `PreToolUse` ever fails to run; real enforcement requires OS-level isolation (below) |
| Tests execute developer code | `agyctl test` runs the project's test command in Claude's environment | read the diff first; run under isolation for untrusted work |
| `allowed-tools` breadth | `Bash(python *agyctl.py*)` also matches `python -c "..." agyctl.py`; `Bash(git diff*)` matches `git diff --output=<file>` | skill rules forbid both; a tighter pattern would be `Bash(python "${CLAUDE_PLUGIN_ROOT}/tools/agyctl.py" *)` (open issue) |
| Low integrity level | rejected: agy then cannot write its own state under `~/.gemini` and hangs (handoff) | - |
| Code review graph DB (CRG default `.code-review-graph/graph.db`) | storing the DB inside or outside the repo is **NOT isolation** because `agy` runs under the same Windows account and can read/modify either location | supervisor rebuilds/refreshes the graph itself (`agyctl graph refresh`) before audits and treats graph output as a **hint only** |
| MSIX `%LOCALAPPDATA%` redirection (AUD-15-01) | in the MSIX-packaged Claude desktop app, `%LOCALAPPDATA%` writes are virtualized to `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Local\...`, making state files there invisible to non-packaged processes (e.g., terminal `claude` sessions) | default guard state (`%USERPROFILE%\.antigravity-dev\guard-runs`) and `agyctl` data dir (`%USERPROFILE%\.antigravity-dev\`) avoid `%LOCALAPPDATA%` (not virtualized); `AGY_GUARD_STATE_DIR` / `AGYCTL_DATA_DIR` overrides remain honored; the named mutex (`Local\AgyGuard-*`) is kernel-global per session and unaffected; **migration note:** old state under `%LOCALAPPDATA%\agy-guard` is ignored |

## Isolation options (investigated, no system changes made)

All options need the user to sign agy in **inside** the isolated environment (interactive Google sign-in), and the
plugin to point `AGY_BIN` at a launcher that enters that environment. None is implemented in 0.1.0.

1. **Separate local Windows account** (strongest practical option on Windows Pro).
   User: create a standard local user (`Settings > Accounts > Other users`), grant it Modify on the project folder
   only, sign in once as that user to install agy and run `agy` for sign-in. Launcher: `runas`-style
   `CreateProcessWithLogonW` needs that account's password at dispatch time (secret handling problem), or a scheduled
   task registered for that user (persistent configuration; must be removed on uninstall). Claude's own files and
   credentials become unreadable to agy through normal ACLs.
2. **Windows Sandbox** (`.wsb`, Pro/Enterprise, feature must be enabled by an admin, reboot).
   Map only the project folder read-write; everything else is discarded on close. Drawback: the sandbox is fresh
   every start, so agy must be installed and signed in again each session (no persistent login), and only one
   sandbox can run at a time. Good for occasional untrusted work; a template is in `docs/sandbox-test/`.
3. **WSL2 or a Docker/Dev container** with only the project mounted.
   Requires installing agy for Linux inside the distro/container and signing in there (browser device flow), plus a
   launcher (`wsl.exe -d <distro> --cd <path> agy ...` or `docker exec`). Job-Object kill semantics then apply only to
   the `wsl.exe`/`docker` client; cancellation must also be verified inside. Note `/mnt/c` exposes the whole C: drive
   in WSL unless automount is disabled in `/etc/wsl.conf`.
4. `agy --sandbox` ("terminal restrictions", seen in `agy --help` 1.5.27):
   2026-12-10, agy 1.5.27, model gemini-4-hydrogen-low, via agy-guard: with --sandbox, shell commands are blocked even inside the workspace (python --version: Access is denied), while the file tools still read ..\clean-settings-before-setup.json and wrote ..\sbx-canary.txt outside the workspace (verified on disk by the supervisor). Conclusion: --sandbox is a terminal restriction, not filesystem isolation, and it prevents builds/tests; not adopted.

Until one of these is in place the workflow runs only while the user is present, with an approved iteration budget.

## Leftover from tests (needs an elevated cleanup)

`%USERPROFILE%\.antigravity-dev\test\locked-fixture` stays locked on purpose (tests must not need elevation).
(Older runs prior to Iteration 15 used `%LOCALAPPDATA%\antigravity-dev-test\locked-fixture`, or
`%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\antigravity-dev-test` under MSIX; see `docs/evidence/hook-real.md`.)
Remove it from an **elevated** PowerShell:

```powershell
$root = "$env:USERPROFILE\.antigravity-dev\test"
icacls "$root\locked-fixture" /reset /T /C
Remove-Item -Recurse -Force $root
```
