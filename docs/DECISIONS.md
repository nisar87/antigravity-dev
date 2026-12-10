# Decisions

D1-D6 are from the supervisor handoff (`HANDOFF-2026-12-10.md`), restated briefly. D7+ are new in this milestone.

| ID | Decision | Status / note |
| --- | --- | --- |
| D1 | Package as plugin `antigravity-dev` in a local marketplace; `plugin.json` dependency `agent-delegation@agent-delegation-mcp` + `allowCrossMarketplaceDependenciesOn` | Implemented. Clean-config test: dependency installs only when the `agent-delegation-mcp` marketplace is added (README adds it) |
| D2 | Deterministic stdlib scripts (agyctl) for setup/doctor/detect/state; guard copied to the plugin data dir; six managed env keys (including `AGY_GUARD_FORCE_JSON=1`) with backup, manifest, reversible uninstall | Implemented |
| D3 | No enforceable isolation on this machine without account/VM/container; unattended operation disabled | Kept; mode "supervised" |
| D4 | Enforced controls: env scrub, Job Object, per-workspace mutex + parallel semaphore, optional ACL lock | Implemented |
| D5 | Claude writes workflow records only through agyctl | Implemented (skill rules + allowed-tools without Edit/Write) |
| D6 | Official-docs facts (slash `/plugin:skill`, `${CLAUDE_PLUGIN_DATA}`, `CLAUDE_CONFIG_DIR`, `claude -p "/skill"`) | Verified: `docs/evidence/slash-name-probe.md` |
| D7 | Data dir precedence: env `AGYCTL_DATA_DIR` (test override) > `--data-dir` > `CLAUDE_PLUGIN_DATA` > `%LOCALAPPDATA%\antigravity-dev`. The skill always passes `--data-dir "${CLAUDE_PLUGIN_DATA}"` because plugin env vars are not exported to Bash-tool commands; the hook gets `CLAUDE_PLUGIN_DATA` from Claude Code | Same dir for hook and skill. Settings precedence: `AGYCTL_SETTINGS` > `--settings` > `%CLAUDE_CONFIG_DIR%\settings.json` > `%USERPROFILE%\.claude\settings.json` |
| D8 | Config lock: deny ACE for the user covers write/append/attributes/delete/delete-child/WRITE_OWNER, but **not WRITE_DAC**; instead the user's grant is reduced to RX (inheritance broken) and an OWNER RIGHTS RX ACE removes the owner's implicit WRITE_DAC. Reason: a deny-WRITE_DAC ACE on the user SID would also bind the user's elevated token, making the lock irreversible even with UAC; Administrators F keeps `icacls /reset` working elevated | Same-user re-ACL is BLOCKED (tested); elevated unlock untested (IT-15) |
| D9 | Model auto-pick restricted to the Gemini pools (`gemini`, `gemini-argon`) by default; the separate Claude/GPT pool inside agy is used only with `AGYCTL_ALLOW_POOLS` | Avoids silently spending another pool when Gemini is blocked |
| D10 | `--tier simple` = cheapest working id (`-low` before `-medium`); `--tier complex` = `-high`; `-xhigh` only with `--allow-xhigh`; ties prefer family `hydrogen` (`AGYCTL_PREFER_FAMILY`) | Implemented |
| D11 | Quota without a parseable reset time blocks for 1 hour (`reset_assumed: true`) | Conservative default |
| D12 | `progress`: fingerprint = HEAD + `git diff HEAD` + untracked file hashes (excluding `.agent-runs`, `.mock-agy`); no_progress when the fingerprint is unchanged or the delta since the previous checkpoint equals the previous delta | Implemented |
| D13 | `TRACKER.md` is regenerated from state.json on every state change (never hand-edited); HISTORY/AUDIT-LOG/DECISIONS are append-only | Implemented |
| D14 | Guard mutex/semaphore apply only to `--print` runs (dispatches). `agy -p /usage` quota probes and `agy models` are not serialized | Documented; agent-delegation uses `--print` for dispatch |
| D15 | Mock backend is run through the real guard (`AGY_GUARD_REAL_AGY=python.exe`, `AGY_GUARD_TARGET_PREFIX="<mock_agy.py>"`), so SIMULATED tests exercise the real launcher | Implemented |
| D16 | `bin/` kept as specified although `claude plugin validate` warns that claude.ai refuses plugins with files in `bin/` (Claude Code loads it). Moving to `scripts/` is a one-line change if publishing to claude.ai is wanted | Open question for the supervisor |
| D17 | The legacy workflow-kit (supervisor CLAUDE.md + deny-list settings) is kept under `docs/legacy-workflow-kit/` for reference, not distributed: the plugin never writes a project's CLAUDE.md or `.claude/` | Implemented |
| D18 | Structured agy results (`AGY_GUARD_FORCE_JSON=1`, `agyctl run-result --from-run`, token tracking in `state.json` + `model-stats.json`, `quota` and `needs_permission` outcomes excluded from model failure learning). Reimplemented (no copied code) from ideas in **vibecode** (MIT) and **claude-orchestrator** (MIT) | Implemented (`docs/evidence/agy-json-probe.json`) |
| D19 | Masked-failure lint in `agyctl test` (exit 9 with fix text on pipes into `tail`/`head`/`grep`/`findstr`/`Select-Object` or trailing `\|\| true` / `; exit 0`, unless `--allow-pipe`). Reimplemented (no copied code) from idea in **pragmatic-orchestration** (MIT) | Implemented |
| D20 | Compaction capsule (`PreCompact` hook + `SessionStart` `compact` matcher running `agyctl hook-pre-compact`, printing `<= 20` lines inside a workflow project, exit 0 on any error). Reimplemented (no copied code) from ideas in **claude-orchestrator** (MIT) and **pragmatic-orchestration** (MIT) | Implemented |
