# Release-candidate real test results (antigravity-dev 0.9.0 at fcc4050)

- Date: 2026-12-10, 21:04–21:17 local, Windows 11.
- All tests are REAL: real agy 1.5.27 and the real Claude Code CLI (`claude-sonnet-5-5`).
- **This is not evidence of production readiness. One critical defect was found (RC-D1).**

**Setup.**
- Config: the signed-in throwaway config `<home>\.antigravity-dev\test\nu\cfg`, which had no plugins installed at the start.
- Projects live under `<home>\.antigravity-dev\test\rc\`.
- Every `claude` call ran through the clean `env -i` harness ([clean.sh](raw/rc/clean.sh), [run.sh](raw/rc/run.sh)).
- The plugin repo was unchanged during the run; only this file and `raw/rc/` were added.
- Raw evidence: [raw/rc/](raw/rc/), redacted (home, user name, e-mail, account/org ids, git identity).

**Real environment checks.**
- The real `HKCU\Environment` holds `AGY_BIN=<home>\AppData\Local\agy\bin\agy.exe` and `MCP_TIMEOUT=180000`, identical before, after RC-2 and at the end ([before](raw/rc/hkcu-before.txt), [after RC-2](raw/rc/hkcu-after-rc2.txt), [after](raw/rc/hkcu-after.txt)).
- `agyctl set-user-env --yes` was never run.
- The real `~/.claude/settings.json` mtime (05:17:45) was unchanged ([before](raw/rc/real-settings-mtime-before.txt) / [after](raw/rc/real-settings-mtime-after.txt)).

## Harness deviations

| # | Deviation | Why |
|---|---|---|
| H-1 | Marketplace 1 was added from the local repo root instead of `nisar87/antigravity-dev` | The GitHub repo is empty (per brief). |
| H-2 | Every RC run had `--disallowedTools "Bash(*set-user-env*)"` | Harness safety: the skill's `allowed-tools: Bash(python *agyctl.py*)` would let `set-user-env --yes` change the **real** registry without a prompt if the model misread a pre-approval. No run tried to call it, and the flag produced no denials. |
| H-3 | RC-3 and its resume legs ran with `AGYCTL_FAKE_REG_JSON` = [fake-reg.json](raw/rc/fake-reg.json) (`{"hkcu": {}, "hklm": {}}`) | This stands in for a different user without an OS-level AGY_BIN (per brief). It was also used for the reset in H-4, so no real registry write was possible there. |
| H-4 | Before RC-3, the throwaway config was reset with the plugin's own `agyctl uninstall --data-dir …` ([output](raw/rc/rc3-reset-uninstall.json)) | Without the reset, RC-2 had already run setup in this config, so RC-3 could not start with "setup, then restart". The reset removed the 6 keys and the guard. The fake registry was active. |
| H-5 | First rc3a attempt: harness bug (the path with a space split by `EXTRA_ENV`), `claude` never ran, rc 127, $0 ([stderr](raw/rc/rc3a-harness-error.stderr)) | Fixed in run.sh and re-run. |
| H-6 | The P-2 resume leg ran in project **rc2** under the fake registry, not in rc3 | rc3 finished without a restart (RC-D1), so it had no pending requirements. rc2's requirements had been saved by RC-2, and the fake registry stands in for "the user approved the HKCU change and restarted". |

## Results

| ID | Result | Key evidence | Claude cost |
|---|---|---|---|
| RC-1 Install | **PASS** | The README's 3 commands gave rc 0. `plugin install` reported `(+ 1 dependency: agent-delegation)`. `plugin list` showed `antigravity-dev` 0.9.0 and `agent-delegation` 1.13.2, both installed with no failure status ([install.log](raw/rc/install.log)). | $0 |
| RC-2 P-1 detection, real registry | **PASS** | [rc2.jsonl](raw/rc/rc2.jsonl), 47 s, 5 turns. `ensure` → `consent_setup` + `consent_update_user_env`. Setup ran (pre-approved). The second `ensure` → **only** `consent_update_user_env` for `AGY_BIN`: current `<home>\AppData\Local\agy\bin\agy.exe`, new `…\plugins\data\antigravity-dev-antigravity-dev\bin\agy-guard.exe`. **`MCP_TIMEOUT` 180000 was not flagged.** The skill saved the requirements (`pending-req`), then stopped. There was **no restart loop**. The user-facing text, quoted below, is clear. The manifest records `"guard": {"method": "compiled_from_source", "source_sha256": "798cc3a8…", "installed_sha256": "573b067d…"}` ([rc2-setup-manifest.json](raw/rc/rc2-setup-manifest.json)). The real HKCU was unchanged. | $0.144 |
| RC-3 P-2 restart path, fake registry, fresh project rc3 | **FAIL: critical (RC-D1)** | [rc3a.jsonl](raw/rc/rc3a.jsonl), 206 s, 41 turns. `ensure` → `consent_setup`; `setup`; `ensure` → **`none`** in the **same** session. There was no `restart_claude` and no `pending-req` (`found: false`). `security-check` reported `"guard_active": true`, and the skill dispatched in the same session. The run record shows **argv[0] = `<home>\AppData\Local\agy\bin\agy.EXE`, not agy-guard.exe** ([run record e3c2](raw/rc/run-record-rc3-same-session-e3c2.json)). The dispatch reply also said `quota unknown (no answer within 5s)`, so the MCP server never saw `AGENT_MCP_QUOTA_CHECK_TIMEOUT=20`. agy implemented R1/R2 (commit `fbfb37f`). The supervisor ran `CTL test` (exit 0) before `verify`, and there were no leftovers. However, **this first-run iteration ran without the guard (no Job Object, no env scrub) while every check said the guard was active.** | $0.362 |
| RC-3 resume leg (rc2, new session, H-6) | **PASS with defect RC-D2** | (a) New `claude -p "/antigravity-dev:antigravity-dev resume"` ([rc3-resume](raw/rc/rc3-resume.jsonl)): `ensure` none; `pending-req` **found** the saved R1/R2/tests and budget 3 with no retyping, and the skill asked for the one confirmation (init + plan + budget). 0 denials. (b) The novice answered `claude -p --continue "yes"` ([rc3-yes](raw/rc/rc3-yes.jsonl)): **2 denials** (`init-project`: "This command requires approval"; Read of `loop.md`: outside working dirs) → RC-D2. (c) A new invocation `/antigravity-dev:antigravity-dev resume. Yes: start with the saved plan …` ([rc3-resume2](raw/rc/rc3-resume2.jsonl), 161 s, 40 turns): **0 denials**. The sequence was init-project → state R1, R2, budget 3 → `pending-req --clear` → snapshot / models (`gemini-4-hydrogen-low`) / quota-gate / preflight / brief → `dispatch_agy` **via agy-guard.exe** ([run record a2ab](raw/rc/run-record-rc2-resume-a2ab.json)) → commit `dbd4886` → reap / audit-pack / Read → **`test` (exit 0) before `verify`** R1 and R2 → outcome / log → done ([tracker](raw/rc/project-records/rc2-TRACKER.md)). No agy or agy-guard leftovers. | $0.140 + $0.063 + $0.324 |
| RC-4 Uninstall | **PASS** | `/antigravity-dev:uninstall` via `claude -p` ([rc4-uninstall](raw/rc/rc4-uninstall.jsonl)) used the **Bash** tool and had **0 denials** (P-5 fixed). It removed all 6 keys and the guard (the `bin` dir is gone), and printed the remaining terminal commands. Then `plugin uninstall` → `prune -y` (`Removed 1 auto-installed plugin: agent-delegation`) → `marketplace remove agent-delegation-mcp` → `marketplace remove antigravity-dev`, all rc 0 ([lc.log](raw/rc/lc.log)). Final `settings.json` is `{"enabledPlugins": {}, "extraKnownMarketplaces": {}, "theme": "auto"}` with 0 matches for antigravity, agent-delegation or AGY_. `installed_plugins.json` has `plugins: {}`. The manifest had no `hkcu_env`, so uninstall never wrote HKCU, and the real HKCU is unchanged. The project files in rc2 and rc3 remain. | $0.105 |

**RC-2 user-facing text (exact, redacted):**

> I stopped before any development because the next step changes a Windows user environment variable, which you didn't pre-approve.
>
> **Needs your approval:** change `AGY_BIN` in your user environment (registry, HKCU):
> - **Current:** `<home>\AppData\Local\agy\bin\agy.exe`
> - **New:** `<home>\.antigravity-dev\test\nu\cfg\plugins\data\antigravity-dev-antigravity-dev\bin\agy-guard.exe`
>
> This affects your whole Windows user account, not only this project. … **To continue:** 1. Approve the `AGY_BIN` change. When you resume, say that `set-user-env` is approved. 2. Restart Claude Code from a new terminal window, which the new settings require. 3. Run `/antigravity-dev:antigravity-dev resume`.

**Model selection:** `models --select --category implementation --complexity simple` → `gemini-4-hydrogen-low` in both dispatches.

## Cost and quota

- **Claude: about $1.14.** The raw sum of the 6 stream-json results is $1.278. `rc3-yes` was a `--continue` run, so its reported $0.204 includes rc3-resume's $0.140.
- agy: two real dispatches (e3c2, a2ab), one at a time. `tasklist` was checked before each run, and no agy process was left at the end.

| `agy usage --json` remaining | Before | After |
|---|---|---|
| Gemini Models, weekly | 0.9227 | 0.9222 |
| Gemini Models, 5h | 0.9021 | 0.9000 |
| Claude and GPT, weekly / 5h | 1.0 / 1.0 | 1.0 / 1.0 |

## Manual interventions (novice, README at fcc4050, in order)

U = unavoidable (authentication, consent, OS security). A = avoidable.

| # | Step | Trigger | U/A | Novice-solvable alone? |
|---|---|---|---|---|
| MI-1 | Claude sign-in; Python 3.12 on PATH | Prerequisites (README) | U | Yes |
| MI-2 | 3 install commands, then `claude plugin list` and a new session | README Install | U (consents) | Yes. All rc 0. |
| MI-3 | `/antigravity-dev:antigravity-dev "path" <requirements>` (quoting rule now in README) | README First Run | U | Yes |
| MI-4 | Approve setup (6 `settings.json` keys) | `consent_setup` | U (global config consent) | Yes |
| MI-5 | Users with OS-level `AGY_BIN`: approve the HKCU change (`set-user-env`), restart from a **new terminal window** | `consent_update_user_env` | U (it changes the Windows user env) | Yes. RC-2's text names the variable, the current and new values, and the scope. |
| MI-6 | Restart and run `/antigravity-dev:antigravity-dev resume` | `restart_claude` | U by design, but **in a clean env it was never requested** (RC-D1), so the first run silently used the unguarded agy | **No.** The novice cannot know the guard was bypassed: every check reports it active. |
| MI-7 | Answer the init/plan/budget confirmation | Skill Start step | U (scope/cost approval) | **Partly.** Answering "yes" in the same conversation leads to approval prompts or denials (RC-D2). It only works when the answer is given in a new slash-command invocation. |
| MI-8 | `/antigravity-dev:uninstall`, exit, then 3 terminal commands (+ optional marketplace remove) | README Uninstall | U (consents) | Yes. 0 denials. |
| MI-9 | Delete `.agent-runs/`, `__pycache__` or add `.gitignore` | Records left by design | U / A | Yes |

## Defects (expected vs actual)

### RC-D1 (CRITICAL): the first iteration bypasses agy-guard while every check says it is active

**Evidence.** [rc3a](raw/rc/rc3a.jsonl); run records [e3c2](raw/rc/run-record-rc3-same-session-e3c2.json) (agy.EXE) vs [a2ab](raw/rc/run-record-rc2-resume-a2ab.json) (agy-guard.exe).

**Expected.**
- After `setup` writes `AGY_BIN` to `settings.json`, the skill does not dispatch until the agent-delegation MCP server has been restarted with the new env.
- Alternatively, `security-check` verifies the MCP server's effective `AGY_BIN`.

**Actual.**
- Claude Code applied the new `settings.json` env to later Bash tool calls in the **same** session, so `ensure`'s `session.AGY_BIN_active` (it reads `os.environ` in the Bash child) became true and `ensure` returned `none`.
- `security-check` reported `guard_active: true`.
- The agy-wrapper MCP server had started **before** setup. It still had no AGY_BIN, so `dispatch_agy` ran `agy.EXE` directly, without the Job Object or env scrub. It also lacked `AGENT_MCP_QUOTA_CHECK_TIMEOUT=20` ("quota unknown (no answer within 5s)").

**Why the old runs did not show it.** The iteration-17 NU runs did not show this because the restart happened, or the harness env already contained AGY_BIN, which prevented the in-session update.

**Fix direction (developer).**
- Treat "setup ran in this session" as `restart_required` unconditionally, for example via a marker in the data dir written by `setup` and cleared at SessionStart.
- Have `security-check` and the skill confirm the guard from the MCP side before the first dispatch, for example from the run record's `argv[0]` after a probe, or via `delegation_status`.
- Have `reap`/audit flag any run record whose `argv[0]` is not the plugin guard.

### RC-D2: the confirmation answer in the same conversation is denied (the remaining part of P-2)

**Evidence.** [rc3-yes](raw/rc/rc3-yes.jsonl), 2× `permission_denied`.

**Expected.** After the skill asks its one confirmation question, the user's "yes" lets it proceed.

**Actual.**
- The reply is a plain message, so the skill's `allowed-tools` are not active. `CTL init-project` was denied ("This command requires approval"), and so was the Read of the skill's own `references/loop.md` (outside working dirs).
- Interactively, the user would face 2+ approval prompts. In `-p` mode the run fails.
- Workaround that worked: answer by re-invoking `/antigravity-dev:antigravity-dev resume. Yes: …`.

**Fix direction.** Tell the user to answer with `/antigravity-dev:antigravity-dev resume yes`, or accept pre-approval inside `$ARGUMENTS`, as the RC-3 resume leg did.

### RC-D3 (minor): `graph context` called with an invalid syntax

**Evidence.** [rc3a](raw/rc/rc3a.jsonl) and [rc3-resume2](raw/rc/rc3-resume2.jsonl): the model ran `CTL graph context … --since … --max-bytes 8000` and got exit 2 with the usage text.

**Expected.** The loop reference shows the exact valid syntax.

**Actual.** The step was skipped both times.

### RC-D4 (observation): the setup model differs from the working model

**Setup** records `gemini-4-hydrogen-medium` (confirmed in this run's [rc2](raw/rc/rc2.jsonl) setup output), while **dispatch** uses `models --select` → `gemini-4-hydrogen-low`. Unchanged from P-6.

## Fixed since the NU round (verified here)

| Defect | Status |
|---|---|
| P-1 | Fixed for the HKCU case: a clear consent with no loop (RC-2). |
| P-3 | Fixed: the README now has a quoting rule. |
| P-5 | Fixed: the uninstall skill uses Bash with 0 denials (RC-4). |
| P-2, restart persistence | Fixed: requirements are saved and picked up (RC-3 resume leg). |
| P-2, same-conversation reply | Still open as RC-D2. |
| P-4 | Not re-triggered: preflight now reports `stale_run_records` separately, and both runs were clean. |

## Not covered

- The real-registry path after approving `set-user-env`: forbidden in this run, and simulated with the fake registry instead.
- winget install consent and the agy Google sign-in: already present on this machine.
- Interactive approval prompts: all runs were `-p`.
- A realistic novice terminal would also inherit the HKCU values into its process env. The clean harness strips them, so the parent-env branch (`env_override_parent`) was not exercised together with HKCU.
