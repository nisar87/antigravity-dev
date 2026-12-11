# Benchmarks & Measured Data

Only directly measured data is reported below, with exact sources.

## 1. Real Test Costs (Claude Code + `agy`)

Source: [docs/evidence/real/NU-RESULTS.md](evidence/real/NU-RESULTS.md) (Windows 11, real `claude-sonnet-5-5` / `claude-haiku-5-5`, real `agy 1.5.27` with `gemini-4-hydrogen-low`).

| Scenario | Claude Cost (USD) | Notes |
| --- | ---: | --- |
| First run (`nu1e`, 1 iteration, 40 turns, 168 s) | ~$0.33 (`$0.325`) | `calc.py` + `test_calc.py`, `agy` dispatch 25 s |
| Defect-correction run (`it07`, 47 turns, 173 s) | ~$0.38 (`$0.376`) | Supervisor detected seeded defect, `agy` fixed, re-verified |
| Normal Claude check (`nu2`, `haiku`, 1 turn) | `$0.004` | Plain directory, hook silent, 0 `agy` calls |

Source: [docs/evidence/agy-json-probe.json](evidence/agy-json-probe.json).
- **Trivial `agy` JSON probe** (`"OK"` response, 1 turn, 2.47 s): **9,905 input tokens**, 20 output tokens, 18 thinking tokens (9,925 total).
- **Token accounting rule**: `agy` `total_tokens = input_tokens + output_tokens`; `thinking_tokens` are reported separately and must never be added to `total_tokens`.

## 2. Development Quota Consumption

Source: Supervisor-recorded `agy usage --json` snapshots across Iterations 12–18 (including real integration and new-user tests):
- **Gemini Models weekly pool:** `1.00 -> 0.938` (about 6.2% used across all development/integration testing).
- **Claude and GPT weekly / 5h pool:** stayed `1.00 / 1.00` (untouched by default Gemini-only model selection).
- Per-iteration usage is recorded automatically in `state.json` via `agyctl usage-snapshot` and `agyctl outcome`.

## 3. Code Review Graph (CRG) Trial

Source: [docs/evidence/crg-trial/RESULTS.md](evidence/crg-trial/RESULTS.md) and Decision D22 ([docs/DECISIONS.md](DECISIONS.md)).

Tested `code-review-graph 2.4.0` (MIT, 266 MB install) on 4 generated 20-file repos (C#, Kotlin, TypeScript, Python) and `pallets/flask` 3.1.0 (115 files):
- **Cold build:** 4.8–8.5 s (20-file fixtures), 49.0 s (Flask, 17.4 MB DB).
- **Incremental update (Flask):** 20.8 s (1 file), 49.5 s (20 files).
- **Precision / Recall (`callers_of` vs `git grep -w` baseline):**
  - CRG: avg precision `0.40–0.60`, avg recall `0.30–0.60` (missed constructor-injected calls like `await self._processor.process_order(order)`).
  - `git grep -w` baseline: avg precision `1.00`, avg recall `0.9333`.
- **Decision (D22):** CRG **NOT ADOPTED** as default. Context layer defaults to capped targeted search (`git diff` + `git grep -w` + matched-file reads, `--max-bytes 8000`). CRG remains opt-in only (`crg_bin`).

## 4. What Is NOT Yet Measured

- **Medium-size real project:** end-to-end cost, wall-clock duration, and quota consumption on a multi-module medium-size repository (tracked in [docs/INTEGRATION-TESTS-PENDING.md](INTEGRATION-TESTS-PENDING.md)).
- **Parallel worktree throughput (`IT-17`):** `AGY_GUARD_MAX_PARALLEL=2` with real `agy` dispatches.
