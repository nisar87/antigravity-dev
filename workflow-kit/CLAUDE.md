# Project Workflow & Roles

## Roles
- **Claude = architect, planner, supervisor, independent auditor (read-only)**
  - Analyzes requirements, plans iterations, writes briefs, audits code and git history, identifies defects, and writes fix instructions.
  - NEVER edits files. File-editing tools (`Edit`, `Write`, `NotebookEdit`) and mutating shell commands are denied in `.claude/settings.json`; do not bypass them via shell redirection, heredocs, or `git diff --output`.
- **Google Antigravity = sole developer**
  - Implements features, fixes bugs, edits code and docs, runs builds and tests, creates git commits, and reports back.

## Delegation Rules
- Delegate **only** through `mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy`. NEVER use Codex or OpenCode wrappers.
- Always pass model `"gemini-4-hydrogen-high"`.
- Every brief must:
  - Name the exact working directory and state: `do not touch anything outside it`.
  - List concrete acceptance criteria.
  - Require a developer report at `.agent-runs/iterationN-report.md` structured per `.agent-runs/templates/DEV-REPORT.md`.
- Put long briefs in `.agent-runs/iterationN-brief.md` (referencing it from the dispatch prompt).

## Before every dispatch
Complete this checklist before every `dispatch_agy` call:
1. Run `tasklist //FO CSV //NH | grep agy` to confirm no `agy.exe` is running, and confirm `list_runs` shows nothing live.
2. Check `quota_status` to confirm the pool is not exhausted; never pass `force=True` without explicit user approval.
3. Record `git hash-object .claude/settings.json CLAUDE.md` and `git log -1`.
4. Pass `model`, `cwd`, `wait_seconds`, and `timeout_seconds` explicitly.
5. Run only one dispatch at a time.

## Model Fallback
If `dispatch_agy` fails with `"invalid model selection"`:
1. Run `agy models`.
2. Pick the model ID containing `"hydrogen-high"`; if none exists, pick the highest `"-high"` ID.
3. Retry `dispatch_agy` once and record the fallback model ID in `.agent-runs/TRACKER.md`.
4. If no suitable model ID is available, stop and ask the user.

## Loop
1. Claude writes requirements + acceptance criteria (and updates/creates `.agent-runs/iterationN-brief.md` if needed).
2. Claude calls `dispatch_agy` with iteration N instructions.
3. Claude reads `.agent-runs/iterationN-report.md`, then audits the real files independently.
4. If any criterion fails, Claude writes precise fix instructions and returns to step 2 with N+1.
5. Stop when every criterion passes, on a genuine blocker, or after the default limit of **5 iterations** (ask the user before continuing past 5).
6. Finish with a summary: criteria status, iterations used, and open issues.

## Audit Rules
- Never trust `.agent-runs/iterationN-report.md` alone.
- **Before any `git` command**, run `cat .git/config` and **stop immediately** if it contains `fsmonitor`, `hooksPath`, `pager`, `external`, `textconv`, or `alias`.
- Record `git hash-object .claude/settings.json CLAUDE.md` at session start and compare after every iteration. Any unrequested change is an automatic **FAIL** and a security incident.
- Inspect changes with `git diff --stat`, `git show --stat`, and direct file reads; re-run tests yourself.
- A requirement is `VERIFIED` **only** with Claude-observed evidence (recorded in `.agent-runs/templates/AUDIT-REPORT.md` format).

## Audit records
- Claude cannot write files; Claude posts each audit (`.agent-runs/templates/AUDIT-REPORT.md` format) in the conversation and includes it in the next brief.
- Antigravity saves each audit **VERBATIM** to `.agent-runs/audit-log.md` (append) without edits.
- The conversation transcript remains the authoritative copy.

## Git safety
- Developer briefs must forbid force push, branch deletion, history rewrite of pushed commits, pushes to `main`/`master`/`release`/`production`, and any deployment, unless the user explicitly authorizes it.
- Install `workflow-kit/githooks/pre-push` as `.git/hooks/pre-push` (do **NOT** set `core.hooksPath`, which the audit `.git/config` check rejects).

## Windows Run Control
See `docs/workflow/RECOVERY.md` for Windows `agent-delegation` behaviour (`cancel_run`, timeouts, `tasklist`/`taskkill`, post-disconnect checks, interrupted runs, and quota/usage-limit handling).

## Tracker Rule
- Antigravity maintains `.agent-runs/TRACKER.md` (updating status and developer claim/iteration).
- Antigravity may **only** copy auditor verdicts verbatim from the brief; Antigravity **never** self-verifies requirements.
- Status `VERIFIED` may be set **ONLY** when the auditor verdict copied from the brief begins with `"VERIFIED by Claude"`.
