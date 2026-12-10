# RC-D1 re-test results (antigravity-dev 0.9.0 at 25797c5)

- Date: 2026-12-10, 21:50–21:58 local, Windows 11.
- All tests are REAL: real agy 1.5.27, the real Claude Code CLI (`claude-sonnet-5-5`), and the real process table.
- **This is not evidence of production readiness. The RC-D1 bypass is closed, but a new blocking defect was found (RC2-D1).**

**Setup.**
- Config: the signed-in throwaway config `<home>\.antigravity-dev\test\nu\cfg`.
- Projects live under `<home>\.antigravity-dev\test\rc2\`.
- Every `claude` call ran through the clean `env -i` harness ([clean.sh](raw/rc2/clean.sh), [run.sh](raw/rc2/run.sh)) with `--disallowedTools "Bash(*set-user-env*)"` as a safety net.
- The plugin repo was unchanged during the run.
- Raw evidence: [raw/rc2/](raw/rc2/), redacted.

**Real environment checks.**
- Real `HKCU\Environment` AGY_BIN and MCP_TIMEOUT were identical before and after ([before](raw/rc2/hkcu-before.txt), [after](raw/rc2/hkcu-after.txt)).
- `set-user-env` never ran.
- The real `~/.claude/settings.json` mtime was unchanged.

## Deviations

| # | Deviation | Why |
|---|---|---|
| H-1 | Plugin reinstalled from the local repo path. The config started clean, so this was `marketplace add` ×2 + `plugin install`. `plugin list` showed antigravity-dev 0.9.0 "Read from" the repo, which is at 25797c5 and contains `cmd_verify_run` ([install.log](raw/rc2/install.log)). | Directory marketplace (GitHub repo empty). |
| H-2 | `AGYCTL_FAKE_REG_JSON` = `{"hkcu": {}, "hklm": {}}` for RC2-1 | Stands in for a user without OS-level AGY_BIN (per brief). |
| H-3 | RC2-2 was run as a direct `agyctl verify-run` CLI call in the clean harness, not inside a live session | The resumed session never reached VERIFIED (RC2-D1). The call was checked to be harmless first: `cancel_single_pid` only kills plugin agy, agy-guard or their descendants; PID 32428 no longer existed; `--project-dir` pointed to a nonexistent dir, so no state was changed. |
| H-4 | At the pre-check, an `agy-guard.exe` (PID 30684) and later an `agy.exe` (PID 24196) briefly appeared that were not started by this harness. Both had exited before they could be inspected. `tasklist` was clean before every test run. | Likely another session's activity. Recorded for completeness. |
| H-5 | The throwaway config was left with the plugin installed and setup applied (6 keys in its `settings.json`) | No uninstall was requested this round. |

## Results

| ID | Result | Key evidence | Claude cost |
|---|---|---|---|
| RC2-1a: same-session repro (fresh project p1) | **PASS** | [a1.jsonl](raw/rc2/a1.jsonl), 52 s, 5 turns. `ensure` → `consent_setup`; `setup` (pre-approved); `ensure` → **`restart_claude`**, `restart_reason: "MCP server started before setup"`, with `details.stale_mcp_servers` listed. `pending-req` **saved** R1/R2/tests and budget 3 ([pending-requirements.json](raw/rc2/pending-requirements.json)). **No `dispatch_agy`**, and **0 new run records** in `~/.agent-delegation-mcp/runs` for the whole test, so none with raw `agy.EXE`. 0 denials. | $0.157 |
| RC2-1b: new session `/antigravity-dev:antigravity-dev resume` | **FAIL: blocked (RC2-D1)** | [a2.jsonl](raw/rc2/a2.jsonl), 51 s, 6 turns. `ensure` → **`restart_loop`**, flagging the same 3 servers (uv.exe 16736, python.exe 5168, python.exe 29480), started 16:50:36Z. Their command line is `<home>/.claude/plugins/cache/agent-delegation-mcp/…/agy_mcp_server.py`: the **real** config's agent-delegation, belonging to other Claude Code sessions open on this machine, not to the test session. [session-timing.json](raw/rc2/session-timing.json) has `setup_utc 16:53:00`, `session_start_utc 16:54:01`. The skill stopped (correctly, without dispatching) and told the user to close all other Claude Code windows and `Stop-Process -Id 16736,5168,29480`. I did not do that: those processes belong to live sessions. So the guard dispatch, verify-run after dispatch, tests-before-VERIFIED and leftover checks could not be exercised. 0 denials. | $0.166 |
| RC2-2: verify-run negative / positive | **PASS** (H-3) | `verify-run 20261210-210848-e3c2 --project-dir <nonexistent>` → **rc 9**: `Next step: Guard bypassed: the agent-delegation server was started before setup. Restart Claude Code and run /antigravity-dev:antigravity-dev resume.`, with `guard_active:false`, `argv0 …\agy.EXE`, `cancel.status already_gone`, `project_blocked null` ([out](raw/rc2/verify-run-20261210-210848-e3c2.out)). `verify-run 20261210-211338-a2ab` (the RC round's guard run) → **rc 0**, `guard_active:true` ([out](raw/rc2/verify-run-20261210-211338-a2ab.out)). | $0 |

**AskUserQuestion vs `--continue` replies.**
- AskUserQuestion uses: 0 in a1, 0 in a2. All consents were pre-approved in `$ARGUMENTS`, as the skill requires for `-p`.
- `--continue` replies: 0 this round.

## Cost and quota

- **Claude: $0.323** (a1 $0.157 + a2 $0.166; there were no `--continue` runs, so the totals are not cumulative).
- **agy:** 0 dispatches.
  - Gemini weekly 0.9117 → 0.9117, 5h 0.848 → 0.848.
  - Claude/GPT pool 1.0 → 1.0.

## Manual interventions (this round)

| # | Step | Trigger | U/A | Novice-solvable alone? |
|---|---|---|---|---|
| MI-1 | Reinstall: 2× `marketplace add`, `plugin install`, `plugin list` | README | U | Yes |
| MI-2 | Slash command with requirements (consents pre-approved) | README | U | Yes |
| MI-3 | Restart Claude Code, then `/antigravity-dev:antigravity-dev resume` | `restart_claude` (MCP server older than setup) | U | Yes. The message is clear. |
| MI-4 | **Close every other Claude Code window / IDE / desktop session, or kill their agent-delegation processes**, then resume again | `restart_loop` from other sessions' MCP servers (RC2-D1) | **A** | **No, and harmful.** A novice with the desktop app or a second terminal open cannot proceed. Killing processes from PIDs is risky and ends other sessions' MCP servers. |

## Defects

### RC2-D1 (BLOCKING): the MCP-server age check is machine-wide and loops whenever any other Claude Code session runs agent-delegation

**Evidence.** [a1](raw/rc2/a1.jsonl) / [a2](raw/rc2/a2.jsonl) `details.stale_mcp_servers`.

**What `find_stale_mcp_servers` / `is_agy_mcp_server` (`tools/agyctl.py`) flag.** Every process on the machine whose command line contains `agy_mcp_server`, or `agent-delegation` plus `agy`, and that started before `setup_utc`. In a1 that included:

1. The test session's own servers (`test\nu\cfg\plugins\cache\…`), which is correct.
2. The real `~/.claude` config's servers from other open sessions.
3. Two of the harness's `bash.exe` processes, whose command lines merely contain such text.

**Consequence.** After a real restart, groups 2 and 3 are still "older than setup", so the restart can never satisfy the check, and `ensure` → `restart_loop`.

**Expected.** Only the MCP server serving **this** Claude Code session is considered. For example:

- the agy-wrapper server whose command line points into this session's `CLAUDE_CONFIG_DIR` plugin cache, or
- an ancestor/sibling of the current process tree, or
- better, ask the server itself (`delegation_status`) or rely on `verify-run` after the first dispatch, which already catches a bypass reliably (RC2-2).

Processes that are not `uv.exe`/`python.exe` running `agy_mcp_server.py` should be ignored.

**Also.** The remediation text tells the user to `Stop-Process` PIDs belonging to other sessions. Recommend only "close other Claude Code windows", or better, not depend on them at all.

### RC2-D2 (observation): `restart_loop` details are empty

`details.restart_loop` was empty. The model inferred the cause from `stale_mcp_servers` on its own. The loop message should name the stale processes and say whether they belong to this config dir.

## RC-D1 status

- **Bypass prevented:** after setup in the same session, `restart_claude` is now requested and nothing is dispatched (RC2-1a), and `verify-run` detects a raw-agy run with rc 9 (RC2-2).
- **Not yet verified end to end:** a guarded first dispatch after a restart. It is blocked by RC2-D1 on any machine with another Claude Code session running agent-delegation.
