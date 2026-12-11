# Research R1: Graphify Retrieval Trial (Stage 1)

**Stage 2 eligible: no**

Rule: eligible only if `callers` recall >= grep recall (`0.6333 < 1.0000`) AND precision >= `0.9` (`0.7000 < 0.9000`) on the fixtures.

---

## 1. Method & Isolation

- **Trial root**: `%USERPROFILE%\.antigravity-dev\research\r1\`
- **Tool**: `graphifyy==0.9.129` installed via `uv tool install graphifyy` with process-only `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, `UV_CACHE_DIR` inside the trial root.
- **Deterministic / offline flags**: Every `graphify` invocation ran with `GRAPHIFY_BACKEND=none`, `GRAPHIFY_QUERY_LOG_DISABLE=1`, and `--code-only` for extraction (no LLM calls, no `install`/`hook` commands, `HOME`/`USERPROFILE` unchanged).
- **Fixtures**: Regenerated the 4 20-file git repos (`csharp`, `kotlin`, `typescript`, `python`) from [fixtures.py](../../../tests/crg_trial/fixtures.py) into `<trial>\fixtures\fixtures\<lang>` plus `pallets/flask` `3.1.0` shallow-cloned (`--depth 1 --branch 3.1.0`) into `<trial>\flask`.
- **Ground truth v2**: Created [tests/research/ground_truth_v2/](../../../tests/research/ground_truth_v2/python.json) separating `true_callers` (files with a call/reference site, including interface/DI calls, event registration, and dynamic string references) from `implementations` (files defining/overriding the symbol). This removes the CRG-trial bias where `MemoryStorage`/`SqlStorage` overrides and the generic `PluginLoader` were counted as callers.
- **Peak memory method**: `ctypes` `GetProcessMemoryInfo` (`PROCESS_MEMORY_COUNTERS.PeakWorkingSetSize` summed across the process tree via `CreateToolhelp32Snapshot`, polled every 50 ms).
- **Grep baseline**: `git -C <repo> grep -n -w <SYMBOL>` minus definition/override lines in `implementations`.
- **Raw JSON artifacts**: [docs/research/0.10/r1/](r1/build_and_memory.json).

### Exact Commands Executed

```powershell
# Isolated install
$env:UV_TOOL_DIR = "$trial\uv-tools"
$env:UV_TOOL_BIN_DIR = "$trial\bin"
$env:UV_CACHE_DIR = "$trial\uv-cache"
uv tool install graphifyy

# Clone Flask 3.1.0
git clone --depth 1 --branch 3.1.0 https://github.com/pallets/flask "$trial\flask"

# Cold build (per repo)
$env:GRAPHIFY_BACKEND = "none"
$env:GRAPHIFY_QUERY_LOG_DISABLE = "1"
graphify extract <repo> --code-only --out <repo>

# Incremental update (Flask, after 1-file and 20-file edits)
graphify update <flask> --no-cluster

# Read-only queries
graphify callers <SYMBOL> --graph <repo>\graphify-out\graph.json
graphify callers <DEF_FILE>:<SYMBOL> --graph <repo>\graphify-out\graph.json   # when ambiguous
graphify query <SYMBOL> --budget 2000 --depth 2 --graph <repo>\graphify-out\graph.json
graphify check-update <repo>

# Grep baseline
git -C <repo> grep -n -w <SYMBOL>
```

---

## 2. Installation & Footprint

| Metric | Graphify (`graphifyy 0.9.129`) | CRG (`code-review-graph 2.4.0`) |
| --- | --- | --- |
| License | Apache-2.0 (`LICENSE`, `LICENSE-MIT`, `NOTICE`) | MIT |
| `uv-tools` bytes | 139,667,919 | 265,940,340 |
| `bin` bytes | 94,208 | 94,208 |
| Total install bytes | 139,762,127 | 266,034,548 |

---

## 3. Cold Build, Peak Memory, Output Size & Incremental Update

