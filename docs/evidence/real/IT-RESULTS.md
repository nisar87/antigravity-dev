# Real integration test results (antigravity-dev at f4c0977)

- Date: 2026-12-10, Windows 11.
- Every test here is REAL: real agy 1.5.27 and the real Claude Code CLI. None of this is evidence of production readiness.
- Throwaway data lives under `<home>\.antigravity-dev\test\it-<n>\`. The real `~/.claude`, `~/.gemini`, PATH, environment variables and registry were not modified. The real `settings.json` mtime is 05:17, before the run started.
- Raw, redacted evidence is in [raw/](raw/).

## Results

| ID | Result | Key evidence | Claude cost |
|---|---|---|---|
| NU-1 New user | **BLOCKED (NEEDS_LOGIN)** | The fresh `CLAUDE_CONFIG_DIR` check `claude -p "Reply OK" --model haiku` printed `Not logged in · Please run /login` with rc=1 ([raw](raw/NU-1-login-check.txt)). The brief says not to copy credentials, so the NU tests stopped here. The install half of NU-1 (dependency behaviour, consents) was still exercised under LC. | $0 |
| NU-2 Plain dir | **BLOCKED (NEEDS_LOGIN)** | Needs a logged-in Claude in the NU config. | $0 |
| IT-14 SessionStart scope | **BLOCKED (NEEDS_LOGIN)** | Needs the NU-1 project and session. | $0 |
| IT-07 Seeded defect | **BLOCKED (NEEDS_LOGIN)** | Needs the NU-1 project. | $0 |
| IT-03 Cancel | **PASS** | The guard was started on a real 500×1 s count task with model `gemini-4-hydrogen-low`. At about 30 s the tree was guard 36988 → agy.exe 8216 → pwsh 30820 → python count.py 12064. `agyctl cancel it3` returned `ok:true` with 4 PIDs killed and `remaining_pids:[]`. The guard exited with 1 after 37.5 s. Afterwards `tasklist` showed no agy and no count.py process ([cancel](raw/IT-03-cancel.json), [tree](raw/IT-03-process-tree-before-cancel.txt)). | $0 |
| IT-04 Timeout | **PASS** | Same task with `AGY_GUARD_MAX_SECONDS=45`: exit **124** after 45.2 s. The guard printed `agy-guard: wall-clock limit reached, process tree terminated`. Afterwards there was no agy process and 0 count.py processes. | $0 |
| IT-05 Wrong model | **PASS (with defect D-2)** | A real dispatch with `--model gemini-4-doesnotexist-low` exited 1 after 5.9 s. agy printed `invalid model selection ... is not recognized as a known model or custom model in settings` and listed the available models, and also returned the error as a JSON `status:"ERROR"` result ([stdout](raw/IT-05-agy-stdout.json)). `quota-record --from-run` and `--stderr-file` both returned `event: invalid_model`, `pool: Gemini Models`, `next_model: gemini-4-hydrogen-high`, rc 0, and wrote no quota.json. `models --select` returned `gemini-4-hydrogen-medium` (complexity=normal, failures=0); with `--failures 1` it returned `gemini-4-carbon-medium`. The bad id is not in the ladder. | $0 |
| IT-08 Duplicate | **PASS** | Run A was a real long task on ws1. B on the same workspace exited **75** in 0.1 s with `another agy dispatch is already running`. C on a different workspace (default parallel=1) exited **75** in 0.1 s with `... (parallel limit reached)`. Neither B nor C started agy. `agyctl cancel it8a` left `remaining_pids:[]`. | $0 |
| LC Lifecycle (NU config, no login needed) | **PASS (with defects D-1, D-3)** | Full log: [LC-lifecycle.log](raw/LC-lifecycle.log). The final `settings.json` is `{"enabledPlugins": {}, "extraKnownMarketplaces": {}}` with no antigravity or agent-delegation entries. `installed_plugins.json` has `plugins: {}`. The project files remain. | $0 |

**Claude cost total: $0.00, 0 tokens.** The only `claude -p` call was the login check, and it was refused before any model call. No stream-json runs took place.

## Quota (`agy usage --json`, remaining fraction)

| Pool / bucket | Before | After |
|---|---|---|
| Gemini Models, weekly | 0.9506 | 0.9504 |
| Gemini Models, 5h | 0.8276 | 0.8267 |
| Claude and GPT, weekly | 1.0 | 1.0 |
| Claude and GPT, 5h | 1.0 | 1.0 |

Four real agy runs were made, one at a time, and `tasklist` was checked before each: IT-03, IT-04, IT-05 and IT-08 A. B and C never reached agy. See [usage-before](raw/usage-before.json) and [usage-after](raw/usage-after.json).

## LC / install observations (the NU-1 install half)

- `marketplace add <repo>` then `plugin install antigravity-dev@antigravity-dev` gave rc 0, but with this warning: `dependency "agent-delegation@agent-delegation-mcp" was not installed (no marketplace you have added lists it)`. `plugin list` then reported **`✘ failed to load`**.
  - This matches the README's ordering: step 2 adds the dependency marketplace.
- `marketplace add artcar12/agent-delegation-mcp` cloned from GitHub over HTTPS and **auto-installed the pending dependency** (`+ 1 dependency: agent-delegation`). Re-running install then reported "already installed". Both plugins were enabled.
- Consents and steps the user had to give: two `marketplace add` commands and one `plugin install`. The CLI asked no interactive consents. No agyctl setup ran, because there is no logged-in session to trigger the skill.
- `plugin update` reported: `read from its folder ... nothing to update`, already at 0.1.0. This is expected for a directory marketplace.
- `agyctl uninstall --data-dir <test>` returned ok, with `no setup manifest for this settings file; nothing to restore`. This is correct, since setup never ran in this config.
- `plugin uninstall`: `1 auto-installed dependency no longer needed: agent-delegation. Run claude plugin prune`.
- `plugin prune` (no `-y`) printed `Not a TTY — run claude plugin prune -y to remove.` with rc 0 and **removed nothing**.
- `marketplace remove agent-delegation-mcp` also uninstalled agent-delegation.
- `cfg/plugins/cache/{antigravity-dev,agent-delegation-mcp}` directories remain after everything is removed. That is Claude Code's cache; the plugin does not create it.

## Setup model selection (recorded)

`agyctl setup --data-dir <it-3>\data --settings <it-3>\settings.json` was run against a throwaway settings file to get a guard into a data dir `bin`, because the real data dir had none. It chose `AGY_MCP_MODEL=gemini-4-hydrogen-high` and set AGY_BIN, AGY_GUARD_FORCE_JSON=1, AGY_MCP_FATAL_PATTERNS, MCP_TIMEOUT and AGENT_MCP_QUOTA_CHECK_TIMEOUT, then reported `restart_required:true` ([raw](raw/IT-03-setup-throwaway-settings.json)). The direct guard tests used `gemini-4-hydrogen-low`, as the brief specifies.

## Test-harness deviation

agyctl's `cancel <run_id>` reads a run record from the agent-delegation runs dir. In these tests the guard was started directly, not through `dispatch_agy`, so [harness-launch.py](raw/harness-launch.py) wrote a minimal record (`run_id`, `pid`, `state`) into a test runs dir passed through `AGYCTL_RUNS_DIR`. The harness also passed `--dangerously-skip-permissions` to agy. Whether agent-delegation passes the same flags was not verified here.

## Manual interventions (novice: never configured MCP or Antigravity)

This section lists, in order, every point where a person who has never configured MCP or Antigravity would have to act, decide or understand something during install and first use.

**Source** says how each point is known:
- **O**: observed in this run (raw evidence linked above).
- **I**: inferred from the code at f4c0977, not exercised, because NU-1 was blocked by login (README, `SKILL.md`, `agyctl.py`).

**Kind:**
- **U**: unavoidable (authentication, consent, OS security).
- **A**: avoidable.

Function names refer to `plugins/antigravity-dev/bin/agyctl.py` unless another file is named. Nothing was changed.

| # | Step the human must take | Trigger | Src | Kind | For A: the change that removes it | Novice-solvable alone? |
|---|---|---|---|---|---|---|
| 1 | Install Claude Code itself and know what a "marketplace" is | Prerequisite | I | U | n/a | Needs the README. |
| 2 | Sign in to Claude (`/login`) | Fresh Claude config: `Not logged in · Please run /login` | O | U (auth) | n/a | Yes, the message names the next step. |
| 3 | Type `claude plugin marketplace add <path or git URL>` | README Install step 1 | O | U (consent to add a source) | n/a | Only if they know the URL. The README writes `<path or git URL>` and gives no real URL for the published repo. Fix: put the real git URL in `README.md`. |
| 4 | Type `claude plugin marketplace add artcar12/agent-delegation-mcp` **before** installing | The cross-marketplace dependency is not fetched by Claude Code | O | A (in part) | The README already orders it. The skill's own `consent_add_dependency_marketplace` action (`cmd_ensure` → `cmd_add_dependency_marketplace`) **can never fire**: without the dependency the plugin is `✘ failed to load`, so the skill and `ensure` never run. Fix options: (a) list agent-delegation-mcp as a second marketplace entry or a `source` in `.claude-plugin/marketplace.json`, if Claude Code then resolves it in one step; (b) at minimum, drop the dead action from `SKILL.md` Start step 1 and say so in the README. | **No.** If skipped, install prints rc 0 plus one warning line, and `plugin list` shows `✘ failed to load` with the right command. The novice only sees that if they run `plugin list` (defect D-3). |
| 5 | Type `claude plugin install antigravity-dev@antigravity-dev` | README step 3 | O | U (consent to install) | n/a | Yes. |
| 6 | Restart Claude Code / open a new session so the plugin and the agent-delegation MCP servers load | New plugin and MCP servers load at session start | I | U (Claude Code behaviour) | n/a. A README line "start a new `claude` session after install" would make it explicit. | Partly: the CLI prints "take effect at the next session start" only for in-place plugins. |
| 7 | Trust the project folder (workspace-trust dialog) on first `claude` in the project | Claude Code security | I | U (security) | n/a | Yes. |
| 8 | Know the slash name `/antigravity-dev:antigravity-dev [dir] <requirements>` | The short form `/antigravity-dev` does not resolve | I | A | Rename the skill or give the plugin a command so a short `/antigravity-dev` works (`plugins/antigravity-dev/skills/antigravity-dev/` → a `commands/antigravity-dev.md`, or a skill name that resolves short), or set `argument-hint` so the menu shows it. | Only from the README. |
| 9 | Have **Python** on PATH (not the Microsoft Store alias) | The hook (`hooks/hooks.json`) and every CTL call run `python …/agyctl.py`. README says Python is "installed for you on consent". | I | A | Chicken and egg: `WINGET_PACKAGES` lists Python, but `cmd_ensure` cannot run without Python, and `which_tool("python")` returns `sys.executable`, so Python is never reported as missing. On a clean Windows, `python` is the Store stub ("Python was not found; run without arguments to install from the Microsoft Store"); the hook fails silently (`\|\| exit 0`) and the skill's first Bash call fails. Fix: state Python as a hard prerequisite in `README.md` with the exact `winget install Python.Python.3.12` command, and add a first step to `SKILL.md` Start: "if the CTL command fails with *Python was not found*, tell the user to run …". | **No.** The Store-stub error does not mention this plugin. |
| 10 | Approve `consent_install_deps` (winget installs uv / Git / agy, accepting package and source agreements) | `cmd_ensure`: `uv`, `git` or `agy` missing | I | U (consent: licence agreements, software install) | n/a, but see #11 | Yes, Claude asks. |
| 11 | Possibly a UAC prompt or winget elevation during the installs | winget per-machine packages (Git) | I | U (OS security) | n/a | Mostly; the UAC prompt appears outside the Claude window. |
| 12 | **Restart after the installs** (new PATH) | winget updates PATH in the registry; the running Claude process and its children keep the old PATH, so `which_tool` probably still reports `agy`/`uv` missing | I (not exercised) | A | In `cmd_install_deps`, after a successful install, resolve the tool from the known install location (e.g. winget's `Links` dir, `%LOCALAPPDATA%\agy\bin`) and persist it, or have `cmd_ensure` read the user and machine PATH from the registry (read-only) when re-checking. At minimum, return a `restart_claude` action with the reason "PATH changed" after installs. | **No.** A re-run of `ensure` would ask again for consent to install something winget reports as installed. |
| 13 | agent-delegation's MCP servers need `uv` on PATH **at session start** | `.mcp.json` of agent-delegation: `"command": "uv"` | I | A (here) | Same as #12. Also: `cmd_ensure` should check that `mcp__plugin_agent-delegation_agy-wrapper__*` is reachable, which it cannot do from Python. `SKILL.md` Start step 1 should say "if dispatch_agy is not available, restart Claude Code". | **No.** Missing MCP tools show no message in `-p` mode. |
| 14 | **Sign in to agy** (Google account): `agy_login` → `cmd_login` opens a new console running interactive `agy`; the user signs in there, closes the window, and asks Claude to re-run | `cmd_ensure`: `agy models` failed | I | U (auth). The extra steps are A. | agy 1.5.27 has no login subcommand, so the plugin cannot shorten this. Make the instruction explicit: `cmd_login`'s note is only in JSON. `SKILL.md` should tell Claude to show the user these exact steps: "a new window opens; sign in with Google in the browser it opens; close the window; then type *continue*". | Partly. A bare agy console with no instructions is confusing. |
| 15 | Automatic `setup` changes the user's **global** `settings.json` (6 env keys, including `AGY_BIN` → guard, `AGY_GUARD_FORCE_JSON`) **without a consent question** | `cmd_ensure` calls `cmd_setup` whenever `setup_needed` | O (the throwaway setup run writes 6 keys) / I (no prompt) | A (consent missing, not an intervention) | Either ask first (new action `consent_setup` in `cmd_ensure`, listed in `SKILL.md`), or document it as part of the install consent. The README says five keys; setup writes six (`AGY_GUARD_FORCE_JSON` too). | The user is not told. It affects every other agent-delegation use (AGY_BIN now points at the guard). |
| 16 | **Restart Claude Code** and re-invoke the command | `restart_claude`: `AGY_BIN` not in the running session's env after setup | O (`restart_required:true`) | U with the current design. A if the env were passed per dispatch. | The restart is only needed because the env goes through `settings.json`. Removing it needs agent-delegation to accept `AGY_BIN` per call, which is an upstream change, so it is U for this plugin. Requests #12 and #16 could be merged into **one** restart by running installs and setup before asking. | Yes, Claude says so. Re-typing the long slash command is error-prone; the README could say "use `claude --continue` and type *resume*". |
| 17 | Consent to `init-project` (creates `.agent-runs/antigravity-dev/`) after `detect` shows stack and test command | `SKILL.md` Start step 3 | I | A | Merge into the requirements/budget confirmation (#18) as one question. | Yes. |
| 18 | Confirm requirements (R1..Rn) and iteration budget | `SKILL.md` Start step 4 | I | U (by design: user approval of scope and cost) | n/a | Yes. |
| 19 | Optional `lock-config` offer (UAC to unlock later) | `SKILL.md` Start step 4 | I | A (optional) | Offer only when asked, or after the first run; a novice cannot judge it. | **No.** "Lock config" means nothing to a novice. |
| 20 | Understand stop messages: quota block with reset time (exit 8), loop/no-progress (5), security-check failure (9), protected-file/state TAMPERED | Loop stop conditions | I | U (information) | Ensure each stop prints one plain next step (`references/stops-and-recovery.md`). `security-check` failures mention internal terms (guard, scrubbed env, git config keys). | Partly: quota is clear; security-check and TAMPERED are not. |
| 21 | Wrong model id / model unavailable | Invalid model or quota on a model | O (IT-05) | A | Handled automatically (`quota-record` → next model). The user sees nothing unless it fails; see D-2/D-4. | Yes (automatic). |
| 22 | Uninstall: run `python <plugin-dir>\bin\agyctl.py uninstall --data-dir <data-dir>` **before** `claude plugin uninstall` | README Uninstall | O (empty config) / I | A | A novice cannot find `<plugin-dir>` (git marketplace: a versioned path under `~/.claude/plugins/cache/...`) or `<data-dir>`. The README says "shown by `agyctl paths`", but `paths` from a terminal reports `~/.antigravity-dev`, while the skill used `${CLAUDE_PLUGIN_DATA}` (`~/.claude/plugins/data/antigravity-dev-antigravity-dev`). With the wrong dir, uninstall says "no setup manifest … nothing to restore" and **leaves the 6 env keys**. If `claude plugin uninstall` runs first, Claude Code may delete the plugin data dir with the manifest and backup, and `AGY_BIN` keeps pointing at a deleted guard, which breaks agent-delegation. Fix: make `cmd_uninstall` search both candidate data dirs (`data_dir` fallbacks) for a manifest; add an `uninstall` skill or slash command that runs it with the right `--data-dir`; print the exact command in `README.md`. | **No.** |
| 23 | `claude plugin prune` refuses in a non-TTY | D-1 | O | A | `README.md`: `claude plugin prune -y`, or note it is interactive. | Partly: the message names `-y`, but the README contradicts it. |
| 24 | Remove the dependency marketplace (`claude plugin marketplace remove agent-delegation-mcp`) | Not in the README uninstall list | O | A | Add it to the README uninstall steps, with a note "skip if you use agent-delegation yourself". | **No.** |
| 25 | Delete `<project>\.agent-runs\antigravity-dev\` by hand | README: left for the user | I | U (by design: keeps the user's records) | n/a | Yes. |

### Summary for a novice

- **Minimum unavoidable:** Claude sign-in (#2), marketplace and install consent (#3–5), folder trust (#7), winget/licence consent (#10–11), agy Google sign-in (#14), one restart after setup (#16), and the requirements/budget confirmation (#18).
- **Avoidable or unclear, worst first:**
  1. Python as a hidden prerequisite with a misleading Store-stub error (#9).
  2. The dependency marketplace must be added by hand, and the skill's own fallback for it can never run (#4).
  3. Uninstall paths a novice cannot find, which can leave `AGY_BIN` pointing at a deleted guard (#22).
  4. A probable second restart after the winget installs (#12/#13).
  5. Silent global settings change without consent (#15).
  6. The long slash name (#8).
  7. An unexplained agy console for sign-in (#14).

## Defects found (not fixed: evidence-only run)

- **D-1 (docs)**: README says `claude plugin prune` has no `-y` option.
  - Actual: in a non-TTY it refuses with `Not a TTY — run claude plugin prune -y to remove.`, rc 0, and removes nothing.
  - Expected: the uninstall instructions use `claude plugin prune -y`, or note that it is interactive.
  - Impact is low, because `marketplace remove agent-delegation-mcp` uninstalled the dependency anyway.
- **D-2 (agyctl quota-record)**: for `invalid_model` the `available` list holds only the first word of each display name.
  - Actual: `["Gemini","Gemini",...,"Orchestrator",...,"Claude",...]`, 20 entries.
  - Expected: model names such as `Gemini 4 Hydrogen (Low)` or ids.
  - Command: `agyctl quota-record --from-run it5 --model gemini-4-doesnotexist-low`.
- **D-3 (UX, install)**: after a zero-config `marketplace add` and `install`, the install exits rc 0 while the plugin is `✘ failed to load`.
  - The only signal is a warning line, so a new user who skips README step 2 gets a silently non-loading plugin.
  - This is Claude Code behaviour, but the plugin docs/marketplace could make the second marketplace step harder to miss.
- **D-4 (inconsistency, minor)**: the defaults disagree across three commands, so it is unclear which one the skill uses after an invalid-model failure:
  - `setup` and `quota-record next_model` default to `gemini-4-hydrogen-high`.
  - `models --select` (normal complexity) picks `gemini-4-hydrogen-medium`.
  - The ladder starts at `gemini-4-hydrogen-low`.

## Not covered

- NU-1 end-to-end (agy implements R1/R2, Claude verifies, tracker shows VERIFIED), NU-2, IT-14 and IT-07 all need a logged-in Claude in a fresh `CLAUDE_CONFIG_DIR`.
  - To unblock them, the user runs `claude` once with `CLAUDE_CONFIG_DIR=<home>\.antigravity-dev\test\it-1\cfg` and completes `/login`, then the run is repeated.
  - Alternatively, the supervisor decides to use an approved existing config.
