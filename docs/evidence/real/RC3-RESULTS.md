# RC2-D1 re-test results (antigravity-dev 0.9.0 at 15ced5a)

- Date: 2026-12-10, 22:17–22:24 local, Windows 11.
- All tests are REAL: real agy 1.5.27, the real Claude Code CLI (`claude-sonnet-5-5`), and the real process table.
- Other Claude Code sessions (supervisor, this tester, the user's desktop app) were open throughout, on purpose. No process was stopped.
- **This is not evidence of production readiness.**

**Setup.**
- Config: `<home>\.antigravity-dev\test\nu\cfg`.
- Project: `<home>\.antigravity-dev\test\rc3\p1` (fresh git repo, README only).
- Every `claude` call ran through the clean `env -i` harness ([clean.sh](raw/rc3/clean.sh), [run.sh](raw/rc3/run.sh)) with `--disallowedTools "Bash(*set-user-env*)"` as a safety net.
- Raw evidence: [raw/rc3/](raw/rc3/), redacted.

**Real environment checks.**
- Real `HKCU\Environment` AGY_BIN and MCP_TIMEOUT were identical before and after ([before](raw/rc3/hkcu-before.txt), [after](raw/rc3/hkcu-after.txt)).
- The real `~/.claude/settings.json` mtime was unchanged.
- The plugin repo was unchanged.

## Deviations

| # | Deviation | Why |
|---|---|---|
| H-1 | No reinstall was needed. The plugin is installed from the directory marketplace and loads in place, so `plugin list` shows "Read from" the repo at 15ced5a ([plugin-list.txt](raw/rc3/plugin-list.txt)). `_find_claude_ancestor_pid` is present in the loaded `tools/agyctl.py`. | Directory marketplace. |
| H-2 | The config was reset first with the plugin's own `agyctl uninstall --data-dir …` under the fake registry ([reset-uninstall.json](raw/rc3/reset-uninstall.json)). It removed the 6 keys and the guard. | So that run (a) starts with "setup needed". The manifest had no `hkcu_env`. |
| H-3 | `AGYCTL_FAKE_REG_JSON` = `{"hkcu": {}, "hklm": {}}` | Stands in for a user without OS-level AGY_BIN (per brief). |
| H-4 | Leftover state from the RC2 round was **kept**: `last-restart.json` (16:53:13, reason "MCP server started before setup") and `session-timing.json` ([before](raw/rc3/last-restart-before.json)) | A real user coming from the RC2-D1 loop would have it too. It caused RC3-D1. |
| H-5 | Run (b) stopped for the one confirmation question (no pre-approval in a bare `resume`). Its output told the user to run `/antigravity-dev:antigravity-dev resume yes`, and run (c) did exactly that. | The intended `-p` consent path (SKILL.md). |

## Results

| Run | Result | Evidence | Claude cost |
|---|---|---|---|
| (a) Same session, slash command with R1/R2 + tests, consents pre-approved | **PASS (with RC3-D1)** | [a.jsonl](raw/rc3/a.jsonl), 5 turns. `ensure` → `consent_setup`; `setup`; `ensure` → **`restart_loop`** (expected `restart_claude`; see RC3-D1), `details.restart_loop: []`. `stale_mcp_servers` now lists **only this session's own** agy-MCP server: uv.exe 7080, python.exe 31636 and 28416, started 17:17:55–56Z, all under `test\nu\cfg\plugins\cache\…`. Other sessions' servers were **not** flagged, so the RC2-D1 fix works. `pending-req` **saved** R1/R2/tests and budget 3. **0 `dispatch_agy`, 0 new run records**, 0 denials, 0 AskUserQuestion. | $0.148 |
| (b) NEW `claude -p "/antigravity-dev:antigravity-dev resume"` | **PASS** | [b.jsonl](raw/rc3/b.jsonl), 8 turns, 31 s. `ensure` → **`{"ok": true, "actions": ["none"], "details": {}}`**. **`mcp_age_check`: "ok"**, inferred: `cmd_ensure` only emits the field when it is "skipped", and it was absent; the managed keys and `setup_utc` were present, so the check ran and found nothing stale. Then `security-check`, `summary` (no state), **`pending-req` found the saved plan**, `detect`. The skill stopped for the one confirmation: "To approve, run: `/antigravity-dev:antigravity-dev resume yes`". 0 denials, 0 dispatches. | $0.149 |
| (c) NEW `claude -p "/antigravity-dev:antigravity-dev resume yes"` | **PASS** | [c.jsonl](raw/rc3/c.jsonl), 39 turns, 157 s. `ensure` → `none`. The sequence was security-check → summary → pending-req → detect → **init-project** → state R1, R2, budget 3 → `pending-req --clear` → usage-snapshot → models (`gemini-4-hydrogen-low`) → quota-gate → preflight → brief → **`dispatch_agy` → `verify-run` immediately after** (`{"ok": true, "run_id": "20261210-222125-0dfd", "argv0": "…\bin\agy-guard.exe", "guard_active": true}`, rc 0) → state → usage-snapshot → quota-record → reap → preflight → audit-pack → Read ×3 → **`test`** (`python -m unittest discover -v`, exit 0, 2 tests) → **`verify` R1, R2** → outcome → log → state done → summary. The run record has **argv[0] = `…\bin\agy-guard.exe`**, finished, exit 0 ([run-record-0dfd.json](raw/rc3/run-record-0dfd.json)). Project commit `8876b25` ([git log](raw/rc3/project-git-log.txt), [TRACKER](raw/rc3/project-TRACKER.md)). **0 denials**, 0 AskUserQuestion. No agy or agy-guard left. `last-restart.json` was cleared after the successful `ensure`. | $0.337 |

**Run records created during the test:** exactly one, `20261210-222125-0dfd`, with argv[0] agy-guard.exe. **None used raw agy.EXE.**

**AskUserQuestion vs `--continue` replies.**
- AskUserQuestion: 0 in all runs. It is unavailable in `-p`; the skill instead stops and prints the exact re-invocation.
- `--continue` replies: 0.
- Approvals were given by re-invoking with `resume yes`, as instructed.

## Cost and quota

- **Claude: $0.634** (a $0.148 + b $0.149 + c $0.337; no `--continue`, so the totals are not cumulative).
- **agy:** 1 dispatch. `tasklist` was clean before and after.

| `agy usage --json` remaining | Before | After |
|---|---|---|
| Gemini Models, weekly | 0.9047 | 0.9043 |
| Gemini Models, 5h | 0.8188 | 0.8173 |
| Claude and GPT, weekly / 5h | 1.0 / 1.0 | 1.0 / 1.0 |

## Manual interventions (this round)

| # | Step | Trigger | U/A | Novice-solvable alone? |
|---|---|---|---|---|
| MI-1 | Slash command with requirements and pre-approved consents | README | U | Yes |
| MI-2 | Restart Claude Code, then `/antigravity-dev:antigravity-dev resume` | Restart after setup (reported as `restart_loop`, RC3-D1) | U | Yes. The message gives the exact command. The "loop" wording may confuse users, but the instruction is correct. |
| MI-3 | Approve the plan: `/antigravity-dev:antigravity-dev resume yes` | Confirmation (init + requirements + budget) | U (scope/cost approval) | Yes. The exact command is printed. |

## Defects / observations

- **RC3-D1 (minor): a stale `last-restart.json` from an earlier setup turns the first restart request of a new setup into `restart_loop`.**
  - Expected: `restart_claude` ("restart once") after a fresh setup.
  - Actual: `restart_loop` with empty `details.restart_loop`, because the persisted reason and env-snapshot hash from 16:53:13 matched.
  - Effect: only the wording. The run stopped correctly, and the next session proceeded.
  - Fix direction: invalidate or overwrite `last-restart.json` when `setup` runs (or when `setup_utc` is newer than `recorded_at`).
- **RC3-O1 (observation): `ensure` omits `mcp_age_check` unless it is "skipped".**
  - Emitting `"ok"` / `"not_applicable"` as well would make the evidence explicit.

## RC-D1 / RC2-D1 status

- **RC-D1 (guard bypass on first run): fixed in this scenario.**
  - The same session after setup does not dispatch (0 run records).
  - The first dispatch after the restart goes through agy-guard.exe.
  - `verify-run` confirms it (rc 0) right after the dispatch.
- **RC2-D1 (machine-wide MCP age check): fixed.**
  - Only this session's own MCP server was flagged, while other Claude Code sessions with agent-delegation were running.
  - The new session got `ensure` = `none`.
