# Developer Report 4 — Iteration 14a (CRG Trial, Measurements & Optional Graph Fallback)

Date: 2026-12-10  
Base commit: `4fc999f`  
Scope: Deterministic CRG trial (no model quota spent), 4-language fixture generator, Flask 3.1.0 benchmark, `agyctl graph status|refresh|context` with targeted-search fallback.

## Deliverables

1. **Isolated CRG installation** (outside repo under `%LOCALAPPDATA%\antigravity-dev-test\crg-trial\`):
   - `code-review-graph==2.4.0` (MIT License, `266,034,548` bytes across `uv-tools` + `bin`).
   - `code-review-graph install` was **never** run; `~/.claude`, `~/.gemini`, `PATH`, env vars, and registry were untouched.
2. **Trial harness & 4-language fixture generator**:
   - `tests/crg_trial/fixtures.py` + `tests/crg_trial/ground_truth/{csharp,kotlin,typescript,python}.json`: generates four 20-file git repos (C#, Kotlin, TypeScript, Python) with constructor DI, async/await/coroutines, event handlers/delegates/lambdas/callbacks, dynamic references (reflection/`Class.forName`/dynamic import/`importlib`+`getattr`), and tests, plus hand-written ground truth for 5 symbols per language.
   - `tests/crg_trial/harness.py`: executes measurements (a)–(h) and writes `docs/evidence/crg-trial/*.json` and `docs/evidence/crg-trial/RESULTS.md`.
3. **Optional `agyctl graph` integration**:
   - `plugins/antigravity-dev/bin/agyctl.py`: added `crg_bin` config key and `agyctl graph status|refresh|context <project> [--symbol S] [--max-bytes N default 8000]`.
   - Automatic fallback to `{"fallback": "targeted-search", "reason": ...}` (`git grep -n -w` + `git diff --stat` + matched files) when CRG is absent, missing, erroring, timing out (20s default), or still `STALE` after one refresh attempt. Output always capped to `--max-bytes` with `[truncated N bytes]`.
4. **Tests & Docs**:
   - `tests/test_graph.py` (6 SIMULATED tests with a fake `crg` script: absent, error, timeout, stale->fallback, fresh/stale->refresh->graph, truncation).
   - Updated `docs/SECURITY.md` (DB location is not isolation; supervisor refreshes before audits and treats graph output as a hint only), `docs/REQUIREMENTS.md` (`CI-01..CI-20`), and `docs/DECISIONS.md` (`D21` — no adoption decision yet).

## Commands & Results

| Command | Mode | Result | Notes |
| --- | --- | --- | --- |
| `uv tool install code-review-graph` (isolated `UV_TOOL_DIR`/`UV_TOOL_BIN_DIR`) | **REAL** | Exit 0 (`code-review-graph 2.4.0`) | MIT license; 266,034,548 bytes |
| `git clone --depth 1 --branch 3.1.0 https://github.com/pallets/flask` | **REAL** | Exit 0 (`ab8149664182b662453a563161aa89013c806dc9`) | Cloned into trial root |
| `python -m tests.crg_trial.harness` | **REAL** | Exit 0 | Wrote 9 JSON evidence files + `docs/evidence/crg-trial/RESULTS.md` |
| `python -m unittest discover -s tests -p "test_graph.py" -v` | **SIMULATED** | 6/6 OK (19.137s) | Fake CRG script + absent CRG |
| `python -m unittest discover -s tests -p "test_distribution.py" -v` | **SIMULATED** | 7/7 OK (0.148s) | Stdlib-only, test labels, no personal paths |
| `python -m unittest discover -s tests -p "test_*.py" -v` | **SIMULATED + REAL** (77 SIMULATED, 2 REAL read-only `agy` probes, 6 SIMULATED `test_graph`) | **85/85 OK** (269.096s) | Full suite passes with CRG absent from `PATH` |

## Key Measured Findings (`docs/evidence/crg-trial/RESULTS.md`)

- **Build & update**: Cold build 4.84–8.51 s on 20-file fixtures; 49.04 s on Flask (115 files, 17.4 MB DB). Flask incremental `update`: 20.80 s (1 file), 49.54 s (20 files).
- **Change scenarios**: `rename_file`, `delete_file`, `new_file`, `committed_edit`, `uncommitted_edit` all reflected (`True`) across all 4 languages after `update`.
- **Coverage vs baseline (`git grep -w`)**: CRG `query callers_of` avg precision/recall was `0.40–0.60` / `0.30–0.60` (found `async` and `direct` calls across all 4 languages, `event_handler` in Kotlin/TS, missed `DI` interface-to-implementation/caller resolution and `dynamic_ref` across all 4). Baseline `git grep -w` + `git diff --stat` + matched files achieved `1.00` precision / `0.9333` recall with `10,030–13,250` bytes per language (vs CRG `12,534–16,398` bytes). Token proxy: `bytes / 4`.
- **Freshness**: `FRESH` on clean built commit and after `update`; `STALE` after new commit, checkout of another commit, and uncommitted edit.
- **Output limit & latency**: Largest Flask raw output `impact_app_depth5` = `144,657` bytes (capped to `8,025` bytes at `--max-bytes 8000` with marker). CLI query latency `1,273–1,594` ms (exceeds 500 ms `CI-16` target due to process/tree-sitter startup); MCP stdio `tools/list` = `7,358.33` ms (30 tools).
- **Read-only & `CRG_TOOLS`**: `CRG_READ_ONLY=1` caused `update` and `build` to exit 1 with unchanged DB SHA-256 (`b9fb975f30e17516...`). `CRG_TOOLS=query_graph_tool,get_impact_radius_tool` filtered MCP tools cleanly.

## Open Issues

1. **Real model token evaluation (14b)**: Iteration 14a used `UTF-8 bytes / 4` as a proxy; real model token savings and adoption decision remain deferred to 14b.
2. **CLI query latency (`CI-16`)**: CRG CLI invocations take 1.27–1.59 s per call on Windows (> 500 ms target).
3. **DI & dynamic edge resolution (`CI-03`)**: CRG `callers_of` missed constructor-injected interface callers and reflection/dynamic imports across all 4 languages.
