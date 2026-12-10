# SessionStart hook in real Claude Code (REAL Claude CLI, haiku, no agy) - 2026-12-10

Command (run inside the E2E correction project, which has workflow state):
`claude -p "If your context contains any SessionStart hook output that begins with [antigravity-dev], quote its first two lines verbatim. Otherwise reply exactly: NO HOOK OUTPUT. Do not use any tools." --plugin-dir <repo>/plugins/antigravity-dev --model haiku`

Output (paths redacted):
```
SessionStart:startup hook success: [antigravity-dev] This is a supervised workflow project. To resume, the user runs /antigravity-dev:antigravity-dev. Do not dispatch or edit application files outside that workflow.
antigravity-dev workflow: C:\Users\<user>\AppData\Local\Packages\Claude_<pkg>\LocalCache\Local\antigravity-dev-test\proj-ef2f587c
```

=> On Windows, Claude Code runs the plugin hook command successfully (`python ... || exit 0`), and its stdout reaches
the session context. Outside workflow projects the hook prints nothing (SIMULATED tests
`test_hook_silent_outside_and_summary_inside`, `test_hook_command_survives_missing_python`; also the three E2E runs
started in projects without state and showed no hook output).

Side finding: the Claude desktop app is MSIX-packaged. Files that its child processes create under `%LOCALAPPDATA%`
are virtualized to `%LOCALAPPDATA%\Packages\Claude_<pkg>\LocalCache\Local\...`. All test roots of this milestone
(`%LOCALAPPDATA%\antigravity-dev-test`) therefore live there physically; processes outside the app (a normal
terminal) must use that path. `~/.claude` (under %USERPROFILE%, not AppData\Local) is not virtualized, so the plugin's
real data dir `${CLAUDE_PLUGIN_DATA}` is shared between the app and a terminal; agyctl's fallback data dir
`%LOCALAPPDATA%\antigravity-dev` would NOT be shared (the skill always passes --data-dir, see D7).
