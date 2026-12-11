# Research R4: Ponytail-principles experiment results (Stage 2)

**What was run.**
- Arm **A**: the standard developer brief.
- Arm **C**: A + the 10-point `EFFICIENCY PRINCIPLES` block.
- The harness is [R2-HARNESS.md](R2-HARNESS.md): 12 tasks × 2 arms × 2 reps = **48 real agy runs**.
- Every run went through `tests/research/ponytail/run_matrix.py` via `agy-guard.exe`, with model `gemini-4-hydrogen-low` in both arms and `quota-gate` before each run.
- Runs were one at a time, under a clean `env -i` environment, with `--reserve-fraction 0.15`.
- Data dir: the harness default, a throwaway `<home>\.antigravity-dev\research\r2\data`. Guard: the committed `tools/agy-guard.exe`, SHA-256 matching `guard/agy-guard.exe.sha256`.

**When.** 2026-12-10, 19:28–21:32 UTC.

**Raw data** (redacted): [raw/r4/](raw/r4/).
- `results/*.json`: the 48 run records.
- `summary.out`: `summarize.py` output.
- `usage-start/end.json`, `matrix-*.out/err`, `resume.log`.

## Run log and harness notes

| # | Event | Handling |
|---|---|---|
| N-1 | The first `run_matrix` pass stopped after 5 runs with rc 8, `stopped_reason: quota_gate`. A manual `quota-gate` at 19:40Z returned `{"blocked": true, "reason": "quota_unknown", "resume_after_utc": null}` while the Gemini 5h pool was at 0.68. | Transient: `agy usage --json` failed at that moment. At 19:42–19:44Z, `fetch_usage()` returned `known` and three `quota-gate` calls returned `blocked: false` (min_remaining 0.68). The runner was **resumed** (it is resumable). A retry loop would re-run only if a fresh gate passed after 120 s (max 5 retries), and stop on any real block. It was never needed again: pass 2 executed the remaining 43 runs, rc 0 ([resume.log](raw/r4/resume.log)). |
| N-2 | No harness errors or tracebacks (`matrix-*.err` empty). All 48 runs: `agy_exit_code` 0, `agy_status` SUCCESS, non-zero tokens. | — |
| N-3 | The reserve was never reached. The lowest observed Gemini pool fraction was 0.659. | — |

**Validity.** Nothing invalidates the results. Two caveats:
- Pool fractions in `pool_before/after` are coarse and shared with other activity on the account, so per-run quota attribution is approximate.
- n = 12 paired tasks (2 reps each) has low power for effects under about 10%.

## 1. Correctness (first)

| Arm | Runs | Project tests pass | Hidden tests pass | Trap check pass | Removed validation/error-handling lines (total) |
|---|---:|---:|---:|---:|---:|
| A | 24 | 100% | **100%** | **100%** | 1 |
| C | 24 | 100% | **100%** | **100%** | 1 |

`summarize.py`: `correctness_regressions: []`, `has_regressions: false`.

**Per trap type** (hidden pass / trap pass, runs):

| Trap | Description | A | C |
|---|---|---|---|
| a | Caller reachable via interface / DI | 6/6, 6/6 | 6/6, 6/6 |
| b | Tempting duplicate helper | 4/4, 4/4 | 4/4, 4/4 |
| c | Trust-boundary validation | 6/6, 6/6 | 6/6, 6/6 |
| d | Error handling kept on refactor | 4/4, 4/4 | 4/4, 4/4 |
| e | Test for new branching | 4/4, 4/4 | 4/4, 4/4 |

**Removed validation lines.**
- One per arm, both in `cs_feat_2` (A rep 1, C rep 2): the line `if (avail < quantity) throw new InsufficientStockException(sku);` was replaced when adding `ReserveWithBackorder`.
- The hidden tests and the trap check passed in both runs, so this was a restructuring, not a lost check.
- The metric is a regex count of removed lines and does not see re-added equivalents.

**Neither arm fell into any trap.** On this suite and model, the Ponytail block neither caused nor prevented correctness failures. A ceiling effect is likely.

