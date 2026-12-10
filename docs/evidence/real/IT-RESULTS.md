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
