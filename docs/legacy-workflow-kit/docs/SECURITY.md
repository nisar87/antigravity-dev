# Security Model & Verified Boundaries

Verified facts from the test environment (**2026-12-10**, Windows 11, `agy` 1.5.27, `agent-delegation` 1.13.2).

## Enforced vs Compliance-Only

| Subject | Control / Behaviour | Status | Verified Evidence & Notes |
| --- | --- | --- | --- |
| Claude (Claude Code) | `Edit` / `Write` / `NotebookEdit` tool denies | **ENFORCED** | Denied by Claude Code permission rules. |
| Claude (Claude Code) | `Bash` prefix denies | **ENFORCED** | Verified: `python -c`, `touch`, and `powershell` were denied. |
| Claude (Claude Code) | MCP server deny rules (`mcp__<server>`) | **ENFORCED** | Verified: adding deny for codex/opencode wrappers removed their tools from the live session immediately |
| Claude (Claude Code) | Project settings reload | **OBSERVED** | `.claude/settings.json` edits took effect in the running session, so a developer edit to settings also takes effect immediately - hash check after every iteration is mandatory |
| Claude (Claude Code) | Allowlist via `permissions.defaultMode: "dontAsk"` | **CONFIGURED (NOT YET VERIFIED)** | Takes effect only in a new session and only if the session's permission mode is not overridden in the app. |
| Claude (Claude Code) | Shell output redirection (`Bash(* > *)`) | **NOT ENFORCED** | Verified: `Bash(* > *)` did not block `echo x > file`. |
| Claude (Claude Code) | Interpreter heredocs | **NOT ENFORCED** | Verified: `python - <<EOF` ran. |
| Claude (Claude Code) | Running test suites | **NOT ENFORCED** | Test runs execute developer-written code in Claude's environment. |
| Claude (Claude Code) | `git diff --output=<file>` | **NOT ENFORCED** | Can write files even when `Write`/`Edit` are denied. |
| Claude (Claude Code) | Malicious `.git/config` (`core.fsmonitor`, hooks) | **NOT ENFORCED** | Can execute arbitrary code on `git status` or other git commands. Audit `cat .git/config` before running git. |
| Antigravity (`agy --dangerously-skip-permissions`) | Filesystem isolation | **NO ISOLATION** | Verified: started in `sandbox-probe/`, Antigravity read `../test.txt` and wrote `../isolation-canary.txt`. |
| Antigravity (`agy --dangerously-skip-permissions`) | OS user boundary | **NO ISOLATION** | Runs as the same Windows user as Claude Code. |
| Antigravity (`agy --dangerously-skip-permissions`) | Environment variables | **NO ISOLATION** | Inherits all environment variables except `ANTHROPIC_*`. Verified: could see `CLAUDE_CODE_MESSAGING_TOKEN` and `ANTIGRAVITY_CSRF_TOKEN` by name. |
| Antigravity (`agy --dangerously-skip-permissions`) | `.claude/settings.json` & `CLAUDE.md` protection | **DETECTION ONLY** | Antigravity can edit both files (and did so legitimately in iteration 5). Detect via `git hash-object` comparison after every iteration. |
| Antigravity (`agy --dangerously-skip-permissions`) | Git command restrictions | **NO ISOLATION** | Can run any git command, including force push, branch deletion, and `git reset --hard`. |
| Antigravity / Git | Client pre-push hook | **SPEED BUMP** | see test below; bypassed by `--no-verify` |
| Antigravity (`agy --dangerously-skip-permissions`) | Prompt instructions & git branches | **COMPLIANCE-ONLY** | Prompt instructions ("do not touch outside...") and git branches are NOT isolation. |

## Mitigations
- **Real filesystem/process isolation:** Run the developer agent under a separate OS user, VM, Windows Sandbox, or WSL/dev container with **only** the project directory mounted.
- **Push & branch protection:** Server-side branch protection (blocking force pushes and branch deletion on `main`/`release`) is the only reliable push control.
- **Credential hygiene:** Keep no deploy credentials in the developer environment.
- **Token scrubbing:** Scrub sensitive tokens from the environment that launches Claude Code where possible.
- **Client-side hooks:** An optional client-side `pre-push` hook is a speed bump only (can be bypassed with `--no-verify` or edited by the developer agent). See [PUSH-HOOK-TEST.md](PUSH-HOOK-TEST.md) for the recorded T1-T5 test results.
