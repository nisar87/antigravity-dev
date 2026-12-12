# Roadmap

## Supervisor efficiency study (after 0.10 onboarding)

### Research Goal & Target
- **Target**: Reduce supervisor token/turn overhead by **30–50%** (research goal) without sacrificing audit rigor or safety.
- **Acceptance Rule**: Reject any optimisation that misses seeded defects, weakens security, or skips verification.

### Baseline VoxStride Metrics (Iteration 1, Opus 5.5)
- **Supervisor responses**: 79 responses
- **Supervisor output tokens**: 36,626 output tokens
- **Cache reads**: 7,934,329 cache reads
- **Packaging / harness overhead**: +17,316 packaging output tokens

### 10 Efficiency Study Areas
1. **Single-call completion gate (`agyctl await-run`)**: Replace repeated `check_run` polling loops with one blocking `await-run` call to eliminate empty polling turns and cache re-reads.
2. **Batch independent read-only checks**: Combine independent `agyctl` / `git` / file-read steps where safe to reduce turn count and repeated context replay.
3. **Compact CLI outputs**: Trim verbose JSON payloads from `agyctl` commands (`preflight`, `audit-pack`, `doctor`, `ensure`) to essential fields only.
4. **Targeted diff & file reads**: Keep audit reads strictly scoped to `audit-pack` + `graph context` + changed hunks rather than broad file scans.
5. **Deterministic pre-checks in Python**: Offload mechanical checks (JSON validation, state consistency, token math, test-exit parsing) from LLM reasoning to `agyctl`.
6. **Lean skill & reference prompts**: Keep `SKILL.md` and `references/` concise and non-redundant to minimize per-turn system/skill token overhead.
7. **Brief & finding deduplication**: Keep developer briefs and `HISTORY.md` / `findings` entries concise so context does not bloat across iterations.
8. **Scoped compaction capsules**: Ensure `PreCompact` / `SessionStart` capsules emit only active blockers, open findings, and next step.
9. **Packaging & setup overhead reduction**: Streamline `setup` / `ensure` / `security-check` flows to avoid redundant round-trips (+17,316 packaging output tokens baseline).
10. **Regression-gated benchmarking**: Evaluate every candidate optimisation against the seeded-defect and security-gate suite before adoption; reject any regression.

## Development Intelligence Dashboard (v0.11)

- **Status:** Design proposed, not started (branch `dashboard/0.11` after `v0.10` is verified).
- **Proposal:** [PROPOSAL.md](dashboard/PROPOSAL.md)
- **v0.10 prerequisite:** Record per-dispatch `selection_reason` and `risk_class` only; defer SQLite WAL ingester, `agyctl dashboard` local web UI, model/full-cycle analytics, and adaptive selection policy suggestions to `v0.11`.

## Model selection: next controlled optimization phase (recorded 2026-12-12)

- **Status:** Recorded, not implemented. The original ladder selection policy (`ladder-v1`) is preserved unchanged for the A/B.
- **D1 - no cross-pool balancing:** the ladder walks pools in fixed order; it does not balance consumption across the Gemini and Claude/GPT pools.
- **D3 - 'complex' starts at carbon-medium:** `-high` models are reached only after failures (or by the ladder position), never as the first choice.
- **Next phase:** evidence-based selection considering task complexity, model capabilities, available quota, reset times, historical quality, lifecycle consumption and correction rates, with controlled evaluation of alternative models. No assumption that Claude or Gemini is more efficient without measured evidence. Keep the 15% reserve, no paid overages, independent verification.
- **Inputs available now:** per-dispatch model decision records (`model-decisions.jsonl`, RC-FIX-2/D2) with candidate statuses, reasons and the quota snapshot used.
