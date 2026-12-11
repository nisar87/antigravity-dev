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
