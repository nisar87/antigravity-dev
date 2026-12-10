# antigravity-dev (Claude Code plugin marketplace)

A supervised development workflow for Windows: **Claude** plans, briefs and independently audits; **Google
Antigravity** (`agy` CLI, driven through the `agent-delegation` plugin) is the only developer. A small C# launcher
(`agy-guard.exe`) puts every agy run in a Windows Job Object with a scrubbed environment, so cancel/timeout really
kill the whole process tree; `agyctl.py` (Python stdlib only) does setup, quota gating, state, loop detection and
audit packs deterministically.

Status: development build, audited by a supervisor session. **Not production-ready.** Real-agy integration tests are
pending (see `docs/INTEGRATION-TESTS-PENDING.md`).

## Requirements

Windows 10/11, Claude Code, and **Python 3.12** on PATH (the one hard prerequisite).
If `python --version` prints `Python was not found; run without arguments to install from the Microsoft Store`,
that is the Windows Store stub — install Python 3.12 first:

```powershell
winget install -e --id Python.Python.3.12
```

uv, Git, and the Antigravity CLI (`agy`) are installed for you on consent if missing. A Google account signed in to agy is required.

## Install

```powershell
claude plugin marketplace add nisar87/antigravity-dev   # or a local path to this repo
claude plugin marketplace add artcar12/agent-delegation-mcp
claude plugin install antigravity-dev@antigravity-dev
```

The second command is needed because Claude Code does not fetch a cross-marketplace dependency's marketplace by
itself (verified, `docs/evidence/clean-install.md`).
Check: `claude plugin list` shows both plugins enabled. Start a new `claude` session so the plugin and MCP servers load.

Then, inside Claude Code, in your project:

```
/antigravity-dev:antigravity-dev ["project path"] <requirements | resume>
```

Example:

```
/antigravity-dev:antigravity-dev . Build a CLI calculator with unit tests
```

If your project path contains spaces, wrap it in double quotes (`"C:\Users\First Last\proj"`), or `cd` into the project and pass `.`.
(The short form `/antigravity-dev` does not resolve to the skill in Claude Code 2.1.337.)
On first use the command runs `agyctl ensure` and asks you only for what is missing: consent to install missing
dependencies with winget, agy sign-in, consent to add six `env` keys to your user `settings.json` (`AGY_BIN`,
`AGY_MCP_MODEL`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`, `MCP_TIMEOUT`, `AGY_MCP_FATAL_PATTERNS`, `AGY_GUARD_FORCE_JSON`;
backup + manifest kept in the plugin data dir), consent to update any conflicting user environment variables in
`HKCU\Environment` (`agyctl set-user-env --yes`), and one Claude Code restart: restart Claude Code and run
`/antigravity-dev:antigravity-dev resume` (which re-invokes the skill so its allowed tools apply; your requirements
and budget are saved before the restart).
Then it confirms your project init, requirements, and iteration budget in one question and runs the loop while you
watch. It never runs unattended or on a schedule.

## Uninstall

Run `/antigravity-dev:uninstall` inside Claude Code (or `python <plugin-dir>\bin\agyctl.py uninstall` in a terminal),
then exit Claude Code and run:

```powershell
claude plugin uninstall antigravity-dev@antigravity-dev
claude plugin prune -y
claude plugin marketplace remove agent-delegation-mcp   # optional: skip if you use agent-delegation yourself
```

(You can also run `claude plugin marketplace remove antigravity-dev` if you want to remove the marketplace.)
`uninstall` searches candidate plugin data dirs for the setup manifest and restores each settings value it set, unless
you changed it since. `prune -y` removes `agent-delegation` only if it was auto-installed as a dependency. Project
records in `<project>\.agent-runs\antigravity-dev\` are left for you to delete. If you used `lock-config`, run
`agyctl unlock-config <project>` first (UAC prompt).

## Layout

| Path | What |
| --- | --- |
| `.claude-plugin/marketplace.json` | marketplace `antigravity-dev` |
| `plugins/antigravity-dev/.claude-plugin/plugin.json` | plugin manifest, dependency `agent-delegation@agent-delegation-mcp` |
| `plugins/antigravity-dev/skills/antigravity-dev/` | `SKILL.md` (explicit invocation only) + `references/` |
| `plugins/antigravity-dev/hooks/hooks.json` | SessionStart hook: resume summary inside workflow projects, silent elsewhere |
| `plugins/antigravity-dev/bin/` | `agyctl.py`, `agy-guard.exe`, `mock_agy.py` (test backend) |
| `plugins/antigravity-dev/guard/` | `AgyGuard.cs` + `build.cmd` |
| `tests/` | SIMULATED test suites (`python -m unittest discover -s tests`), `tests/e2e/run_e2e.py` (REAL Claude + mock agy) |
| `docs/` | requirements tracker, decisions, security, recovery, evidence, dev reports |

## Building the guard

`plugins\antigravity-dev\guard\build.cmd` compiles `AgyGuard.cs` (C# 5) with the .NET Framework compiler
`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /optimize+ /target:exe` into `bin\agy-guard.exe`.
No other toolchain or package is needed. `tests/test_distribution.py` fails if the committed exe is older than the
source markers.

## Tests

```powershell
python -B -m unittest discover -s tests
```

All suites are SIMULATED (mock agy / fake winget; no Gemini quota, no real `~/.claude`). Throwaway files go to
`%LOCALAPPDATA%\antigravity-dev-test\`. The config-lock test leaves one fixture there that only an elevated
command can remove (see `docs/SECURITY.md`).

## Known limitations

- `agent-delegation` registers its `agy`, `codex`, and `opencode` MCP servers in every Claude Code session (including non-workflow directories). To hide the unused ones, you can optionally add `"mcp__plugin_agent-delegation_codex-wrapper"` and `"mcp__plugin_agent-delegation_opencode-wrapper"` to `permissions.deny` in your Claude `settings.json` (the plugin never edits `permissions`).
