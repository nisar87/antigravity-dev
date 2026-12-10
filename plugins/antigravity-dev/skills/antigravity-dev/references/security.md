# Security: enforced vs not enforced

Enforced (when `security-check` passes):
- Environment scrubbing: agy is started by agy-guard.exe with an allowlisted environment (no tokens, no ANTHROPIC_*).
- Job Object: killing the guard (cancel, timeout, Claude exit) kills agy and every child.
- One dispatch per workspace (named mutex) and a machine-wide parallel limit (AGY_GUARD_MAX_PARALLEL, default 1).
- Optional config lock (`lock-config`): the same Windows user cannot write, create in, or re-ACL `.claude/` and
  `CLAUDE.md`. Gaps: renaming `.claude` or deleting `CLAUDE.md` through the parent folder is still possible ->
  `audit-pack` detects it (hash + lock check).

Not enforced (mode "supervised"):
- No filesystem isolation: agy runs as the same Windows user and can read/write anything that user can,
  including credential files on disk (~/.gemini, ~/.claude, ~/.ssh, git credentials).
- No network or git-push restriction: use server-side branch protection.

Real isolation needs a separate Windows account, Windows Sandbox or a WSL/Docker container with only the project
mapped, and an agy login inside it. See docs/SECURITY.md in the plugin repository. Never weaken these controls,
never disable the guard, and never run unattended.
