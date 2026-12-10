# CRG Trial Results (Iteration 14a)

All measurements are **REAL** (executed against `code-review-graph` in an isolated `uv` tool dir on 4 generated 20-file git repos and `pallets/flask` 3.1.0). No model tokens were spent; token counts use the proxy `estimated_tokens = UTF-8 bytes / 4` (real model tokens deferred to 14b).

## 1. Installation
- **Version**: `code-review-graph 2.4.0`
- **License**: `MIT` (`uv-tools/code-review-graph/Lib/site-packages/code_review_graph-2.4.0.dist-info/licenses/LICENSE`, exists=True)
- **Install size**: `266,034,548` bytes (`uv-tools`: `265,940,340`, `bin`: `94,208`)

## 2. Cold Build & Incremental Update
| Repo | Files | Nodes | Edges | Cold Build (s) | DB Size (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: |
| csharp | 19 | 62 | 121 | 8.509 | 532,480 |
| kotlin | 20 | 61 | 150 | 4.842 | 512,000 |
| typescript | 20 | 58 | 126 | 5.199 | 528,384 |
| python | 19 | 62 | 151 | 5.496 | 573,440 |
| flask | 115 | 1893 | 8633 | 49.042 | 17,399,808 |

- **Flask incremental update (1 file)**: `20.801 s` (exit 0)
- **Flask incremental update (20 files)**: `49.543 s` (exit 0)

## 3. Change Scenarios (after `update`, checked via `detect-changes` / `impact`)
| Language | rename_file | delete_file | new_file | committed_edit | uncommitted_edit |
| --- | --- | --- | --- | --- | --- |
| csharp | True | True | True | True | True |
| kotlin | True | True | True | True | True |
| typescript | True | True | True | True | True |
| python | True | True | True | True | True |

## 4. Coverage vs Ground Truth & Baseline (`git grep -w` + `git diff --stat` + matched files)
| Language | CRG Avg Precision | CRG Avg Recall | Baseline Avg Precision | Baseline Avg Recall | CRG Bytes | Baseline Bytes | DI | Async | Event Handler | Dynamic Ref | Direct |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |
| csharp | 0.4 | 0.4 | 1.0 | 0.9333 | 14,688 | 13,250 | False | True | False | False | True |
| kotlin | 0.6 | 0.6 | 1.0 | 0.9333 | 16,398 | 10,030 | False | True | True | False | True |
| typescript | 0.6 | 0.6 | 1.0 | 0.9333 | 15,485 | 11,055 | False | True | True | False | True |
| python | 0.4 | 0.3 | 1.0 | 0.9333 | 12,534 | 11,103 | False | True | False | False | True |

## 5. Freshness Check
- **Initial clean**: `FRESH`
- **After new commit**: `STALE`
- **After checkout other commit**: `STALE`
- **After uncommitted edit**: `STALE`
- **After `update` on clean tree**: `FRESH`

## 6. Output Limiting (Flask)
- **Largest raw output**: `impact_app_depth5` = `144,657` bytes
- **Cap verified (`--max-bytes 8000`)**: `True` (capped size: `8,025` bytes)

## 7. Query Latency
| Repo | `status --json` (ms) | `query callers_of` (ms) | `search` (ms) | `impact` (ms) |
| --- | ---: | ---: | ---: | ---: |
| python_fixture | 1488.32 | 1462.86 | 1516.77 | 1273.19 |
| flask | 1580.24 | 1287.87 | 1499.73 | 1593.85 |
- **MCP stdio**: `{'measured': True, 'tools_list_ms': 7358.33, 'tool_count': 30}`

## 8. Read-Only & `CRG_TOOLS`
- **`CRG_READ_ONLY=1` `update` failed**: `True` (exit `1`)
- **`CRG_READ_ONLY=1` `build` failed**: `True` (exit `1`)
- **DB SHA-256 unchanged**: `True` (`b9fb975f30e17516...`)
- **`CRG_TOOLS` MCP tools**: `{'all_tools': ['build_or_update_graph_tool', 'run_postprocess_tool', 'get_minimal_context_tool', 'get_impact_radius_tool', 'query_graph_tool', 'get_review_context_tool', 'semantic_search_nodes_tool', 'embed_graph_tool', 'list_graph_stats_tool', 'get_docs_section_tool', 'find_large_functions_tool', 'list_flows_tool', 'get_flow_tool', 'get_affected_flows_tool', 'list_communities_tool', 'get_community_tool', 'get_architecture_overview_tool', 'detect_changes_tool', 'refactor_tool', 'apply_refactor_tool', 'generate_wiki_tool', 'get_wiki_page_tool', 'get_hub_nodes_tool', 'get_bridge_nodes_tool', 'get_knowledge_gaps_tool', 'get_surprising_connections_tool', 'get_suggested_questions_tool', 'traverse_graph_tool', 'list_repos_tool', 'cross_repo_search_tool'], 'filtered_tools_CRG_TOOLS': ['get_impact_radius_tool', 'query_graph_tool']}`
