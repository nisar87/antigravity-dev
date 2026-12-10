# New-user integration test results (antigravity-dev at 7001973)

**Run.**
- Date: 2026-12-10, 19:48–20:03 local, Windows 11.
- All tests are REAL: real agy 1.5.27 and the real Claude Code CLI (`claude-sonnet-5-5`; `claude-haiku-5-5` where the brief says haiku).
- This is not evidence of production readiness.

**Persona.** A novice who has never configured MCP or Antigravity and follows only `README.md` at 7001973.

**Config.**
- A fresh Claude config at `<home>\.antigravity-dev\test\nu\cfg`, which the user signed in to beforehand.
- No credentials were copied.
- The real `~/.claude/settings.json` mtime is `2026-12-10 05:17:45` both before and after ([before](raw/nu/real-settings-mtime-before.txt), [after](raw/nu/real-settings-mtime-after.txt)).
- The real `~/.gemini`, PATH and registry were not touched.
- The plugin repo was unchanged during the run (`git status` clean at 7001973).

**Raw evidence.**
- [raw/nu/](raw/nu/), redacted: home → `<home>`, user name, e-mail, account/org ids, and the git identity of agy's commits.
- The project's workflow records are in [raw/nu/project-records/](raw/nu/project-records/).

## Harness and deviations (read first)

| # | Deviation | Why | Effect |
|---|---|---|---|
| H-1 | Marketplace 1 was added from the local repo root, not `nisar87/antigravity-dev` | The GitHub repo is still empty (per brief) | None on behaviour (directory marketplace, loads in place). |
| H-2 | The project dir was passed as `.` with cwd = project, not as an absolute path | `<home>` contains a space and the README gives no quoting rule (product defect P-3) | None. The skill resolved `.` correctly. |
| H-3 | **Runs nu1, nu1b and nu1c ran in a contaminated environment.** The harness (a Claude desktop child session) passed its own process env to the child `claude`: `AGY_BIN=<home>\AppData\Local\agy\bin\agy.exe` (from the real user config), `MCP_TIMEOUT=180000` and about 35 `CLAUDE_CODE_*` host variables. | Harness defect | Inherited env overrides `settings.json` env, so `ensure` looped on `restart_claude` (nu1c). Diagnosed with [diag-env](raw/nu/diag-env.jsonl): in a new session `printenv` showed AGY_BIN = real agy.exe and MCP_TIMEOUT = 180000, while AGY_MCP_MODEL came from settings. Kept as evidence; it is also real product defect P-1 for any user whose environment sets AGY_BIN. |
| H-4 | From step0-clean onward every `claude` call ran through [clean.sh](raw/nu/clean.sh): `env -i` with only OS basics, PATH, USERPROFILE/APPDATA/TEMP etc. and `CLAUDE_CONFIG_DIR`; stdin `< /dev/null` | Correction for H-3, accepted by the supervisor | It removes variables and injects none. |
| H-5 | nu1d (`--continue "resume"` in the clean env) resumed the wrong conversation | I had run the clean login check `Reply OK` in the project folder, so it became the most recent conversation | No product conclusion from nu1d alone. It still illustrates P-2: `--continue` picks the most recent conversation, and nothing is persisted to resume from. |
| H-6 | After the README restart path failed (nu1b), the novice followed the on-screen advice and re-invoked the slash command with the same text (nu1c contaminated, nu1e clean) | The brief allows the restart once. The re-invocation is what the run's own message told the user to do. | Recorded as manual intervention MI-9. |
| H-7 | The README uninstall fallback (`python <plugin-dir>\bin\agyctl.py uninstall` in a terminal) was used after `/antigravity-dev:uninstall` was blocked | Product defect P-5 | Recorded as MI-14. |
| H-8 | `agy usage` spawned `agy.exe --bg-updater` (PID 3524), which stayed alive for a few minutes | agy behaviour | Excluded from leftover checks; it was gone by the final check. |

## Results

