# Research 0.10 Index

Synthetic optimization experiments for `antigravity-dev` 0.10 (closed per `D-R3` in [DECISIONS-0.10.md](DECISIONS-0.10.md)).

## What Was Tested & Verdicts

| Stage / ID | Subject | Result & Verdict | Report |
| --- | --- | --- | --- |
| R1 (Stage 1) | Graphify `0.9.129` code-graph retrieval vs `git grep` on 4 language fixtures + Flask `3.1.0` | Recall `0.6333` (vs grep `1.0000`), precision `0.7000`; missed dynamic/DI/event references. **Rejected (`D-R1`)**. | [R1-GRAPHIFY.md](R1-GRAPHIFY.md) |
| R2 (Stage 2 Prep) | Deterministic 12-task suite (`python`, `typescript`, `csharp`) with trap taxonomy & Arm A vs Arm C harness | Harness implemented and mock-verified. | [R2-HARNESS.md](R2-HARNESS.md) |
| R4 (Stage 2) | Ponytail 10-point `EFFICIENCY PRINCIPLES` block (Arm C) vs standard developer brief (Arm A), 48 real `agy` runs | Correctness 100% in both arms; tokens C/A `0.985` (95% CI `0.927–1.049`), wall time `1.000`, audit-input proxy `1.012`, lines added `1.126`. **Not integrated (`D-R2`)**. | [R4-RESULTS.md](R4-RESULTS.md) |

## Raw Data

- **R1 (Graphify):** [r1/](r1/build_and_memory.json) (also `query_accuracy.json`, `incremental_update.json`, `summary.json`)
- **R4 (Ponytail):** [raw/r4/](raw/r4/) (`results/*.json`, `summary.out`, `usage-start.json`, `usage-end.json`, `matrix-*.out/err`, `resume.log`)
- **Decisions:** [DECISIONS-0.10.md](DECISIONS-0.10.md)

## How to Re-run

- **Simulated / mock harness checks (no real `agy`):**
  ```powershell
  python -m unittest tests.test_research_ponytail
  python tests/research/ponytail/verify_tasks.py
  ```
- **Stage 2 real paired matrix (requires authenticated `agy`):**
  ```powershell
  python tests/research/ponytail/run_matrix.py
  python tests/research/ponytail/summarize.py
  ```
