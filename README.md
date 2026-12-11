# antigravity-dev

**Status:** `beta - supervised mode, not isolated` (v0.9.0, Windows 10/11)

`antigravity-dev` is a supervised Claude Code plugin for Windows where **Claude** acts as a read-only supervisor/auditor (planning, briefing, independent testing, verification) and **Google Antigravity** (`agy` CLI, driven via `agent-delegation`) is the sole developer. Built for users with **Claude Pro + Google AI Pro** who want controlled, budget-capped delegation without paid overages.

A small C# launcher (`agy-guard.exe`) wraps every `agy` dispatch in a Windows Job Object (`KILL_ON_JOB_CLOSE`) with an allowlisted environment, wall-clock timeout, and per-workspace mutex. The guard is compiled locally from `guard/AgyGuard.cs` at setup; the prebuilt copy is a hash-checked fallback. `agyctl.py` (Python stdlib only) handles setup, two-pool quota gating, state, loop detection, and audit packs deterministically.

## Prerequisites

- **Windows 10 / 11**
- **Claude Code** (signed in)
- **Python 3.12+** on `PATH` (hard prerequisite). If `python --version` prints the Windows Store stub message (`Python was not found; run without arguments to install from the Microsoft Store`), install Python first:
  ```powershell
  winget install -e --id Python.Python.3.12
  ```
- **Google AI Pro** account for `agy`
- `uv`, Git, and `agy` are installed automatically via `winget` on your explicit consent if missing.

## Install

One-line Windows PowerShell installer (installs missing prerequisites via `winget` with one consent, including Claude Desktop and Claude Code CLI, verifies the release SHA-256, and sets up the plugin + `antigravity-dev` launcher):

```powershell
irm https://github.com/nisar87/antigravity-dev/releases/latest/download/install.ps1 | iex
```

