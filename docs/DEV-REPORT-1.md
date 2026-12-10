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
| 3dbb386 | DEV-REPORT-1 |
| (checkpoint commit) | `Checkpoint: Claude dev exception ends` - REQUIREMENTS statuses made strict, this section |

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

## Checkpoint: Claude dev exception ends (2026-12-10, on supervisor request)

Antigravity's quota is restored, so Claude's implementation exception ends here. Antigravity is the sole developer again.
No new features were added at the checkpoint. The only changes are documentation: `REQUIREMENTS.md` statuses and this section.

Checkpoint verification:

| Command | Result |
| --- | --- |
| `git status --porcelain` (before) | empty; `tests/helpers.py` and `tests/test_scenarios.py` were already committed in 4b7b9dd |
| `python -B -W ignore -m unittest discover -s tests` | `Ran 66 tests in 144.4s OK` |
| process check (Win32_Process: agy-guard.exe; python with mock_agy/fake_agy/run_e2e/unittest) | 0 and 0 running |

Test counts: **SIMULATED: 66 unittest tests, all passing.** **REAL: 3 e2e orchestration runs, 2 slash-name probes,
1 hook probe, 1 clean-config install sequence (15 commands). All behaved as expected.** None used real agy `--print`.

Requirement status rule: IMPLEMENTED only where passing SIMULATED or REAL tests cover the whole requirement. These
are OPEN: R-06, R-09, R-17, R-28, R-38, R-40, R-45, R-47.

### Unfinished, by STEP of the brief

- STEP 0: done.
- STEP 1: done. Open question D16: claude.ai refuses plugins with files in `bin/` (Claude Code itself loads them).
- STEP 2: `login` is tested only in dry-run (IT-11). `install-deps` is tested only against a fake winget; the
  publisher strings were never checked against real `winget show` output (IT-16).
- STEP 3: tiering and fallback are tested only on mock model lists (IT-05). Real 429 through the guard: IT-02.
- STEP 4: done (SIMULATED). Real agy through the guard: IT-01, IT-03, IT-04, IT-08.
- STEP 5: elevated `unlock-config` untested (IT-15). The isolation options are documentation only; none is implemented.
- STEP 6: done (11 scenario tests + 3 REAL e2e runs).
- STEP 7: clean-config install done. The Windows Sandbox OS-clean test is a kit only and was not run (IT-12, IT-13).
- STEP 8: the loop has been exercised only by the 3 e2e runs against the mock. Untested: parallel/worktree flow
  (IT-17), resume after a real interruption (IT-09), and resume/compact hook sources (IT-14).
- STEP 9: done. Real-agy items are listed in `INTEGRATION-TESTS-PENDING.md`.

### Known defects / weaknesses

1. In a clean config, the dependency is installed only after the `agent-delegation-mcp` marketplace has been added.
2. Config lock: renaming `.claude` and deleting `CLAUDE.md` through the parent folder are still possible. This is detected, not blocked.
3. `allowed-tools`: `Bash(python *agyctl.py*)` also matches `python -c ... agyctl.py`, and `Bash(git diff*)` allows `--output=`.
   Both are forbidden only by skill rules.
4. The state mirror lives in the same user's data dir. It detects tampering only; a forger who rewrites both copies consistently is not detected.
5. The semaphore's max count is fixed by the first running guard. A guard killed with `taskkill /F` while other
   guards run leaks one slot until every guard exits.
6. The guard mutex keys on `--print` only. `-p` / `--prompt` dispatches would not be serialized (agent-delegation 1.13.2 uses `--print`).
7. agyctl's fallback data dir (`%LOCALAPPDATA%\antigravity-dev`) is virtualized by the MSIX desktop app. The skill avoids it by always passing `--data-dir`.
8. `agyctl test` runs developer code in Claude's environment.
9. Locked test fixture leftover. Its physical path is `%LOCALAPPDATA%\Packages\Claude_<pkg>\LocalCache\Local\antigravity-dev-test\locked-fixture`.
   Removing it needs an elevated cleanup (`SECURITY.md`).