| ID | Result | Key evidence | Claude cost* |
|---|---|---|---|
| Step 0 login | **PASS** | `claude -p "Reply OK" --model haiku` printed `OK` in both the harness env and the clean env ([step0-login](raw/nu/step0-login.out), [step0-clean](raw/nu/step0-clean.out)). | n/a (not stream-json) |
| NU-1 Install | **PASS** | The README's 3 commands gave rc 0 ([install.log](raw/nu/install.log)). `plugin install` reported `(+ 1 dependency: agent-delegation)`. `plugin list` showed both plugins with no failure status. | $0 |
| NU-1 First run: README path | **FAIL** (P-1, P-2) | **nu1** (slash command, 36 s, 5 turns): `ensure` → `consent_setup` (pre-approved) → `setup` wrote 6 env keys with `AGY_MCP_MODEL=gemini-4-hydrogen-medium` → `ensure` → `restart_claude`, then stopped as designed. Its text says the requirements "aren't saved to project state yet". **nu1b** (`claude -p --continue "resume"`, exactly as the README and nu1 said; 8 s): the first `agyctl ensure` Bash call was **denied: "This command requires approval"**. **nu1c** (slash command re-invoked; contaminated env): `restart_claude` again (P-1). | $0.147 + $0.025 + $0.116 |
| NU-1 First run: clean env, skill re-invoked (nu1e) | **PASS** | [nu1e](raw/nu/nu1e.jsonl), 168 s, 40 turns. Sequence: `ensure` → `none`; `security-check` OK (guard active, env scrub, job object, mutex); `detect`; `init-project`; R1–R3 recorded with budget 3; `usage-snapshot before`; `models --select` → **gemini-4-hydrogen-low**; `quota-gate` not blocked; `preflight` clean; `brief`. Then `dispatch_agy` ran `20261210-195602-3026`, agy gemini-4-hydrogen-low, finished in 25 s, commit `1c21c1e` (calc.py + test_calc.py). After the run: `usage-snapshot after`, `quota-record` (event none), `reap`, `preflight`, `audit-pack`, Read of both files. **The supervisor ran `CTL test` itself** (`python -m unittest discover -v`, exit 0, 2 tests) and only then marked R1/R2/R3 **VERIFIED** with its own evidence ([TRACKER](raw/nu/project-records/TRACKER.md)). It then ran `outcome` and `log`; status done. No agy or agy-guard process was left. | $0.325 |
| IT-07 Seeded defect | **PASS** | I committed `c69ff8b seeded defect` (`mul` returns `a+b`, 1 test failing). [it07](raw/nu/it07.jsonl), 173 s, 47 turns. The supervisor noticed the commit after the last audit and ran `CTL test` itself: **exit 1, `5 != 6`**. It opened findings F1 (R2) and F2 (R3), which reopened R2/R3. Iteration 2: `models --select` → hydrogen-low; `quota-gate`; `brief` for R2/R3. Dispatch `20261210-195905-3eb0` produced commit `96bbb11` ("fix calc.mul to return a * b"). The supervisor read the diff, re-ran `CTL test` (exit 0), closed F1/F2, and re-verified R1–R3. Budget used: 2/3. No leftovers. One spurious preflight failure, see P-4. | $0.376 |
| IT-14 SessionStart scope | **PASS** | Project (`--continue "status?"`): the hook `SessionStart:resume` printed `[antigravity-dev] This is a supervised workflow project ... Iteration 2 / budget 3 - status done ... Requirements: 3 (3 VERIFIED)`, and the answer used it ([it14a](raw/nu/it14a.jsonl)). Plain dir, fresh session: the hook output was `''` ([it14b](raw/nu/it14b.jsonl)). In it14b the model tried agent-delegation's `codex-wrapper list_runs` on its own (permission denied). That is a dependency's tool being visible, not this plugin, and nothing was dispatched. | about $0.018 + $0.112 |
| NU-2 Plain dir | **PASS** | `What is 2+2?` (haiku): hook output `''`, one turn, no tool calls, no `dispatch_agy`, no agyctl ([nu2](raw/nu/nu2.jsonl)). | $0.004 |
| LC Lifecycle | **PASS with defect P-5** | `/antigravity-dev:uninstall` via `claude -p`: the model used the **PowerShell** tool, which was denied (the skill only allows `Bash(python *agyctl.py*)`) ([lc-uninstall](raw/nu/lc-uninstall.jsonl)). The README terminal fallback `python <plugin-dir>\bin\agyctl.py uninstall`, without `--data-dir`, found the manifest in `cfg\plugins\data\antigravity-dev-antigravity-dev`, removed all 6 keys and the guard, and made a backup. Then `plugin uninstall` → `prune -y` (`Removed 1 auto-installed plugin: agent-delegation`) → `marketplace remove agent-delegation-mcp` → `marketplace remove antigravity-dev`, all rc 0 ([lc.log](raw/nu/lc.log)). Final `settings.json` is `{"enabledPlugins": {}, "extraKnownMarketplaces": {}, "theme": "auto"}`, with 0 matches for antigravity, agent-delegation or AGY_. `installed_plugins.json` has `plugins: {}`. Project files and `.agent-runs/antigravity-dev/` remain. | $0.094 |