Or download `install.ps1` from the [Releases](https://github.com/nisar87/antigravity-dev/releases) page and run `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`.

Manual plugin CLI install (when prerequisites are already installed):

```powershell
claude plugin marketplace add nisar87/antigravity-dev
claude plugin marketplace add artcar12/agent-delegation-mcp
claude plugin install antigravity-dev@antigravity-dev
```

The second command is required because Claude Code does not auto-add a cross-marketplace dependency's marketplace. Verify with `claude plugin list`, then launch with `antigravity-dev` (or start a new Claude Desktop / `claude` session).

## First Run

Run `antigravity-dev` from your project folder (or open **Antigravity Dev** from the Start Menu):

```powershell
antigravity-dev                          # current folder (auto-detects REQUIREMENTS.md / docs/requirements*.md)
antigravity-dev "C:\path\to\project"     # specific folder
antigravity-dev https://github.com/owner/repo
antigravity-dev new my-app --req "Build a CLI calculator"
antigravity-dev --terminal               # run Claude Code in terminal instead of Desktop
```

Or inside Claude Code / Claude Desktop:

```text
/antigravity-dev:antigravity-dev ["project path"] <requirements | resume>
```

Example:

```text
/antigravity-dev:antigravity-dev . Build a CLI calculator with unit tests
```

**Quoting rule:** If your project path contains spaces, wrap it in double quotes (`"<home>\my project"`), or `cd` into the project and pass `.`. (The short form `/antigravity-dev` does not resolve in Claude Code.)

On first run, `agyctl ensure` checks prerequisites and asks **only** for what is missing:
1. Consent to install missing tools (`uv`, `git`, `agy`) via `winget`, and `agy` Google sign-in if needed.
2. Consent to add 6 `env` keys to your user `settings.json` (`AGY_BIN`, `AGY_MCP_MODEL`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`, `MCP_TIMEOUT`, `AGY_MCP_FATAL_PATTERNS`, `AGY_GUARD_FORCE_JSON`; backup + manifest saved in plugin data dir).
3. Possibly consent to update conflicting user environment variables in `HKCU\Environment` (`agyctl set-user-env --yes`).
4. **One Claude Code restart:** your requirements and budget are saved before restarting; restart Claude Code and run:
   ```text
   /antigravity-dev:antigravity-dev resume
   ```
5. Confirm project initialization (`.agent-runs/antigravity-dev/`), requirements (`R1..Rn`), and iteration budget (default 5) in one question.
   - **Interactive Claude Code:** answer the in-turn prompt (`AskUserQuestion`) directly so the skill's `allowed-tools` stay active.
   - **If you answered in a later message (or `claude -p`):** plain follow-up messages lose the skill's `allowed-tools`; pre-approve in the slash command text, or re-invoke with `/antigravity-dev:antigravity-dev resume yes`.

## How a Cycle Works

```text
  [You] -> /antigravity-dev:antigravity-dev <requirements>
              |
              v
  [Claude: Supervisor]
    usage-snapshot -> models --select -> quota-gate (15% reserve) -> preflight -> brief
              |
              v  dispatch_agy (via agy-guard.exe: Job Object + scrubbed env + mutex)
  [Antigravity (agy): Developer]
    writes code & runs local checks -> commits changes
              |
              v
  [Claude: Auditor]
    usage-snapshot -> audit-pack + graph context -> independent test -> verify -> outcome
              |
              +--> all R1..Rn VERIFIED? --> Done (report to user)
              +--> findings open & budget left? --> next iteration (loop/no-progress -> exit 5)
```

## Model & Quota Behaviour

- **Model ladder:** `setup` sets `AGY_MCP_MODEL=gemini-4-hydrogen-medium` as fallback; each dispatch passes `model` explicitly from `agyctl models --select` (simple -> `-low`, normal -> `-medium`, complex or `>= 2` failures -> higher rungs: carbon/neon, then Sonnet/Opus in the Claude and GPT pool; `-xhigh` never by default).
- **Two-pool quota gate:** `quota-gate` checks `agy usage --json` and enforces a **15% reserve** (exits `8` below `0.15` remaining).
- **Unknown quota = stop:** if quota cannot be read (`quota_unknown`), `quota-gate` stops rather than guessing.
- **No paid overage:** 429 responses are recorded with `reset_utc` and block further dispatches until reset; never retries with `force=True` or changes billing.

## Security Model & Limitations

- **Supervised only, never unattended:** runs only while you are present with an approved iteration budget.
- **Same Windows account, no filesystem isolation:** `agy` runs under your Windows account and can read/write anything you can (including `~/.gemini`, `~/.claude`, `~/.ssh`, and git credentials). See [docs/SECURITY.md](docs/SECURITY.md) for OS-level isolation options (separate local account, Windows Sandbox, WSL2/container).
- **`agy --sandbox` is not usable:** it blocks terminal commands even inside the workspace while file tools can still access outside paths.
- **`lock-config` is tamper-resistant + detection:** opt-in ACL lock (`agyctl lock-config`) blocks writes and re-ACL, while `check-lock` detects parent-level renames/deletes before every audit.
- **MCP servers in other sessions:** `agent-delegation` registers `agy`, `codex`, and `opencode` MCP servers in every session. To hide the unused ones, you can optionally add `"mcp__plugin_agent-delegation_codex-wrapper"` and `"mcp__plugin_agent-delegation_opencode-wrapper"` to `permissions.deny` in your Claude `settings.json`.

## Uninstall & Rollback

To roll back an upgrade to your previous version (restoring `settings.json` and `HKCU` journal backups byte-for-byte, and reinstalling the previous plugin version if its cache folder is gone): `antigravity-dev uninstall --restore`.

For full removal, run `/antigravity-dev:uninstall` inside Claude Code (or `python <plugin-dir>\tools\agyctl.py uninstall` in a terminal), exit Claude Code, then run:

```powershell
claude plugin uninstall antigravity-dev@antigravity-dev
claude plugin prune -y
claude plugin marketplace remove agent-delegation-mcp   # optional
claude plugin marketplace remove antigravity-dev         # optional
```

If you enabled `lock-config`, run `agyctl unlock-config <project>` first (UAC prompt). Project records in `<project>\.agent-runs\antigravity-dev\` are left for you to delete.

## Documentation

- [User Guide](docs/USER-GUIDE.md) — detailed setup, daily commands, and configuration
- [Example Prompts](docs/EXAMPLE-PROMPTS.md) — 8 ready-to-use prompts and expected behaviour
- [Troubleshooting](docs/TROUBLESHOOTING.md) — symptom -> cause -> fix reference
- [Benchmarks](docs/BENCHMARKS.md) — measured costs, CRG trial, and quota observations
- [Security Model](docs/SECURITY.md) — enforced controls, known gaps, and isolation options
- [Recovery Guide](docs/RECOVERY.md) — handling hangs, quota blocks, tamper alerts, and orphans
- [Changelog](CHANGELOG.md) | [License (MIT)](LICENSE) | [Third-Party Notices](THIRD-PARTY-NOTICES.md)
