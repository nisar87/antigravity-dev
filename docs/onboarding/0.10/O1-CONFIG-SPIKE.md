# Onboarding O1: Configuration Spike (v0.10)

- **Date**: 2026-12-11
- **Branch**: `onboarding/0.10` (from `research/0.10` @ `2a7fd74`)
- **Claude CLI**: `2.1.341 (Claude Code)`
- **Scope**: Experiments + design doc only (no product code). Real `%USERPROFILE%\.claude`, `~/.gemini`, registry, PATH, and Claude Desktop app were never touched.

## Harness & Trigger Mechanism

- Every CLI invocation used an isolated `CLAUDE_CONFIG_DIR=<o1>\cfg-<n>` and a clean environment built from a minimal Windows allowlist (`SystemRoot`, `windir`, `PATH`, `TEMP`, `TMP`, `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`, `APPDATA`, `LOCALAPPDATA`, `COMSPEC`, `PATHEXT`), with no inherited `CLAUDE_*`, `AGY_*`, or `MCP_*` variables unless explicitly set by the experiment.
- Local test marketplace (`<o1>\mkt`) served three plugins (`probe-a`, `probe-b`, `probe-cfg`) backed by a stdlib Python stdio MCP server (`probe_mcp.py`) that dumps `os.environ` (keys prefixed `AGY_`, `MCP_`, `CLAUDE_PLUGIN`, `PROBE_`), `argv`, and `cwd` to JSON on startup before serving `initialize` and `tools/list`.
- **Which command starts plugin MCP servers without model calls**: `claude mcp list` spawns enabled plugin stdio MCP servers **only** when the current working directory is trusted in `<cfg>\.claude.json` (`projects.<cwd>.hasTrustDialogAccepted: true`). Without folder trust, `claude mcp list` reports `Not checked (folder not trusted; run claude here)` and does not start any stdio server.

---

## Experiment Results (E1–E8)

