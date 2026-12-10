# Slash-name and substitution probe (REAL Claude CLI, no agy) - 2026-12-10

Probe SKILL.md body: `ROOT=${CLAUDE_PLUGIN_ROOT} DATA=${CLAUDE_PLUGIN_DATA} SKILL=${CLAUDE_SKILL_DIR} ARGS=$ARGUMENTS`
Run from a throwaway dir under %LOCALAPPDATA%\antigravity-dev-test\probe, model haiku.

1. `claude -p "/antigravity-dev:antigravity-dev hello" --plugin-dir <repo>/plugins/antigravity-dev`
   -> `ROOT=C:/Users/<user>/AppData/Local/Temp/antigravity-dev-plugin/plugins/antigravity-dev DATA=C:/Users/<user>/.claude/plugins/data/antigravity-dev-inline SKILL=<ROOT>/skills/antigravity-dev ARGS=hello` (rc 0)
   => the skill is invoked as `/antigravity-dev:antigravity-dev`; all three variables and $ARGUMENTS are substituted in skill text.
2. `claude -p "/antigravity-dev hello2" --plugin-dir ...` -> NOT the skill (the model answered the text as an ordinary prompt).
   => the short form `/antigravity-dev` does NOT work in Claude Code 2.1.337. Use `/antigravity-dev:antigravity-dev`.

Side effect observed: with --plugin-dir the data dir is `~/.claude/plugins/data/antigravity-dev-inline` (Claude Code creates it on first reference; agyctl only writes there when given --data-dir).
