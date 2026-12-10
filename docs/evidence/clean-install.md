# Clean-config install test (REAL Claude CLI 2.1.337, no Gemini) - 2026-12-10

Config: `CLAUDE_CONFIG_DIR=%LOCALAPPDATA%\antigravity-dev-test\clean-cfg-1` (fresh, empty). Data dir for agyctl:
`%LOCALAPPDATA%\antigravity-dev-test\clean-data-1`. The real `~/.claude` was not used. Paths below shortened:
`<repo>` = this repository, `<cfg>` = the throwaway config dir. Output copied from the terminal (trimmed).

| # | Command | Result |
| --- | --- | --- |
| 1 | `claude plugin marketplace add <repo>` | rc 0 `Successfully added marketplace: antigravity-dev (declared in user settings)` |
| 2 | `claude plugin install antigravity-dev@antigravity-dev` | rc 0 `Successfully installed ... Warning: dependency "agent-delegation@agent-delegation-mcp" was not installed (no marketplace you have added lists it). "antigravity-dev" will not load without it` |
| 3 | `claude plugin list` | antigravity-dev `Status: failed to load ... Dependency "agent-delegation@agent-delegation-mcp" is not installed` |
| 4 | `claude plugin marketplace add artcar12/agent-delegation-mcp` | rc 0, cloned via HTTPS from GitHub, `Successfully added marketplace: agent-delegation-mcp ... (+ 1 dependency: agent-delegation)` |
| 5 | `claude plugin install antigravity-dev@antigravity-dev` (2nd) | rc 0 `already installed (scope: user) - it loads in place from <repo>\plugins\antigravity-dev` |
| 6 | `claude plugin list` | agent-delegation 1.13.2 enabled; antigravity-dev 0.1.0 enabled |
| 7 | installed_plugins.json | exactly one entry each: `antigravity-dev@antigravity-dev`, `agent-delegation@agent-delegation-mcp` |
| 8 | `claude mcp list` | exactly one set: `plugin:agent-delegation:{opencode,agy,codex}-wrapper` (not health-checked: folder not trusted) - no duplicate registration |
| 9 | `agyctl setup --data-dir <dd>` (settings from CLAUDE_CONFIG_DIR) | ok, changed, env keys added: AGENT_MCP_QUOTA_CHECK_TIMEOUT, AGY_BIN, AGY_MCP_FATAL_PATTERNS, AGY_MCP_MODEL (mock `agy models`), MCP_TIMEOUT; other keys untouched |
| 10 | `agyctl setup` (2nd) | ok, `changed: false` |
| 11 | `agyctl uninstall --data-dir <dd>` | all 5 keys `<removed>`, guard copy removed |
| 12 | compare `<cfg>\settings.json` with the copy taken before step 9 | IDENTICAL (`python -m json.tool` + diff) |
| 13 | `claude plugin uninstall antigravity-dev@antigravity-dev` | rc 0; `1 auto-installed dependency no longer needed: agent-delegation. Run claude plugin prune to remove.` |
| 14 | `claude plugin prune` | `Removed 1 auto-installed plugin: agent-delegation` (`-y` is not an option) |
| 15 | `claude plugin marketplace remove antigravity-dev` / `... agent-delegation-mcp` | rc 0 each; final settings `{"enabledPlugins": {}, "extraKnownMarketplaces": {}}` |

## Findings

1. **The dependency is NOT fetched automatically in a clean config.** `allowCrossMarketplaceDependenciesOn` only permits
   the cross-marketplace dependency; it does not tell Claude Code where that marketplace lives (matches the docs).
   The user must add `artcar12/agent-delegation-mcp` as a marketplace. Order does not matter: adding it after the
   install auto-installed the pending dependency (step 4). README install instructions therefore add both marketplaces.
2. Directory marketplaces load the plugin in place from the repo (step 5 message); edits take effect at next session.
3. Idempotent: second install and second setup change nothing; no duplicate MCP registration.
4. `agyctl uninstall` restores settings exactly; `claude plugin uninstall` + `prune` + `marketplace remove` leave an
   empty config. agyctl keeps timestamped settings backups in `<data_dir>\backups` by design (fixed after this run:
   empty `bin\` and the empty manifest are now removed).
5. If the user already has agent-delegation installed (the real machine), it is reused; `prune` does not remove it
   because it was not auto-installed (not re-tested here to avoid touching the real config).