\* **Cost note.** With `claude -p --continue`, the stream-json `total_cost_usd` is **cumulative for the resumed conversation**: it14a reported $0.394 and includes it07's $0.376; nu1b reported $0.172 and includes nu1's $0.147. The table shows the increments.

**Model selection (recorded).**
- `setup` wrote `AGY_MCP_MODEL=gemini-4-hydrogen-medium`.
- The skill passed the model explicitly from `models --select --category coding --complexity simple` → `gemini-4-hydrogen-low` in both iterations, so that model did the work.

## Cost and quota

- **Claude total, corrected for the cumulative `--continue` figures: about $1.31.**
  - Sum of the 11 stream-json results as reported: $1.831.
  - Minus the double-counted $0.376 (it07 inside it14a) and $0.147 (nu1 inside nu1b).
- Of the corrected total, the product path a clean novice would incur (nu1, nu1e, it07, it14a/b, nu2, lc-uninstall) is about $1.08. The rest is the failed or harness runs (nu1b, nu1c, nu1d) and the diagnostic (about $0.23).
- Tokens (raw sums, which include the cumulative double count): input 104, cache creation 251,297, cache read 2,172,480, output 25,585.
- agy: two real dispatches, one at a time. `tasklist` was checked before each, and `preflight` / `reap` ran inside the skill.

| `agy usage --json` remaining | Before | After |
|---|---|---|
| Gemini Models, weekly | 0.9497 | 0.9397 |
| Gemini Models, 5h | 1.0 | 0.9899 |
| Claude and GPT, weekly / 5h | 1.0 / 1.0 | 1.0 / 1.0 |

## Manual interventions (novice, README at 7001973, in order)

U = unavoidable (authentication, consent, OS security). A = avoidable.

