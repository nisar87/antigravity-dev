# User-assisted OS-clean install test (Windows Sandbox) - NOT YET RUN

Goal: prove that a Windows machine with ONLY Claude Code installed can reach a working setup through
`/antigravity-dev:antigravity-dev` (ensure -> consent -> install-deps -> login -> restart). This cannot be tested on the
development machine (Python/uv/git/agy are already installed). Everything happens inside a disposable sandbox;
nothing touches the host. Label: REAL (real winget, real Claude, real agy login; a dispatch uses Gemini quota).

Prerequisites (host): Windows 11 Pro/Enterprise with the "Windows Sandbox" optional feature enabled (needs admin
and a reboot - the user decides), a Claude account, a Google account for Antigravity.

1. Copy `antigravity-dev-sandbox.wsb`, set `<HostFolder>` to your checkout path, double-click it.
2. In the sandbox: open PowerShell, install Claude Code the official way (for example the native installer from the
   Claude Code docs, or `winget install Anthropic.ClaudeCode` if available); run `claude` once and sign in.
   Record `claude --version`. Do NOT install Python, uv, git or agy yourself.
3. Python is needed to run agyctl itself. Record what happens when you invoke the command in step 5 without Python:
   expected - the SessionStart hook stays silent (`|| exit 0`) and the skill's first `python ...` call fails. This is a
   known gap (see INTEGRATION-TESTS-PENDING.md, item "bootstrap without Python"); install Python via
   `winget install --id Python.Python.3.12 --exact --source winget` when the skill tells you to, then restart.
4. Copy the read-only mapped repo to a writable folder: `Copy-Item -Recurse $HOME\Desktop\antigravity-dev-plugin C:\adp`
   Then: `claude plugin marketplace add artcar12/agent-delegation-mcp`, `claude plugin marketplace add C:\adp`,
   `claude plugin install antigravity-dev@antigravity-dev`. Record all output.
5. `mkdir C:\demo; cd C:\demo; git init` (after git exists), start `claude`, run `/antigravity-dev:antigravity-dev C:\demo resume`.
   Expected `ensure` actions in order: consent_install_deps (uv, git, agy) -> agy_login -> restart_claude.
   Approve each; record the winget publisher check output and the agy sign-in window.
6. Restart Claude, re-run the command: expected `actions: ["none"]`, `security-check` ok.
7. Optional (uses Gemini quota; only after 2026-12-17 00:15 UTC): give one tiny requirement with budget 1 and let it
   run one real iteration. Record the transcript.
8. Close the sandbox (everything is discarded). Save notes/screenshots on the host and add them to docs/evidence/.
