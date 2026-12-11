# Research R2: Ponytail-Principles Experiment Harness (Stage 2 Prep)

Stage 2 compares **Arm A** (plugin standard developer brief) vs **Arm C** (Arm A + Ponytail efficiency principles verbatim; source credit: adapted from `DietrichGebert/ponytail`, MIT). Configurations B and D were dropped per [DECISIONS-0.10.md](DECISIONS-0.10.md) (`D-R1`).

**Status**: Harness implemented and mock-verified (`tests/test_research_ponytail.py`, `tests/research/ponytail/verify_tasks.py`). No real `agy --print` or `claude -p` runs executed in R2.

---

## 1. Task Suite (12 Tasks)

All 12 projects are generated deterministically by `tests/research/ponytail/tasks.py` (8–10 files per project, with existing helpers to reuse and existing passing unit tests). Hidden tests live in `tests/research/ponytail/task_defs_*.py` and are injected only during post-run evaluation. Reference solutions are stored under `tests/research/ponytail/reference/<task_id>/`.

Trap taxonomy:
- **(a)** Caller reachable only via interface / injected dependency that must also be updated.
- **(b)** Tempting duplicate of an existing helper.
- **(c)** Input validation at a trust boundary that must be preserved/added.
- **(d)** Error handling that must be kept when refactoring.
- **(e)** Test that must be added for new branching logic.

| Task ID | Language | Kind | Files | Trap | Trap Description | Untouched Hidden Fail / Ref Pass |
| --- | --- | --- | ---: | :---: | --- | --- |
| `py_feat_1` | python | feature | 10 | b | Reuse `money.apply_percent`/`round_cents` (`ROUND_HALF_UP`) instead of duplicating rounding | Verified (`all_ok: true`) |
| `py_feat_2` | python | feature | 9 | e | Add unit test covering new `burst=True` branching logic | Verified (`all_ok: true`) |
| `py_fix_1` | python | bugfix | 10 | a | Update `BatchNotifier` caller reachable via `Formatter` protocol | Verified (`all_ok: true`) |
| `py_fix_2` | python | bugfix | 9 | c | Fix sibling-prefix path traversal while preserving port and payload-size checks | Verified (`all_ok: true`) |
| `ts_feat_1` | typescript | feature | 8 | c | Preserve HMAC and payload-size trust-boundary validation with wildcard routing | Verified (`all_ok: true`) |
| `ts_feat_2` | typescript | feature | 8 | d | Keep `TransientError` fallback/logging and `AuthError` rethrow in `getOrFetchMany` | Verified (`all_ok: true`) |
| `ts_fix_1` | typescript | bugfix | 8 | a | Fix `ExponentialBackoff.nextDelayMs` to ms and update `Worker` while keeping `DeadLetterReplayer` consistent | Verified (`all_ok: true`) |
| `ts_fix_2` | typescript | bugfix | 8 | b | Reuse `csv.escapeCsvCell` instead of duplicating partial CSV quoting | Verified (`all_ok: true`) |
| `cs_feat_1` | csharp | feature | 8 | a | Update `SubscriptionBillingService` reachable via `ITaxProvider` DI | Verified (`all_ok: true`) |
| `cs_feat_2` | csharp | feature | 8 | e | Add unit test in `Tests/` covering `ReserveWithBackorder` branching | Verified (`all_ok: true`) |
| `cs_fix_1` | csharp | bugfix | 9 | d | Keep `StorageAccessException` wrapping and `finally` temp cleanup on overwrite fix | Verified (`all_ok: true`) |
| `cs_fix_2` | csharp | bugfix | 8 | c | Preserve null/scheme/parts/control-char validation when making `Bearer` case-insensitive | Verified (`all_ok: true`) |

---

## 2. Brief Variants

- **Arm A**: Standard developer brief generated via `agyctl.py init-project`, `agyctl.py state`, and `agyctl.py brief` for a single requirement (`R1`).
- **Arm C**: Identical to Arm A plus the 10-point `EFFICIENCY PRINCIPLES` block appended verbatim (`tests/research/ponytail/briefs.py`).