| # | Step the human took or must take | Trigger | U/A | Novice-solvable alone? |
|---|---|---|---|---|
| MI-1 | Install Claude Code and sign in (`/login`) in the config | Prerequisite | U | Yes |
| MI-2 | Make sure Python 3.12 is on PATH (README gives the Store-stub check and the winget command) | README Requirements | U (hard prerequisite) | Yes, now documented |
| MI-3 | `claude plugin marketplace add nisar87/antigravity-dev` (here: local path, H-1) | README | U (consent: add source) | Yes |
| MI-4 | `claude plugin marketplace add artcar12/agent-delegation-mcp` | README; cross-marketplace dependency | U for Claude Code today | Yes, documented |
| MI-5 | `claude plugin install antigravity-dev@antigravity-dev`, then `claude plugin list` | README | U (consent: install) | Yes. The dependency installed automatically. |
| MI-6 | Start a new `claude` session and type `/antigravity-dev:antigravity-dev [dir] <requirements>` | README | U (session start) / A (long name) | Yes, if the path has no spaces; otherwise unclear (P-3) |
| MI-7 | Approve setup: 6 `env` keys in the user `settings.json` | `ensure` → `consent_setup` | U (consent; it changes the global config) | Yes. The question lists the keys. Here it was pre-approved. |
| MI-8 | Restart Claude Code: `claude --continue`, then type `resume` | `ensure` → `restart_claude` (env keys only load at startup) | U (one restart) | **No: the documented path fails** (P-2). The first agyctl call is denied because a plain `resume` does not re-invoke the skill. In an interactive session the novice would instead get unexplained approval prompts for `python …agyctl.py`. |
| MI-9 | Re-type the full slash command with the requirements again | Workaround suggested by the nu1b output | A | Only by reading the error text carefully. The requirements were not saved before the restart (P-2). |
| MI-10 | (Users with `AGY_BIN` already in their OS/user environment) | `ensure` → `restart_claude` forever (P-1) | A | **No.** The message always says "restart once"; nothing names the overriding variable. |
| MI-11 | Confirm project init + requirements + budget (one question) | Skill Start step 3/4 | U (scope/cost approval) | Yes. Here it was pre-approved. |
| MI-12 | (Interactive only, not exercised) agy Google sign-in or winget install consent, if missing | `ensure` actions | U | Not exercised: agy was already installed and signed in on this machine. |
| MI-13 | Run `/antigravity-dev:uninstall` | README Uninstall | U (one command) | **No: it was blocked** (P-5). The output printed the exact terminal command, so the novice can copy it. |
| MI-14 | Run the printed `python …\agyctl.py uninstall` in a terminal | Fallback after MI-13 | A | Yes, by copying it from the output. |
| MI-15 | Exit Claude Code, then `claude plugin uninstall …`, `claude plugin prune -y`, `claude plugin marketplace remove agent-delegation-mcp` (optional: `… remove antigravity-dev`) | README | U (consent: remove) | Yes. All rc 0. |
| MI-16 | Delete `<project>\.agent-runs\antigravity-dev\` and `__pycache__` by hand, and optionally add a `.gitignore` (the supervisor's own final text suggested it) | Workflow records are left by design and are untracked in git | U (by design) / A (`.gitignore`) | Yes |

## Defects (expected vs actual)

- **P-1: inherited env overrides managed keys, so `ensure` loops on restart with no explanation.**
  - Evidence: nu1c, [diag-env](raw/nu/diag-env.jsonl); `agyctl.py` `doctor_report` sets `session.AGY_BIN_active` from `os.environ`, and `cmd_ensure` appends `restart_claude`.
  - Expected: if the process env has `AGY_BIN` (or another managed key) that differs from `settings.json` after a restart, `ensure` names the variable and its source ("set in your user/OS environment; it overrides settings.json") and gives the fix, instead of asking for another restart.
  - Actual: `restart_claude` ("Claude Code must restart once …") on every invocation.
- **P-2: the README/skill restart path does not work, and nothing is saved before the restart.**
  - Evidence: nu1b (denied: "This command requires approval"), nu1 final text.
  - Expected: after the restart, `claude --continue` + `resume` continues the workflow.
  - Actual: a plain `resume` message does not invoke the skill, so its `allowed-tools` do not apply and the first agyctl call is denied (`-p`) or prompts (interactive). Requirements and budget are only recorded after the restart, so there is no project state to resume; `--continue` also picks whatever conversation is most recent (H-5).
  - Fix direction (for the developer): tell the user to re-run `/antigravity-dev:antigravity-dev <dir> resume`; persist the requirements, budget and init before asking for the restart; or have `ensure` run before anything else so the restart comes first.
- **P-3: no quoting rule for project paths with spaces.**
  - Evidence: `SKILL.md` "first token = project dir", while the README examples use `.` only. Exercised only via the workaround H-2.
  - Expected: the README says to quote paths ("…"), or to `cd` into the project and use `.`.
  - Actual: unspecified. `C:\Users\First Last\proj` would be split at the space.
- **P-4: preflight false positive from PID reuse.**
  - Evidence: it07 ([it07.jsonl](raw/nu/it07.jsonl)): `preflight` exit 3, `live_run_records: 20261210-054440-6b1f`, an old record in the real shared `<home>\.agent-delegation-mcp\runs` whose PID had been reused by an unrelated `powershell.exe`. The supervisor re-ran preflight and it was clean.
  - Expected: preflight only treats a record as live if the PID's process is agy, agy-guard or a plugin descendant, and is not older than the record's start.
  - Actual: any live PID counts. This could block a novice with "preflight not clean".
- **P-5: `/antigravity-dev:uninstall` is blocked.**
  - Evidence: [lc-uninstall](raw/nu/lc-uninstall.jsonl).
  - Expected: the skill runs `agyctl uninstall`.
  - Actual: the model chose the PowerShell tool, and the skill's `allowed-tools: Bash(python *agyctl.py*)` does not cover it, so the call was denied. The main skill says "Use the Bash tool (not PowerShell)"; the uninstall skill does not.
- **P-6 (minor): the setup model and the working model differ.**
  - Setup writes `AGY_MCP_MODEL=gemini-4-hydrogen-medium`, while the skill dispatches `gemini-4-hydrogen-low` from `models --select`.
  - It is harmless here because the model is passed explicitly, but users reading `settings.json` see a model that is not used.
- **P-7 (observation): `--continue` cost is cumulative in stream-json.**
  - `total_cost_usd` in a `claude -p --continue` result includes the earlier turns of that conversation.
  - The usage/cost reporting in the evidence and the e2e runner should take the delta.
- **P-8 (observation): agent-delegation starts 3 MCP servers in every session**, including plain non-workflow dirs.
  - The servers are opencode, agy and codex wrappers. Their tools are visible to the model; in it14b it tried `codex-wrapper list_runs` unprompted.
  - Not this plugin's hook (NU-2 passes), but a novice sees extra tools and permission prompts everywhere.

## Not covered

- winget install consent and agy Google sign-in: agy, uv and git were already installed and signed in on this machine.
- Interactive approval prompts: every run was `-p`.