| Repo | Graphify Cold Build (s) | Graphify Peak RSS (bytes) | Graphify Out Size (bytes) | Graphify Nodes / Edges / Comm | CRG Cold Build (s) | CRG DB Size (bytes) | CRG Nodes / Edges |
| --- | ---: | ---: | ---: | --- | ---: | ---: | --- |
| `csharp` | 6.1543 | 165,171,200 | 209,514 | 91 / 189 / 8 | 8.509 | 532,480 | 62 / 121 |
| `kotlin` | 5.7499 | 154,038,272 | 130,727 | 61 / 132 / 9 | 4.842 | 512,000 | 61 / 150 |
| `typescript` | 14.7046 | 159,895,552 | 74,105 | 60 / 151 / 8 | 5.199 | 528,384 | 58 / 126 |
| `python` | 10.1305 | 166,150,144 | 155,152 | 69 / 188 / 8 | 5.496 | 573,440 | 62 / 151 |
| `flask` | 29.6625 | 305,250,304 | 4,478,880 | 2234 / 3544 / 210 | 49.042 | 17,399,808 | 1893 / 8633 |

- **Flask incremental update (1-file edit, `src/flask/__init__.py`)**: `11.0463 s`, peak RSS `166,604,800` bytes, exit `0` (CRG: `20.801 s`).
- **Flask incremental update (20-file edit)**: `14.7923 s`, peak RSS `165,965,824` bytes, exit `0` (CRG: `49.543 s`).

---

## 4. Fixture Retrieval: Graphify vs Grep Baseline vs CRG

### Per-Language Summary (Ground Truth v2; CRG rows from `docs/evidence/crg-trial/RESULTS.md` on v1)

| Language | Graphify Avg P | Graphify Avg R | Graphify Bytes | Grep Avg P | Grep Avg R | Grep Bytes | CRG Avg P (v1) | CRG Avg R (v1) | CRG Bytes (v1) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `csharp` | 0.6000 | 0.5333 | 872 | 1.0000 | 1.0000 | 1,162 | 0.4000 | 0.4000 | 14,688 |
| `kotlin` | 0.8000 | 0.7333 | 852 | 1.0000 | 1.0000 | 1,104 | 0.6000 | 0.6000 | 16,398 |
| `typescript` | 0.8000 | 0.7333 | 831 | 1.0000 | 1.0000 | 1,320 | 0.6000 | 0.6000 | 15,485 |
| `python` | 0.6000 | 0.5333 | 755 | 1.0000 | 1.0000 | 1,346 | 0.4000 | 0.3000 | 12,534 |
| **Overall (20 symbols)** | **0.7000** | **0.6333** | **3,310** | **1.0000** | **1.0000** | **4,932** | — | — | — |

### Per-Category Summary (Ground Truth v2)

| Category | Symbols | Graphify Avg P | Graphify Avg R | Grep Avg P | Grep Avg R |
| --- | ---: | ---: | ---: | ---: | ---: |
| `di` | 4 | 1.0000 | 0.6667 | 1.0000 | 1.0000 |
| `async` | 4 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `event_handler` | 4 | 0.5000 | 0.5000 | 1.0000 | 1.0000 |
| `dynamic_ref` | 4 | 0.0000 | 0.0000 | 1.0000 | 1.0000 |
| `direct` | 4 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

Note: `graphify callers` prints `note: rg cross-check skipped (ripgrep not installed); graph callers may under-report`. Even with terse output (`3,310` bytes vs `4,932` bytes for grep, all well under the 8,000-byte cap), Graphify misses all `dynamic_ref` (4/4), C# & Python `event_handler` registrations (`+= handler.HandleOrderCreated`, `bus.register(..., handler.handle_order_created)`), and 1/3 callers on every `di` symbol (`OrderProcessorTest` calling `MemoryStorage` directly).

---

## 5. Flask Retrieval (`pallets/flask` 3.1.0)