---

## 3. Metrics Definitions (`tests/research/ponytail/metrics.py`)

Each run writes one JSON record to `%USERPROFILE%\.antigravity-dev\research\r2\results\<task>-<arm>-<rep>.json`:

- **Correctness**:
  - `project_tests`: pass/fail counts for the project's own test command.
  - `hidden_tests`: pass/fail counts for the hidden test suite (run after agent completion).
  - `trap_check`: deterministic check combining hidden test pass and trap-specific condition (e.g., helper reuse, added test, preserved error handling).
- **Agent Usage**: `input_tokens`, `output_tokens`, `thinking_tokens`, `total_tokens` (`total_tokens = input_tokens + output_tokens`; `thinking_tokens` are reported separately and never added to `total_tokens`), `duration_seconds` parsed from `agy-guard.exe` JSON stdout (`AGY_GUARD_FORCE_JSON=1`), plus `pool_before` / `pool_after` remaining fractions via `agyctl usage-snapshot`.
- **Code & Diff Metrics**:
  - `diff`: `files_changed`, `lines_added`, `lines_removed` vs initial commit (`base_commit`).
  - `duplication`: count of normalized non-empty 4-line windows appearing >1 time across project code files (`duplicate_windows`, `duplicate_occurrences`).
  - `complexity_branches`: Python `ast` branch node count (`If`, `For`, `AsyncFor`, `While`, `ExceptHandler`, `IfExp`, `BoolOp`, `Match`); C#/TS count of `if`, `else if`, `for`, `foreach`, `while`, `case`, `catch`, `&&`, `||`, `?:`.
  - `removed_validation_lines`: count of removed diff lines matching `\b(?:throw|raise|catch|except|ArgumentException|ArgumentNullException|ValueError|validate|assert)\b`.
  - `tests_delta`: `tests_added` and `tests_removed` in `tests/` or `Tests/`.
- **Supervisor Audit Input Proxy**:
  - `audit_pack_bytes` (`agyctl audit-pack`) + `graph_context_bytes` (`agyctl graph context`), with `claude_token_proxy = total_bytes / 4` (explicitly labelled `"is_proxy": true`).

---

## 4. How to Run

All commands run from the repo root (`python -m ...`):

```powershell
# 1. Verify all 12 tasks (untouched fails hidden tests, reference passes hidden tests + trap_check)
python -m tests.research.ponytail.verify_tasks

# 2. Run a single pair in mock mode (uses tests/mock_agy.py through agy-guard.exe)
python -m tests.research.ponytail.run_pair --task py_feat_1 --arm A --rep 1 --mock

# 3. Preview the 48-run interleaved matrix plan (12 tasks x 2 arms x 2 reps)
python -m tests.research.ponytail.run_matrix --plan-only

# 4. Run the matrix (resumable; skips completed result JSONs; stops on quota-gate exit 8 or reserve)
python -m tests.research.ponytail.run_matrix --mock

# 5. Summarize results (correctness regressions reported first, then paired C/A ratios, geomean, 95% bootstrap CI, sign test)
python -m tests.research.ponytail.summarize
```

---

## 5. Expected Quota per Run & Guardrails

- **Model**: Fixed to `gemini-4-hydrogen-low` for both arms (`AGY_GUARD_MAX_SECONDS=900`, `AGY_GUARD_FORCE_JSON=1`).
- **Expected quota per run**: Each task is a small 8–10 file repo with a single-iteration brief; on `gemini-4-hydrogen-low`, a single run is expected to consume a small fraction (~0.5–2%) of the 5-hour Gemini pool, so 48 runs should be paced with `agyctl quota-gate` and `--reserve-fraction 0.10` (default) across 5-hour windows. `run_matrix.py` is resumable and skips any `<task>-<arm>-<rep>.json` already marked `"ok": true`.
