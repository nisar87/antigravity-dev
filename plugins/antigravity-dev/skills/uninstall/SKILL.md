---
name: uninstall
description: Restore global Claude settings modified by antigravity-dev and print the remaining Claude CLI uninstall commands.
disable-model-invocation: true
allowed-tools: Bash(python *agyctl.py*)
---

# Uninstall antigravity-dev

Run this command first to restore your user `settings.json` and remove the guard binary:

`python "${CLAUDE_PLUGIN_ROOT}/bin/agyctl.py" uninstall --data-dir "${CLAUDE_PLUGIN_DATA}"`

Then tell the user to exit Claude Code and run the remaining three commands in their terminal:

```powershell
claude plugin uninstall antigravity-dev@antigravity-dev
claude plugin prune -y
claude plugin marketplace remove agent-delegation-mcp
```

(Skip `claude plugin marketplace remove agent-delegation-mcp` if you use `agent-delegation` yourself.)