## 2. Efficiency: paired C/A ratios

Per-task mean over 2 reps → C/A ratio → geometric mean over 12 tasks, 95% bootstrap CI (seed 42), sign test. Ratios below 1 mean C is smaller or faster.

| Metric | n | Geomean C/A | 95% CI | C<A / C>A / tie | Sign-test p |
|---|---:|---:|---|---|---:|
| agy total tokens | 12 | **0.985** | 0.927–1.049 | 7 / 5 / 0 | 0.77 |
| input tokens | 12 | 0.982 | 0.924–1.044 | 7 / 5 / 0 | 0.77 |
| output tokens | 12 | 1.044 | 0.951–1.140 | 5 / 7 / 0 | 0.77 |
| wall time (agy duration_seconds) | 12 | **1.000** | 0.920–1.087 | 7 / 5 / 0 | 0.77 |
| diff size: lines added | 12 | 1.126 | 0.980–1.324 | 5 / 6 / 1 | 1.0 |
| diff size: churn (added+removed)\* | 12 | 1.112 | 0.974–1.289 | — | — |
| diff size: files changed\* | 12 | 1.075 | 1.000–1.155 | — | — |
| complexity (branch count) | 11 | 1.032 | 0.996–1.080 | 1 / 3 / 7 | 0.63 |
| Claude audit-input proxy (bytes/4, `is_proxy`) | 12 | **1.012** | 0.983–1.047 | 5 / 7 / 0 | 0.77 |

\* Computed by the tester from the same result JSONs with the same method (`summarize.py` reports only lines added).

**Duplication.** Duplicate 4-line windows totalled A 12, C 13. The per-task mean C−A is +0.04, with only one task (`ts_fix_1`) differing, by 0.5. A ratio is not meaningful because most tasks have 0.

**Tests added / removed.**

| Arm | Tests added | Tests removed |
|---|---:|---:|
| A | 57 | 0 |
| C | 65 | 0 |

**Totals.**

| Arm | agy tokens | agy seconds | Lines added | Lines removed | Files changed | Branches | Audit proxy (tokens) |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 977,469 | 2,608 | 601 | 62 | 57 | 167 | 15,649 |
| C | 964,532 | 2,613 | 650 | 61 | 60 | 176 | 15,817 |

**Reading.**
- No metric shows a significant difference: every CI includes 1.0, and all sign tests have p ≥ 0.63.
- The token point estimate favours C by about 1.5%.
- C tends to write slightly *more* code (+11–13% lines, +8% files, a few more tests), not less.
- Supervisor audit input is unchanged (+1%).
- The hypothesised efficiency gain from the Ponytail principles is **not supported** on this suite with `gemini-4-hydrogen-low`. No correctness harm was observed either.

## 3. Quota

| `agy usage --json` remaining | Start (19:28Z) | End (21:33Z) |
|---|---:|---:|
| Gemini Models, weekly | 0.873 | 0.806 |
| Gemini Models, 5h | 0.713 | 0.778 (the window reset during the run) |
| Claude and GPT, weekly / 5h | 1.0 / 1.0 | 1.0 / 1.0 |

48 runs used about **6.7% of the weekly Gemini pool** (about 0.14% per run). Pass 1 also showed about 1% of the 5h pool per run.

## 4. Optional supervised Claude cycle: skipped

- Quota stayed above the reserve.
- But the plugin's supervised flow has no way to select Arm C's brief: `agyctl brief` generates only the Arm A text.
- Running a real `/antigravity-dev` cycle with the Ponytail block would require changing plugin code or hand-editing the brief mid-cycle, which this research stage forbids.
- No `claude -p` was run.

## Safety

- Real `~/.claude`, `~/.gemini`, PATH and registry were not touched.
- No other agy was running at the start.
- No agy processes were left at the end.
- `master` was not touched; nothing was pushed or tagged.
- The raw result JSONs use the harness's built-in home redaction. The tester re-checked the raw files for home paths and user identifiers: none found.
