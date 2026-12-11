# Security: enforced vs not enforced

Enforced (when `security-check` passes and dispatch hooks are active):
- Authoritative dispatch gate hooks: `PreToolUse` (`hook-pre-dispatch`, fail-closed `|| exit 2`, 45 s internal hard deadline against a 90 s hook timeout) verifies Windows platform, guard path/manifest hash, zero HKCU/HKLM/process_env conflicts, fresh MCP server age, no foreign unguarded `agy.exe`, allowed model in config, known/above-reserve quota, and zero unresolved incidents before every `dispatch_agy`. `PostToolUse` (`hook-post-dispatch`) is the backstop if a pre-hook ever fails to run: it verifies the wrapper run record and live process tree; on bypass, it terminates only processes proven to belong to that run, records any other unguarded `agy.exe` PIDs for inspection without terminating them, logs an incident, and blocks further dispatches until `agyctl repair` succeeds. Supervisors must never bypass these hooks.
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
- Hooks against a user who disables them: hooks are not a security boundary against a user who disables or edits plugin hooks. If `PreToolUse` fails to run, the `PostToolUse` (`hook-post-dispatch`) check acts as the backstop while hooks remain enabled.

Real isolation needs a separate Windows account, Windows Sandbox or a WSL/Docker container with only the project
mapped, and an agy login inside it. See docs/SECURITY.md in the plugin repository. Never weaken these controls,
never disable the guard, and never run unattended.
