# Example Prompts

All commands are run inside Claude Code using the full plugin-qualified slash command:

```text
/antigravity-dev:antigravity-dev ["project path"] <requirements | resume>
```

If your project path has spaces, wrap it in double quotes (for example `"<home>\my project"`), or `cd` into the project and pass `.`.

---

## 1. New Small App

```text
/antigravity-dev:antigravity-dev . Create a Python CLI todo manager using stdlib only (add, list, done, delete) with JSON persistence and unit tests.
```

**What to expect:**
- First-time `ensure` check (if not yet set up), then one confirmation for project init (`.agent-runs/antigravity-dev/`), requirements (`R1..Rn`), and iteration budget (default 5).
- Claude selects a `-low` or `-medium` model, dispatches `agy`, reads the generated files and `audit-pack`, runs the unit tests itself, and marks requirements `VERIFIED` only after tests pass.

## 2. Add Feature to Existing Project

```text
/antigravity-dev:antigravity-dev . Add CSV export (`--format csv`) to the existing report command, keeping backward compatibility with JSON output and adding tests.
```

**What to expect:**
- `agyctl detect` inspects the existing repository without executing code.
- Claude briefs `agy` on the new requirements, audits the diff (`audit-pack` + `graph context`), runs the full existing + new test suite, and verifies no regressions.

## 3. Fix Failing Tests

```text
/antigravity-dev:antigravity-dev . Investigate and fix the failing unit tests in tests/test_parser.py without weakening any assertions.
```

**What to expect:**
- Claude runs `agyctl test` first to confirm the baseline failure, briefs `agy` with the exact failing test names, and after `agy` commits a fix, independently re-runs the test suite to verify.

## 4. Refactor with Tests

```text
/antigravity-dev:antigravity-dev . Refactor src/billing.py to extract tax calculation into a pure helper function; all existing tests must continue to pass and add edge-case tests for zero and negative amounts.
```

**What to expect:**
- Claude enforces that existing behaviour is preserved (re-running existing tests) and checks that new edge-case tests are added and pass before marking `VERIFIED`.

## 5. Bug from Issue Text

```text
/antigravity-dev:antigravity-dev . Fix bug: "Passing an empty config file crashes with KeyError: 'timeout' instead of using the 30s default." Add a regression test.
```

**What to expect:**
- Claude turns the issue description into concrete acceptance criteria (`R1`: empty config falls back to 30s default; `R2`: regression test covers empty config), dispatches `agy`, and verifies both the fix and the new test.

## 6. Resume an Interrupted Session

```text
/antigravity-dev:antigravity-dev resume
```

Or targeting a specific directory:

```text
/antigravity-dev:antigravity-dev "<home>\my project" resume
```

**What to expect:**
- Reads saved state from `<project>\.agent-runs\antigravity-dev\state.json` (and pending requirements if resuming right after initial setup restart).
- Runs `summary`, `preflight`, and `reap` (cleaning up any orphaned processes) and continues from the next pending requirement or open finding.

## 7. Status / Report Check

```text
/antigravity-dev:antigravity-dev . Report current workflow status, verified requirements, open findings, and remaining budget without dispatching agy.
```

**What to expect:**
- Claude runs `agyctl summary .` and reads `.agent-runs/antigravity-dev/TRACKER.md` to summarize progress, without spending `agy` quota.

## 8. Budget-Limited Run

```text
/antigravity-dev:antigravity-dev . Implement input validation for the signup endpoint and add unit tests. Budget: 2 iterations max.
```

**What to expect:**
- In the confirmation step, Claude sets the iteration budget to `2`.
- If the task is not `VERIFIED` within 2 iterations, the workflow stops cleanly at the budget limit and reports remaining open findings so you can decide whether to raise the budget.
