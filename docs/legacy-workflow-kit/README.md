# Reusable AI-Delegation Workflow Kit

A structured, read-only-supervisor + sole-developer workflow for Claude Code and Google Antigravity (`agy`).

## Contents
- `CLAUDE.md` — Supervisor/developer roles, delegation rules, model fallback, audit rules, loop, and tracker rules.
- `.claude/settings.json` — Read-only allowlist/denylist (`defaultMode: "dontAsk"`), `env` defaults (`AGY_MCP_MODEL`, `AGENT_MCP_QUOTA_CHECK_TIMEOUT`).
- `githooks/pre-push` — Client-side pre-push speed bump (blocks branch deletion, protected branches, and non-fast-forward pushes).
- `docs/SECURITY.md` — Verified enforced vs compliance-only controls and mitigations.
- `docs/RECOVERY.md` — Verified Windows behaviour of `agent-delegation` 1.13.2 and run recovery procedures.
- `docs/PUSH-HOOK-TEST.md` — Recorded push-protection hook tests (T1–T5).
- `templates/` — `ACCEPTANCE-CRITERIA.md`, `DEV-REPORT.md`, `AUDIT-REPORT.md`, `TRACKER.md`, `ITERATION-BRIEF.md`.

## Using this kit in a new project
1. Copy the kit files into your target project root:
   - `CLAUDE.md` -> `./CLAUDE.md`
   - `.claude/settings.json` -> `./.claude/settings.json`
   - `templates/` -> `./.agent-runs/templates/`
   - `docs/` -> `./docs/workflow/`
   *(Keep these destination paths so `CLAUDE.md` references to `.agent-runs/templates/` and `docs/workflow/` resolve cleanly.)*
2. Ensure the target project is a git repository with a clean baseline commit (`git status --porcelain` empty), and copy `githooks/pre-push` to `.git/hooks/pre-push` (do **not** set `core.hooksPath`, which the audit config check rejects).
3. Open the project folder in Claude Code Desktop. Start a new session. The project sets `defaultMode` `dontAsk` (unlisted tools are denied without prompting). Do not switch the session to a bypass/auto-approve mode; if the app's mode picker overrides the project default, select the most restrictive mode it offers. Confirm the allowlist is active by asking Claude to run an UNLISTED harmless command such as `whoami`: it must be denied without a prompt. (`touch` is denied by the blocklist in any mode, so it does not prove dontAsk is active.) Also confirm `git status` and `cat CLAUDE.md` still run.
4. Verify with the agy `delegation_status` tool that the configured model reads `gemini-4-hydrogen-high`.
5. Give Claude the project requirements; Claude runs the iteration loop.
6. **Continue an interrupted project:** Follow `docs/workflow/RECOVERY.md` section `(e)` (read `CLAUDE.md`, `.agent-runs/TRACKER.md`, and the latest audit report; check `cat .git/config` then `git log --oneline -10`; continue at the next iteration number).

## Adapting to a project
- **Build and test commands:** The kit's allowlist in `.claude/settings.json` only includes Python `unittest` commands (`Bash(python -m unittest:*)` and `Bash(python -B -m unittest:*)`). Add your project's own read-only build/test commands as exact-prefix `allow` entries—for example `"Bash(npm test:*)"`, `"Bash(dotnet test:*)"`, or `"Bash(pytest:*)"`. Never add broad entries like `"Bash(npm:*)"` or `"Bash(python:*)"`. Because test commands execute developer-written code, review the diff before running them.
- **Claude Code Desktop app tools:** Under `dontAsk`, tools belonging to the Claude Code Desktop app itself (such as task list or background monitor tools) may be denied if not explicitly allowlisted. If a needed tool is denied, add that exact tool name to `permissions.allow`.

## Limitations
This workflow relies on a mix of tool-level enforcement and procedural audit checks rather than OS-level sandboxing. Review both guides before use:
- [Security boundaries & mitigations](docs/SECURITY.md) (copied to `docs/workflow/SECURITY.md` in target projects)
- [Windows run control & recovery](docs/RECOVERY.md) (copied to `docs/workflow/RECOVERY.md` in target projects)
