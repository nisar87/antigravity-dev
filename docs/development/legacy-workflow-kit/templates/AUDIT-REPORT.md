# Audit Report — Iteration <N>

## Iteration
- Iteration: `<N>`
- Brief: `.agent-runs/iteration<N>-brief.md` (or inline prompt)
- Dev report: `.agent-runs/iteration<N>-report.md`

## Commits audited
- `<short-sha>` — `<commit message>`

## Settings/CLAUDE.md hashes before/after
- Baseline (`git hash-object .claude/settings.json CLAUDE.md`):
  - `.claude/settings.json`: `<before-sha>` -> `<after-sha>` (`UNCHANGED` | `CHANGED`)
  - `CLAUDE.md`: `<before-sha>` -> `<after-sha>` (`UNCHANGED` | `CHANGED`)

## .git/config check
- Ran `cat .git/config` before git inspection: `<CLEAN | BLOCKED (reason)>`

## Files reviewed
- `<path>`

## Commands Claude ran with results
- `<command>` — exit code `<code>` (`<observed result>`)

## Criteria table
| ID | Criterion | Verdict | Observed Evidence |
| --- | --- | --- | --- |
| AC-1 | <Criterion> | `PASS` / `FAIL` | <Exact file/command evidence observed by Claude> |

## Findings
- `AUD-<N>-01` (`<HIGH|MEDIUM|LOW>`): <Description, file/line, and required fix>

## Next instructions
- <Proceed to iteration N+1 with fix brief | Stop — all criteria PASS | Escalate blocker to user>
