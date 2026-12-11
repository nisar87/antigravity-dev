# Third-Party Notices

`antigravity-dev` is licensed under the MIT License (see [LICENSE](LICENSE)).

## Runtime Dependencies (Installed Separately, Not Bundled)

- **agent-delegation** (`artcar12/agent-delegation-mcp`)
  - License: MIT
  - Usage: Required Claude Code plugin dependency declared in `plugin.json` (`agent-delegation@agent-delegation-mcp`) and installed separately by the user via `claude plugin marketplace add artcar12/agent-delegation-mcp`. Not bundled in this repository.

## Reimplemented Ideas (No Code Copied)

The following MIT-licensed projects inspired specific design patterns that were independently reimplemented in `antigravity-dev` without copying source code:

- **vibecode** (MIT) — structured JSON output parsing for `agy` dispatches (`AGY_GUARD_FORCE_JSON=1`, `agyctl run-result --from-run`).
- **claude-orchestrator** (MIT) — token/outcome tracking and compaction capsule concepts.
- **pragmatic-orchestration** (MIT) — masked-failure pipe lint in `agyctl test` and compaction state preservation.
- **ponytail** (`DietrichGebert/ponytail`, MIT) — efficiency principles block adapted in the R2 Stage 2 experiment brief variant C (`tests/research/ponytail/`).

## Third-Party Products Installed by the User

- **Google Antigravity CLI (`agy`)** — proprietary/third-party product installed and authenticated separately by the user with their own Google account.
- **Claude Code (`claude`)** — third-party product by Anthropic installed and authenticated separately by the user.
- **Python 3.12**, **uv**, and **Git for Windows** — third-party tools installed by the user (or via `winget` on explicit user consent).