| Symbol | `graphify callers` Files | `graphify callers` Bytes (cap 8000) | `graphify callers` Time (s) | `graphify query` Bytes (cap 8000) | `graphify query` rc | Grep Files | Grep Raw Bytes (cap 8000) | Grep Time (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `full_dispatch_request` | 1 | 120 (120) | 1.0545 | 6,474 (6,474) | 0 | 2 | 301 (301) | 0.0990 |
| `make_response` | 1 | 127 (127) | 0.9919 | 293 (293) | 3 | 10 | 2,481 (2,481) | 0.1288 |
| `url_for` | 0 | 85 (85) | 1.1641 | 269 (269) | 3 | 46 | 15,448 (8,000) | 0.1588 |
| `send_from_directory` | 2 | 176 (176) | 0.9539 | 35,133 (8,000) | 0 | 9 | 1,657 (1,657) | 0.1370 |
| `dispatch_request` | 1 | 132 (132) | 1.0095 | 569 (569) | 3 | 7 | 2,059 (2,059) | 0.1105 |

On `flask`, `graphify query` exited `3` (ambiguous) on 3/5 symbols and exceeded the 8,000-byte cap on `send_from_directory` (`35,133` bytes raw). `graphify callers` returned 0 files for `url_for` (vs 46 files in grep) and 1 file for `make_response` (vs 10 files in grep).

---

## 6. Freshness Check (Python Fixture)

| State | `graphify check-update` rc / output | `graphify callers process_order` files | Stale flagged? | Stale query results? |
| --- | --- | --- | --- | --- |
| Initial clean | `0` / empty | `order_controller.py`, `test_order_processor.py` | No | No |
| After new commit (`freshness_probe.py`) | `0` / empty | `order_controller.py`, `test_order_processor.py` | **No** | **Yes** (missed `freshness_probe.py`) |
| After branch switch (`HEAD~1`) | `0` / empty | `order_controller.py`, `test_order_processor.py` | **No** | **Yes** |
| After uncommitted edit | `0` / empty | `order_controller.py`, `test_order_processor.py` | **No** | **Yes** |

Unlike CRG (which reported `STALE` on commit, checkout, and uncommitted edit), `graphify check-update` emitted no warning and exited `0` in all four states, and `graphify callers` silently served stale results from `graph.json`.

---

## 7. Three Named Failure Modes

1. **Python `self._attr.method()`**:
   - When `__init__` carries explicit type annotations (e.g., `order_controller.py`: `storage: Storage` assigned to `self._storage`), Graphify resolved `self._storage.save_async(order)` to `Storage.save_async`.
   - However, in real-world Python (`flask`) where attributes on `self` or imported helpers are dynamically bound or unannotated, `graphify callers` dropped cross-file callers (`make_response`: 1/10 files; `url_for`: 0/46 files; `full_dispatch_request`: 1/2 files). Also, method-reference callbacks (`bus.register("order_created", handler.handle_order_created)`) produced zero edges in Python.
2. **Kotlin `private val` receiver**:
   - In `OrderController.kt`, `private val storage: Storage` and `private val processor: OrderProcessor` have explicit constructor parameter types, so Graphify resolved `storage.saveAsync(order)` and `processor.processOrderAsync(order)` to `Storage.saveAsync` and `OrderProcessor.processOrderAsync`.
   - However, `OrderProcessorTest.kt` calls `storage.saveAsync(order)` on a local `MemoryStorage()` instance, which Graphify wired to `MemoryStorage.saveAsync` rather than `Storage.saveAsync`, causing `callers src/contracts/Storage.kt:saveAsync` to miss the test caller (`0.6667` recall).
3. **Interface fan-out precision with multiple implementers**:
   - Across all 4 languages, `SaveAsync` / `saveAsync` / `save_async` is defined on the interface (`IStorage` / `Storage`) and overridden in two implementers (`MemoryStorage`, `SqlStorage`).
   - Unqualified `graphify callers SaveAsync` fails as `ambiguous` (3 definitions).
   - Disambiguating to the interface (`src/contracts/IStorage.cs:SaveAsync`) returns only the 2 DI callers (`OrderController`, `OrderProcessor`) and misses `OrderProcessorTest` (which calls `MemoryStorage`), yielding `0.6667` recall.
   - Querying `MemoryStorage` returns only `OrderProcessorTest` (`0.3333` recall), and querying `SqlStorage` returns `0` callers (`0.0` recall), because `graphify callers` does not traverse `dispatches_to` edges (and Python/TypeScript `graph.json` do not even emit `dispatches_to` edges).

---

## 8. Out-of-Repo Writes

Before/after top-two-level snapshots of `%USERPROFILE%\.cache`, `%USERPROFILE%\.config`, `%APPDATA%`, `%LOCALAPPDATA%`, and `~/.claude` are recorded in [out_of_repo_writes.json](r1/out_of_repo_writes.json). Zero Graphify-created or Graphify-modified files were detected outside the trial root (only unrelated OS/IDE temp and Claude backup-rotation files changed).