| ID | Question | Command (abbreviated) | Observed Result | Evidence File |
|---|---|---|---|---|
| **E1** | Does `<cfg>\settings.json` `env` reach plugin MCP servers? If the same key is also in `claude`'s process env, which wins? (NU defect P-1) | `claude mcp list` with `settings.json` `env` (`PROBE_RACE=from-settings-json`, `AGY_GUARD=from-settings-json`, `PROBE_SHARED=from-settings-json`), first alone then with process env `PROBE_RACE=from-process-env`, `AGY_GUARD=from-process-env` | **Yes**, `settings.json` `env` reaches plugin MCP servers. **`settings.json` `env` wins over process env** (`PROBE_RACE="from-settings-json"`, `AGY_GUARD="from-settings-json"`). Plugin's own `plugin.json` `mcpServers.env` wins over `settings.json` `env` (`PROBE_SHARED="from-plugin-a"`). | [e1_settings.json](o1/e1_settings.json), [e1a.json](o1/e1a.json), [e1b.json](o1/e1b.json) |
| **E2** | Does `--settings '<json>'` / `--settings <file>` reach plugin MCP servers? Precedence vs `settings.json` and process env? | `claude --settings '{"env":{...}}' mcp list` and `claude --settings e2-settings.json mcp list` with `settings.json` `env` + process env `PROBE_RACE=from-process-env` | **Yes** for both inline JSON and file. Precedence: **`plugin.json` `mcpServers.env` > `--settings` > `settings.json` `env` > process env** (`PROBE_RACE="from-cli-json"` / `"from-cli-file"`, `PROBE_SHARED="from-plugin-a"`, non-overridden `settings.json` keys preserved). | [e2a.json](o1/e2a.json), [e2b.json](o1/e2b.json) |
| **E3** | Plugin `userConfig` + `${user_config.KEY}` via `install --config` and `configure --values-stdin`: where is it stored, and does it apply without restart? | `claude plugin install probe-cfg@o1-mkt --scope user --config PROBE_KEY=initial-val`; then `claude plugin configure probe-cfg@o1-mkt --values-stdin` (`{"PROBE_KEY":"updated-val"}`); `claude mcp list` | Stored in `<cfg>\settings.json` under `pluginConfigs["probe-cfg@o1-mkt"].options.PROBE_KEY`. `${user_config.PROBE_KEY}` resolves into MCP server env (`initial-val`, then `updated-val` in a new `claude mcp list`). `configure` explicitly prints: `Configuration saved. Restart Claude Code to apply it.` | [e3_settings.json](o1/e3_settings.json), [e3a.json](o1/e3a.json), [e3b.json](o1/e3b.json) |
| **E4** | Can plugin B (depending on plugin A) define/override env for A's MCP server (same server name)? | `claude plugin install probe-b@o1-mkt --scope user` (depends on `probe-a@o1-mkt`), then `claude mcp list` | **No.** `probe-a` and `probe-b` run as two separate namespaced servers (`plugin:probe-a:probe-srv` and `plugin:probe-b:probe-srv`). `probe-a` keeps `PROBE_SHARED="from-plugin-a"` and receives no keys from `probe-b`. | [e4_settings.json](o1/e4_settings.json), [e4_installed_plugins.json](o1/e4_installed_plugins.json), [e4_probe-a](o1/e4_probe-a_24908_1796947051776.json), [e4_probe-b](o1/e4_probe-b_21884_1796947051713.json) |
| **E5** | Feasibility of `antigravity-dev` shipping its own `mcpServers` entry running installed `agent-delegation`'s `agy_mcp_server.py` with `AGY_BIN=<guard>` | Read-only inspection of `agent-delegation@1.13.2` `.claude-plugin/plugin.json`, `.mcp.json`, and `agy_mcp_server.py` | **Not viable as a clean solution.** (1) `agy_mcp_server.py` reads all knobs exclusively from `os.environ` (no config file). (2) Shipping another `agy-wrapper` in `antigravity-dev` creates a **duplicate server** alongside `plugin:agent-delegation:agy-wrapper`, leaving the unguarded `dispatch_agy` tool exposed (proven by E4). (3) `installed_plugins.json` `installPath` includes the version (`...\agent-delegation\1.13.2`), so static paths break on updates. | `agy_mcp_server.py` L19-20, L46-96, L119, L183-187, L421, L770, L1128, L1359; [e7_installed_plugins.json](o1/e7_installed_plugins.json) |
| **E6** | Does process env set by a launcher before starting `claude` reach MCP servers? What about Claude Desktop (MSIX, single instance)? | `run_clean.py` with `--env AGY_LAUNCHER=from-launcher --env MCP_LAUNCHER=from-launcher --env PROBE_LAUNCHER=from-launcher -- claude mcp list` | **Yes** for CLI (`AGY_LAUNCHER`, `MCP_LAUNCHER`, `PROBE_LAUNCHER` all reach `probe-a` and `probe-b`, subject to E1/E2 precedence). **No for already-running Claude Desktop**: Windows MSIX Electron apps enforce single-instance activation, forwarding new launches to the existing process whose environment block cannot be mutated externally. | [e6_probe-a](o1/e6_probe-a_38572_1796947058720.json), [e6_probe-b](o1/e6_probe-b_16928_1796947058659.json) |
| **E7** | Non-interactive `marketplace add` + `plugin install --scope user -y` incl. cross-marketplace `agent-delegation-mcp` + idempotency | (1) `marketplace add <repo>`; (2) `install antigravity-dev@antigravity-dev --scope user -y`; (3) `marketplace add artcar12/agent-delegation-mcp`; (4) `install` again twice | Step (2) exits `0` with warning that `agent-delegation@agent-delegation-mcp` was **not** installed (no added marketplace lists it). Step (3) clones GitHub `agent-delegation-mcp` and **automatically installs** the pending dependency (`+ 1 dependency: agent-delegation`). Subsequent `install` runs exit `0` idempotently (`already installed`), reusing the install untouched. **Order matters**: `agent-delegation-mcp` marketplace must be added before (or alongside) installing `antigravity-dev`. | [e7_settings.json](o1/e7_settings.json), [e7_installed_plugins.json](o1/e7_installed_plugins.json), [e7_known_marketplaces.json](o1/e7_known_marketplaces.json) |
| **E8** | Which settings/registry keys does 0.9.0 `agyctl.py` write, and what is their disposition under the best design? | Code inspection of `plugins/antigravity-dev/tools/agyctl.py` (`MANAGED_ENV_KEYS`, `STATIC_ENV`, `cmd_set_user_env`, setup) | See E8 table below: 6 keys in `settings.json` `env` (and optionally mirrored to HKCU `Environment` if already present). HKCU writes are replaceable/eliminable; `settings.json` `env` remains needed for Desktop unless `agent-delegation` adopts `userConfig`. | `plugins/antigravity-dev/tools/agyctl.py` L611-627, L2081-2121, L2220-2280 |

---

## E8 Key-by-Key Disposition (`agyctl.py` 0.9.0)

| Key | Current 0.9.0 Write Location | Purpose | Disposition under Best Design |
|---|---|---|---|
| `AGY_BIN` | `settings.json` `env` (+ HKCU if key pre-existed) | Points `agy_mcp_server.py` at `agy-guard.exe` | **Still needed in `settings.json` `env` for Desktop** (replaceable by E2 `--settings` / E6 launcher env in terminal-only mode, or by E3 `userConfig` if `agent-delegation` adds it). **Drop HKCU write** (E1 proves `settings.json` `env` overrides process/OS env). |
| `AGY_MCP_MODEL` | `settings.json` `env` (+ HKCU if pre-existed) | Default Gemini model for `agy_mcp_server.py` | Same as `AGY_BIN`. |
| `AGENT_MCP_QUOTA_CHECK_TIMEOUT` | `settings.json` `env` (`"20"`) | Quota probe timeout in `agy_mcp_server.py` | Same as `AGY_BIN`. |
| `AGY_MCP_FATAL_PATTERNS` | `settings.json` `env` (`"resource_exhausted,individual quota reached"`) | Fast-fail patterns in `agy_mcp_server.py` | Same as `AGY_BIN`. |
| `AGY_GUARD_FORCE_JSON` | `settings.json` `env` (`"1"`) | Forces JSON output mode in `agy-guard.exe` | Same as `AGY_BIN`. |
| `MCP_TIMEOUT` | `settings.json` `env` (`"60000"`) | Claude MCP server startup/call timeout (client knob) | **Keep in `settings.json` `env` for Desktop** (or E2 `--settings` for terminal); not read by `agy_mcp_server.py`. |
| `HKCU\Environment\*` (`cmd_set_user_env`) | Windows Registry HKCU | Historically worked around suspected env precedence | **Eliminate** (NU defect P-1 resolved by E1: `settings.json` `env` wins over OS/process env). |

