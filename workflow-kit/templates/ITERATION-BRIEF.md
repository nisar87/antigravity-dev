# Iteration <N> Brief

## Working Directory & Scope
- Working directory: `<absolute-path-to-repo>`
- **Do not touch anything outside this directory.**
- Do not amend or rewrite existing commits.
- Never write any secret value anywhere.

## Model & Delegation
- Tool: `mcp__plugin_agent-delegation_agy-wrapper__dispatch_agy`
- Model: `gemini-4-hydrogen-high`

## Objective
- <Clear statement of what to build, fix, or verify>

## Acceptance Criteria
1. <Criterion 1>
2. <Criterion 2>

## Tracker Update (if applicable)
- Copy these auditor verdicts **verbatim** into `.agent-runs/TRACKER.md`:
  - `<ID>`: `"<exact verbatim verdict>"`

## Required Deliverables
- Write `.agent-runs/iteration<N>-report.md` following `.agent-runs/templates/DEV-REPORT.md`.
- Commit all intended changes with a clean working tree (`git status --porcelain` empty).
