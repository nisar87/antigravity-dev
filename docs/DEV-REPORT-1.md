# DEV-REPORT-1 - plugin milestone 1 (developer session, 2026-12-10)

Authorized exception: Claude implements the plugin infrastructure directly (Antigravity quota exhausted until
2026-12-17 ~00:15 UTC). Nothing here is production-ready; every row in `REQUIREMENTS.md` awaits the supervisor audit.

## Commits

| Commit | Content |
| --- | --- |
| 979d1df | Verbatim import of `antigravity-dev/` and `workflow-kit/` from AI-Delegation-Test @ 5f71cdf (git archive) |
| 558241a | Marketplace layout; handoff saved verbatim; tests re-pathed (14 OK) |
| a2abf39 | Manifests, hook, guard mutex/semaphore/prefix (rebuilt), agyctl workflow commands, mock agy |
| 4b7b9dd | SIMULATED suites (66 OK), SKILL.md + references, lock fixes, hook fix |
| b685a43 | Docs, REAL evidence (e2e x3, clean install, hook, slash name), skill Bash-only rule |
| (this commit) | DEV-REPORT-1 |

## Test counts

| Suite | Tests | Label | Result |
| --- | --- | --- | --- |
| tests/test_guard.py | 9 | SIMULATED (fake_agy) | OK (unchanged from iteration 11) |
| tests/test_agyctl.py | 5 | SIMULATED | OK (lock-stub test replaced by implemented-behaviour test) |
| tests/test_guard_ext.py | 7 | SIMULATED (mock_agy via guard) | OK |
| tests/test_scenarios.py | 11 | SIMULATED (guard + mock + agyctl, tasklist) | OK |
| tests/test_agyctl_ext.py | 23 | SIMULATED | OK |
| tests/test_config_lock.py | 4 | SIMULATED (no agy/Claude; real NTFS ACLs on the fixed fixture) | OK |
| tests/test_distribution.py | 7 | SIMULATED (static) | OK |
| **Total unittest** | **66** | SIMULATED | `python -B -m unittest discover -s tests` -> `Ran 66 tests in 139.2s OK` |
| tests/e2e/run_e2e.py success | 1 run | REAL Claude (sonnet) + real agent-delegation MCP, mock agy | as expected, 79 s, $0.46 |
| tests/e2e/run_e2e.py correction | 1 run | REAL, mock agy | as expected, 93 s, $0.45 |
| tests/e2e/run_e2e.py quota | 1 run | REAL, mock agy | as expected, 60 s, $0.32 |
| slash-name probe | 2 runs | REAL Claude (haiku) | `docs/evidence/slash-name-probe.md` |
| hook probe | 1 run | REAL Claude (haiku) | `docs/evidence/hook-real.md` |
| clean-config install | 15 commands | REAL Claude CLI (no model call) | `docs/evidence/clean-install.md` |

No test called the real agy with `--print`; real agy calls made: `agy --version`, `agy --help`, `agy models`
(the last also via `agyctl models` during development, before tests switched to the mock).

## Commands run (main ones, in order) and results

| Command | Result |
| --- | --- |
| `git -C <test-repo> archive 5f71cdf antigravity-dev workflow-kit \| tar -x` | 19 files imported; test repo untouched (`git status` clean) |
| `python -B -m unittest discover -s tests` (after re-path) | 14 OK |
| subagent doc lookup (code.claude.com plugin/marketplace/skills/hooks reference) | dependency string form, top-level `allowCrossMarketplaceDependenciesOn`, no auto-add of the dependency marketplace |
| `claude plugin validate .` / `claude plugin validate plugins/antigravity-dev` | passed / passed with warnings (bin/ files refused by claude.ai directory, README in plugin folder, icon; Claude Code loads it) |
| `claude -p "/antigravity-dev:antigravity-dev hello" --plugin-dir ... --model haiku` | skill ran; `${CLAUDE_PLUGIN_ROOT}`, `${CLAUDE_PLUGIN_DATA}`, `${CLAUDE_SKILL_DIR}`, `$ARGUMENTS` substituted |
| `claude -p "/antigravity-dev hello2" ...` | NOT the skill (short form does not resolve) |
| `agy --help`, `agy models` | no login subcommand; 20 model ids incl. gemini-4-{hydrogen,carbon,neon}-{low,medium,high,xhigh}, claude-*/gpt-* pool |
| `guard\build.cmd` (csc v4.0.30319) | rc 0, agy-guard.exe 19968 bytes |
| `agyctl lock-config` + `check-lock --probe` on the fixture | write/create/re-ACL BLOCKED; rename `.claude` via parent and delete `CLAUDE.md` POSSIBLE (reported) |
| `python tests/e2e/run_e2e.py success\|correction\|quota` | see evidence files |
| clean-config install sequence (15 commands) | see `clean-install.md` |
| `python -B -m unittest discover -s tests` (final) | 66 OK |

## Bugs found by my own tests during this milestone (fixed)

1. Hook command `... 2>nul \|\| exit /b 0` failed under Git Bash (`exit: /b: numeric argument required`) and created a
   file named `nul`; now `... \|\| exit 0` (works in cmd, Git Bash, PowerShell 7). Test: `test_hook_command_survives_missing_python`.
2. First lock design left the user's inherited Full Control in place (re-ACL possible) -> inheritance broken, user RX.
3. Re-locking failed on already-locked items (owner no longer has WRITE_DAC) -> skip locked items.
4. `init-project` under-reported TRACKER.md as created.
5. E2E harness: `subprocess` could not start `claude` (npm shim) -> resolve `claude.cmd`.
6. mock: agent-delegation's quota probe `agy -p /usage` consumed a scenario step -> answered separately.
7. E2E success run: the model first used the PowerShell tool and chained `; echo $?` (both need approval) -> SKILL.md
   now says Bash only, one command per call; the next two runs had no denied calls.

## Open issues / not done

- Everything needing real agy quota: `docs/INTEGRATION-TESTS-PENDING.md` (IT-01..IT-17).
- Dependency is not auto-fetched in a clean config: users must add `artcar12/agent-delegation-mcp` first (README).
- Elevated `unlock-config` not tested (needs UAC); the locked fixture is a leftover needing an elevated cleanup
  (`docs/SECURITY.md`, note the MSIX-virtualized physical path).
- Config lock gaps: `.claude` rename and `CLAUDE.md` delete through the parent folder remain possible (detected, not blocked).
- `allowed-tools` pattern `Bash(python *agyctl.py*)` (as specified) also matches `python -c ... agyctl.py`; tighter
  pattern proposed in SECURITY.md. `Bash(git diff*)` admits `--output=`; forbidden by skill rule only.
- Bootstrap without Python is impossible (agyctl is Python): IT-13.
- `bin/` placement triggers a claude.ai directory warning (D16).
- Side effects outside the repo, caused by Claude Code itself: `claude --plugin-dir` created the empty directory
  `~/.claude/plugins/data/antigravity-dev-inline` (Claude Code creates it on first `${CLAUDE_PLUGIN_DATA}` reference;
  agyctl wrote nothing there because tests set `AGYCTL_DATA_DIR`), and the REAL `claude -p` runs wrote their session
  transcripts under `~/.claude/projects/` as every Claude session does. No settings, plugins or skills were changed.
- E2E evidence shows the model sometimes chose `--tier simple` (low) for the single trivial requirement - expected
  under the skill text, but worth a supervisor opinion.