---

## Recommended Configuration Architecture

### Primary Target: Claude Desktop (Windows MSIX) + Terminal Compatibility
1. **Marketplace & Plugin Installation (E7)**:
   - Register `agent-delegation-mcp` (`artcar12/agent-delegation-mcp`) **before** (or together with) `antigravity-dev` so `claude plugin install antigravity-dev@antigravity-dev --scope user -y` resolves `agent-delegation@agent-delegation-mcp` cleanly in one pass.
   - Re-running `install` is idempotent.
2. **Environment Injection for `agent-delegation` (E1, E4, E5, E6)**:
   - Because `agent-delegation`'s `agy_mcp_server.py` reads only `os.environ`, Plugin B cannot override Plugin A's MCP server env (E4), duplicating `agy-wrapper` leaves an unguarded `dispatch_agy` tool active (E5), and a launcher cannot inject env into an already-running MSIX Desktop instance (E6), **writing the 6 managed keys into `<USERPROFILE>\.claude\settings.json` `env` remains the minimal working mechanism for Claude Desktop**.
   - **Remove HKCU registry writes** (`set-user-env`) from the onboarding/setup path: E1 proves `settings.json` `env` takes precedence over OS/process env, eliminating registry pollution.
3. **Terminal-Only / Isolated Invocations (E2, E6)**:
   - When running `claude` from a terminal launcher (or CI/eval), `--settings <file>` (E2) overrides `settings.json` `env` and process env per-invocation without mutating global `settings.json`.
4. **Future Simplification (E3)**:
   - If `agent-delegation` upstream adds `userConfig` for `AGY_BIN` and `AGY_MCP_MODEL` (etc.), `antigravity-dev` onboarding can switch to `claude plugin configure agent-delegation@agent-delegation-mcp --values-stdin`, scoping config to `pluginConfigs["agent-delegation@agent-delegation-mcp"].options` instead of global `settings.json` `env` (still requires a restart).

---

## Unavoidable Global Writes (with Justification)

1. **`<USERPROFILE>\.claude\settings.json`**:
   - `extraKnownMarketplaces` (`antigravity-dev`, `agent-delegation-mcp`) & `enabledPlugins` (`antigravity-dev@antigravity-dev`, `agent-delegation@agent-delegation-mcp`): required by Claude Code/Desktop to discover and load user-scoped plugins (E7).
   - `env` (`AGY_BIN`, `AGY_MCP_MODEL`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`, `MCP_TIMEOUT`, `AGY_MCP_FATAL_PATTERNS`, `AGY_GUARD_FORCE_JSON`): required for Claude Desktop because it is the only channel that reaches `agent-delegation:agy-wrapper` without upstream `userConfig` or duplicate unguarded tools (E1, E4, E5, E6).
2. **`<USERPROFILE>\.claude\plugins\`** (`installed_plugins.json`, `known_marketplaces.json`, `cache\...`): managed by `claude plugin` CLI during marketplace add & plugin install (E7).
3. **`<USERPROFILE>\.antigravity-dev\bin\agy-guard.exe`** (and setup manifest/backups): required target binary for `AGY_BIN` and safe reversible setup/uninstall.

---

## Open Questions Requiring a Real Claude Desktop Test

1. **Desktop `settings.json` `env` precedence**: Does Claude Desktop (MSIX) pass `<USERPROFILE>\.claude\settings.json` `env` to plugin MCP servers (`agent-delegation:agy-wrapper`) and override OS/MSIX env identically to CLI `2.1.341`?
2. **Desktop restart semantics**: When `settings.json` `env` (or `pluginConfigs`) is updated while Claude Desktop is running, does a new Desktop chat/session pick it up, or is a full Desktop quit + relaunch required?
3. **Desktop plugin discovery after CLI install**: If `claude plugin marketplace add` / `install` is run from a terminal while Claude Desktop is open, does Desktop recognize the newly installed plugins on next chat or only after full Desktop restart?
4. **Desktop cross-marketplace install UI**: If a user installs `antigravity-dev` inside Claude Desktop without `agent-delegation-mcp` pre-added, does Desktop prompt or warn the same way the CLI did in E7?
