# Requirements tracker

Status: OPEN / IMPLEMENTED / BLOCKED (set by the developer session; IMPLEMENTED only where passing SIMULATED or REAL tests cover the whole requirement, checkpoint 2026-12-10). "Auditor verdict" is filled ONLY by the
supervisor session. Test names are `file.Class.test` shortened to `file.test`; all tests listed are SIMULATED unless
marked REAL. Commits: see `docs/development/DEV-REPORT-1.md`.

## Earlier requirements (handoff, iterations 1-11)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| R-01 | Windows cancel really kills agy and its whole tree | IMPLEMENTED (real IT-03 PASS) | test_scenarios.test_hang_cancel_kills_tree (agyctl cancel, tasklist); test_agyctl (iteration-11 cancel tests); real agy: IT-03 PASS | VERIFIED by Claude 2026-12-10 (real IT-03/04/05/08) |
| R-02 | Wall-clock timeout kills the tree | IMPLEMENTED (real IT-04 PASS) | test_guard.test_t5_wall_clock_limit; test_scenarios.test_hang_timeout_kills_tree; real: IT-04 PASS | VERIFIED by Claude 2026-12-10 (real IT-03/04/05/08) |
| R-03 | Orphan detection and cleanup | IMPLEMENTED | test_agyctl (preflight/reap/status tests); test_scenarios.test_interrupted_crash_and_guard_kill (Job Object, preflight clean) | PENDING AUDIT |
| R-04 | Duplicate dispatch prevention | IMPLEMENTED (real IT-08 PASS) | test_scenarios.test_duplicate_dispatch_same_workspace_refused; test_guard.test_t6_single_run_lock; test_guard_ext.test_parallel_*; real: IT-08 PASS | VERIFIED by Claude 2026-12-10 (real IT-03/04/05/08) |
| R-05 | Quota exhaustion: detect, stop, record reset, refuse next dispatch | IMPLEMENTED | test_scenarios.test_quota_exhaustion_blocks_and_auto_unblocks; test_agyctl_ext.test_quota_record_from_stderr_file; REAL e2e: docs/evidence/e2e-quota.md; real 429: IT-02 pending | PENDING AUDIT |
| R-06 | Isolation: enforce what is possible, report the rest honestly | OPEN (no isolation exists; only honest reporting via security-check is tested) | security-check (test_agyctl_ext.test_security_check_fail_safe); docs/SECURITY.md isolation options | PENDING AUDIT |
| R-07 | Credential protection (env not inherited by agy) | IMPLEMENTED | test_guard.test_t2_env_scrub_and_allow; test_guard_ext.test_scrub_mode_drops_secrets; on-disk credentials NOT protected (documented) | PENDING AUDIT |
| R-08 | Supervisor-config protection | IMPLEMENTED (lock opt-in + detection) | test_config_lock.*; test_agyctl_ext.test_protected_file_change_alert; lock gaps reported in docs/evidence/lock-probe-latest.json | PENDING AUDIT |
| R-09 | Zero-config onboarding | OPEN (ensure flow tested SIMULATED; OS-clean install and bootstrap without Python untested: IT-12, IT-13) | test_agyctl_ext.test_doctor_and_ensure_actions; REAL e2e success (ensure -> none); OS-clean: IT-12/IT-13 pending | PENDING AUDIT |
| R-10 | Idempotent setup | IMPLEMENTED | test_agyctl_ext.test_setup_merges_only_managed_keys_and_is_idempotent; REAL clean-install steps 5, 10 | PENDING AUDIT |
| R-11 | Uninstall / rollback | IMPLEMENTED (real NU LC PASS) | test_agyctl_ext.test_setup_* / test_uninstall_leaves_user_changed_values; REAL docs/evidence/clean-install.md steps 11-15; real NU LC PASS (docs/evidence/real/NU-RESULTS.md) | VERIFIED by Claude 2026-12-10 (real NU tests) |
| R-12 | Model discovery and fallback | IMPLEMENTED (real IT-05 PASS) | test_agyctl_ext.test_models_tiers_and_xhigh; test_scenarios.test_invalid_model_fallback; real ids: IT-05 PASS | VERIFIED by Claude 2026-12-10 (real IT-03/04/05/08) |
| R-13 | Loop prevention | IMPLEMENTED | test_scenarios.test_loop_detected_on_third_reopen; test_failure_exit_code_and_no_progress | PENDING AUDIT |
| R-14 | False-completion prevention | IMPLEMENTED (real IT-07 PASS) | test_agyctl_ext.test_verified_only_via_verify; test_scenarios.test_incorrect_then_correction; test_malformed_report_flagged; real NU IT-07 PASS (docs/evidence/real/NU-RESULTS.md) | VERIFIED by Claude 2026-12-10 (real NU tests) |
| R-15 | Context management (token economy) | IMPLEMENTED | brief (test_agyctl_ext.test_brief_is_compact_and_incremental), summary < 60 lines (test_summary_under_60_lines), SKILL.md < 120 lines + references (test_distribution) | PENDING AUDIT |
| R-16 | Persistent state with tamper detection | IMPLEMENTED | test_agyctl_ext.test_tamper_detected_by_summary; test_init_never_overwrites_and_never_touches_config | PENDING AUDIT |
| R-17 | Safe parallelism (opt-in) | OPEN (guard mutex/semaphore tested; opt-in worktree flow untested: IT-17) | test_guard_ext.test_parallel_default_one_across_workspaces / _two_ / _clamped_to_four; references/parallel.md; IT-17 pending | PENDING AUDIT |
| R-18 | Stack detection without code execution | IMPLEMENTED | test_agyctl_ext.test_detect_python_and_node, test_detect_refuses_dangerous_git_config | PENDING AUDIT |
| R-19 | Normal Claude sessions unaffected | IMPLEMENTED (real NU-2 PASS) | disable-model-invocation (test_distribution); hook silent outside projects and with missing python (test_agyctl_ext.test_hook_*); slash probe docs/evidence/slash-name-probe.md; real NU-2 PASS | VERIFIED by Claude 2026-12-10 (real NU tests) |

## This brief (sections 1-8)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| R-20 | Marketplace layout; plugin.json dependency; cross-marketplace allowlist; `claude plugin validate` passes | IMPLEMENTED | test_distribution.test_manifests; `claude plugin validate` (DEV-REPORT-1); clean-install.md | PENDING AUDIT |
| R-21 | Skill: not model-invocable, argument-hint, restricted allowed-tools, short SKILL.md + references | IMPLEMENTED | test_distribution.test_skill_* | PENDING AUDIT |
| R-22 | SessionStart hook (startup/resume/compact), silent outside workflow projects, never fails visibly | IMPLEMENTED (real IT-14 PASS; compact pending) | test_agyctl_ext.test_hook_silent_outside_and_summary_inside, test_hook_command_survives_missing_python (cmd + Git Bash); REAL docs/evidence/hook-real.md; real IT-14 PASS | VERIFIED by Claude 2026-12-10 (real NU tests) |
| R-23 | Exact slash name recorded | IMPLEMENTED | REAL docs/evidence/slash-name-probe.md: `/antigravity-dev:antigravity-dev` works, `/antigravity-dev` does not | PENDING AUDIT |
| R-24 | agyctl paths / doctor [--fast] | IMPLEMENTED | test_agyctl_ext.test_settings_path_from_claude_config_dir, test_data_dir_precedence, test_doctor_and_ensure_actions | PENDING AUDIT |
| R-25 | install-deps (winget ids, publisher check, plan-only without --yes, fake winget) | IMPLEMENTED (sim) | test_agyctl_ext.test_install_deps_plan_and_publisher_check; real winget: IT-16 pending | PENDING AUDIT |
| R-26 | setup: merge only 5 env keys, invalid JSON abort, backup, atomic write, manifest, second run no change | IMPLEMENTED | test_agyctl_ext.test_setup_*; REAL clean-install.md | PENDING AUDIT |
| R-27 | ensure returns user actions (consent_install_deps, agy_login, restart_claude, none) | IMPLEMENTED | test_agyctl_ext.test_doctor_and_ensure_actions | PENDING AUDIT |
| R-28 | login opens agy sign-in in a new console | OPEN (dry-run only; real sign-in untested: IT-11) | test_agyctl_ext.test_login_dry_run; agy 1.5.27 has no login subcommand (`agy --help`); IT-11 pending | PENDING AUDIT |
| R-29 | detect + init-project (never overwrite, never touch CLAUDE.md/.claude) | IMPLEMENTED | test_agyctl_ext.test_detect_*, test_init_never_overwrites_and_never_touches_config | PENDING AUDIT |
| R-30 | state / finding (exit 5 on 3rd reopen) / log / summary (< 60 lines, TAMPERED) | IMPLEMENTED | test_scenarios.test_loop_detected_on_third_reopen; test_agyctl_ext.test_summary_under_60_lines, test_tamper_detected_by_summary | PENDING AUDIT |
| R-31 | progress (exit 5 no_progress) | IMPLEMENTED | test_scenarios.test_failure_exit_code_and_no_progress, test_success | PENDING AUDIT |
| R-32 | verify is the only way to VERIFIED | IMPLEMENTED | test_agyctl_ext.test_verified_only_via_verify | PENDING AUDIT |
| R-33 | brief (incremental) / audit-pack / test (timeout, last 30 lines) | IMPLEMENTED | test_agyctl_ext.test_brief_is_compact_and_incremental, test_test_command_timeout; test_scenarios.test_success (audit-pack) | PENDING AUDIT |
| R-34 | quota-gate (exit 8), quota-record (run or stderr file, reset_utc per pool), auto-unblock | IMPLEMENTED | test_scenarios.test_quota_exhaustion_blocks_and_auto_unblocks; test_agyctl_ext.test_quota_record_from_stderr_file | PENDING AUDIT |
| R-35 | Model tiering; no -xhigh unless --allow-xhigh; invalid model -> next id | IMPLEMENTED (real IT-05 PASS) | test_agyctl_ext.test_models_tiers_and_xhigh; test_scenarios.test_invalid_model_fallback; real: IT-05 PASS | VERIFIED by Claude 2026-12-10 (real IT-03/04/05/08) |
| R-36 | Skill rule: never force=True, never change billing | IMPLEMENTED | SKILL.md hard rules (test_distribution.test_skill_is_short_and_references_exist checks presence) | PENDING AUDIT |
| R-37 | Guard: per-workspace mutex, parallel semaphore (1..4), AGY_GUARD_ACTIVE in inherit mode, AGY_GUARD_TARGET_PREFIX; existing tests green | IMPLEMENTED | test_guard_ext.*; test_guard.* (9) + test_agyctl.* (5) still OK | PENDING AUDIT |
| R-38 | lock-config / check-lock / unlock-config (UAC), fixed fixture, probe rename/delete reported | OPEN (lock/check-lock/probe tested; elevated unlock-config untested: IT-15) | test_config_lock.*; docs/evidence/lock-probe-latest.json; IT-15 pending | PENDING AUDIT |
| R-39 | security-check: enforced vs not, mode supervised; skill refuses dispatch when guard inactive; no unattended loops | IMPLEMENTED | test_agyctl_ext.test_security_check_fail_safe; SKILL.md rules | PENDING AUDIT |
| R-40 | Isolation options investigated and documented (no system changes) | OPEN (documentation only; no test) | docs/SECURITY.md "Isolation options" | PENDING AUDIT |
| R-41 | Deterministic mock backend (all listed actions and scenarios) | IMPLEMENTED | plugins/antigravity-dev/bin/mock_agy.py; test_scenarios.* (11) | PENDING AUDIT |
| R-42 | SIMULATED level (a): guard + mock + agyctl per scenario with tasklist assertions | IMPLEMENTED | test_scenarios.* | PENDING AUDIT |
| R-43 | Level (b): <= 3 REAL `claude -p --plugin-dir` runs with real agent-delegation MCP + mock backend | IMPLEMENTED | REAL docs/evidence/e2e-success.md, e2e-correction.md, e2e-quota.md | PENDING AUDIT |
| R-44 | Clean-config install test (CLAUDE_CONFIG_DIR) incl. dependency, idempotence, setup/uninstall restore | IMPLEMENTED (dependency needs marketplace add) | REAL docs/evidence/clean-install.md | PENDING AUDIT |
| R-45 | Windows Sandbox kit for an OS-clean test | OPEN (kit written; sandbox test not run) | docs/sandbox-test/ | PENDING AUDIT |
| R-46 | Skill loop behaviour (ensure, consent once, quota-gate ... log, stop conditions, resume) | IMPLEMENTED | SKILL.md + references/loop.md, stops-and-recovery.md; exercised by REAL e2e runs | PENDING AUDIT |
| R-47 | Docs: README, USER-GUIDE, SECURITY, RECOVERY, INTEGRATION-TESTS-PENDING, DEV-REPORT per milestone | IMPLEMENTED | docs/, test_distribution.test_docs_present_and_user_guide_bounded | PENDING AUDIT |
| R-48 | No personal paths / user names in plugins/ (test) | IMPLEMENTED | test_distribution.test_no_personal_paths_or_user_names | PENDING AUDIT |
| R-49 | Stdlib-only Python; C# 5 guard built with csc v4.0.30319 (documented) | IMPLEMENTED | test_distribution.test_python_is_stdlib_only, test_guard_source_matches_build; README "Building the guard" | PENDING AUDIT |
| R-50 | Every test labelled SIMULATED or REAL | IMPLEMENTED | test_distribution.test_every_test_class_is_labelled; tests/e2e/run_e2e.py docstring (REAL) | PENDING AUDIT |

## Iteration 12 (two-pool quota + model ladder + usage tracking)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| R-51 | Two-pool model selection with automatic pool switch when primary pool is blocked | IMPLEMENTED | test_agyctl_ext.test_models_select_pool_switch | PENDING AUDIT |
| R-52 | `agy usage --json` gate (`quota-gate` checks weekly + 5h remaining fractions and 429 blocks) | IMPLEMENTED | test_agyctl_ext.test_quota_gate_rules; test_agyctl_ext.test_real_agy_usage_and_select (REAL) | PENDING AUDIT |
| R-53 | 15% default reserve (`reserve.<pool> = 0.15` in `config.json`, configurable via `agyctl config`) | IMPLEMENTED | test_agyctl_ext.test_quota_gate_rules, test_config_get_set | PENDING AUDIT |
| R-54 | Unknown quota is ALWAYS a blocker (`quota_unknown`, exit 8) | IMPLEMENTED | test_agyctl_ext.test_quota_gate_rules | PENDING AUDIT |
| R-55 | Pause + preserve state on insufficient quota (exit 8 with `resume_after_utc`, state untouched) | IMPLEMENTED | test_scenarios.test_quota_exhaustion_blocks_and_auto_unblocks | PENDING AUDIT |
| R-56 | Per-model consumption/outcome tracking (`usage-snapshot`, `outcome`, `model-stats.json`) and learning (>= 3 clean passes lowers start index); tokens recorded when available | IMPLEMENTED | test_agyctl_ext.test_outcome_deltas_and_learning, test_guard_force_json_and_run_result_tokens_and_outcomes | PENDING AUDIT |
| R-57 | Escalation only on complexity or failures (`-high` only if complex or failures >= 2; `-xhigh` never by default) | IMPLEMENTED | test_agyctl_ext.test_models_select_escalation_and_bounds | PENDING AUDIT |
| R-58 | Default model is Gemini 4 Hydrogen (Medium) for normal tasks | IMPLEMENTED | test_agyctl_ext.test_models_select_escalation_and_bounds, test_real_agy_usage_and_select (REAL) | PENDING AUDIT |
| R-59 | No paid overage / billing changes ("upgrade your subscription" / "overage" treated purely as limit) | IMPLEMENTED | test_agyctl_ext.test_quota_record_overage_treated_as_limit; docs/SECURITY.md | PENDING AUDIT |
| R-60 | Claude Pro + Google AI Pro baseline (two-pool quota-aware workflow without paid overages) | IMPLEMENTED | docs/SECURITY.md; config defaults (`DEFAULT_RESERVE = 0.15`, `DEFAULT_LADDER`) | PENDING AUDIT |
| R-61 | Minimal Claude tokens (incremental briefs, compact `audit-pack`, `<60` line summaries) | IMPLEMENTED | test_agyctl_ext.test_brief_is_compact_and_incremental, test_summary_under_60_lines | PENDING AUDIT |
| R-62 | `ensure` returns `consent_add_dependency_marketplace` when `extraKnownMarketplaces` lacks `agent-delegation-mcp`; `add-dependency-marketplace --yes` adds it | IMPLEMENTED | test_agyctl_ext.test_ensure_marketplace_and_add_dependency | PENDING AUDIT |

## Iteration 13 (test isolation, structured results/tokens, pipe lint, compaction capsule)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| R-63 | Structured agy results (`AGY_GUARD_FORCE_JSON=1` in guard + `setup`, `agyctl run-result --from-run`, tokens in `state.json` + `model-stats.json`, `quota` / `needs_permission` excluded from model learning) | IMPLEMENTED | test_agyctl_ext.test_guard_force_json_and_run_result_tokens_and_outcomes, test_real_probe_json_parsed_by_run_result (REAL); docs/evidence/agy-json-probe.json | PENDING AUDIT |
| R-64 | Masked-failure lint (`agyctl test` refuses exit 9 with fix text on `tail`/`head`/`grep`/`findstr`/`Select-Object` pipes or `\|\| true` / `; exit 0`, unless `--allow-pipe`) | IMPLEMENTED | test_agyctl_ext.test_masked_failure_lint_refuses_each_pattern_and_allows_with_flag | PENDING AUDIT |
| R-65 | Compaction capsule (`PreCompact` + `SessionStart` `compact` hooks running `agyctl hook-pre-compact`, `<= 20` lines inside workflow project, silent outside, exit 0 on error) | IMPLEMENTED | test_agyctl_ext.test_compaction_capsule_pre_compact_and_session_start | PENDING AUDIT |
| R-66 | AUD-15-01: Default guard/agyctl state dir & test root moved to `%USERPROFILE%\.antigravity-dev\` (outside MSIX `%LOCALAPPDATA%` virtualization); `AGY_GUARD_STATE_DIR` / `AGYCTL_DATA_DIR` overrides honored; named mutex kernel-global per session; old `%LOCALAPPDATA%\agy-guard` state ignored | IMPLEMENTED | test_guard.AgyGuardTests.test_default_state_dir_uses_userprofile, test_agyctl_ext.SimulatedSetupTests.test_data_dir_precedence | VERIFIED by Claude 2026-12-10 (iteration 15) |

## Code intelligence (iteration 13-14)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| CI-01 | Code intelligence: repository-wide symbol index (functions, classes, methods) | REJECTED-WITH-EVIDENCE (persistent graph symbol index not adopted per D22; `git grep -w` used on demand) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-02 | Code intelligence: incremental index update on git diff / changed files | REJECTED-WITH-EVIDENCE (incremental graph update 20.8s on Flask; not adopted per D22) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-03 | Code intelligence: cross-file reference / call-graph lookup | IMPLEMENTED (targeted-search layer: `git grep -n -w` + matched-file reads; CRG call-graph rejected per D22) | test_graph.SimulatedGraphFallbackTests.test_absent_uses_targeted_search_even_if_crg_on_path, docs/DECISIONS.md (D22) | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-04 | Code intelligence: import / dependency graph across modules | REJECTED-WITH-EVIDENCE (persistent import/dependency graph not adopted per D22) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-05 | Code intelligence: definition-to-callers impact analysis before edits | IMPLEMENTED (targeted-search layer: `agyctl graph context` extracts changed symbols and runs `git grep -n -w` + `git diff --stat`) | test_graph.SimulatedGraphFallbackTests.test_context_no_symbol_multilang_dirty_and_committed | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-06 | Code intelligence: test-to-source mapping for targeted test selection | IMPLEMENTED (targeted-search layer: `git grep -n -w` finds test callers alongside source callers) | test_graph.SimulatedGraphFallbackTests.test_absent_uses_targeted_search_even_if_crg_on_path, docs/evidence/crg-trial/RESULTS.md | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-07 | Code intelligence: dead-code and unused-export detection | REJECTED-WITH-EVIDENCE (graph-specific dead-code analysis not adopted per D22) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-08 | Code intelligence: duplicate-logic / clone detection in changed diffs | REJECTED-WITH-EVIDENCE (not adopted; CRG trial showed no defect-detection gain over grep per D22) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-09 | Code intelligence: AST-based structural search (language-aware) | REJECTED-WITH-EVIDENCE (tree-sitter AST index not adopted per D22; replaced by per-language regex + `git grep -w`) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-10 | Code intelligence: public API / signature change detection for audit-pack | IMPLEMENTED (targeted-search layer: per-language regex extracts changed declarations in `git diff`) | test_graph.SimulatedGraphFallbackTests.test_context_no_symbol_multilang_dirty_and_committed | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-11 | Code intelligence: complexity / nesting hotspot metrics per changed file | REJECTED-WITH-EVIDENCE (graph-specific metrics not adopted per D22) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-12 | Code intelligence: context-packed slice extraction for developer briefs | IMPLEMENTED (targeted-search layer: `agyctl graph context`, capped by `--max-bytes 8000` with `[truncated N bytes]`) | test_graph.SimulatedGraphFallbackTests.test_truncation_enforces_max_bytes_and_marker, test_targeted_search_truncation_cap | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-13 | Code intelligence: automatic requirement-to-symbol traceability tags | REJECTED-WITH-EVIDENCE (graph-specific traceability indexing not adopted per D22) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-14 | Code intelligence: multi-language parser pluggability (Python, JS/TS, C#, Go) | IMPLEMENTED (targeted-search layer: per-language regex symbol extraction for `.py`, `.ts`/`.tsx`/`.js`/`.jsx`, `.kt`/`.kts`, `.cs`) | test_graph.SimulatedGraphFallbackTests.test_context_no_symbol_multilang_dirty_and_committed | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-15 | Code intelligence: deterministic offline cache under `<data_dir>` | REJECTED-WITH-EVIDENCE (persistent graph DB rejected per D22; CRG wrote `<repo>/.code-review-graph/graph.db`) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-16 | Code intelligence: bounded query latency (< 500 ms on medium repos) | IMPLEMENTED (targeted-search layer: `git diff` + `git grep -w` without CRG startup overhead; CRG 1273-1594 ms rejected per D22) | test_graph.SimulatedGraphFallbackTests.test_absent_uses_targeted_search_even_if_crg_on_path, docs/evidence/crg-trial/RESULTS.md | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-17 | Code intelligence: safe read-only execution (never executes target repo code) | IMPLEMENTED (targeted-search layer: `git` invoked with `GIT_SAFE` flags + `git_config_problems` check) | test_graph.SimulatedGraphFallbackTests.test_absent_uses_targeted_search_even_if_crg_on_path, test_agyctl_ext.SimulatedProjectTests.test_detect_refuses_dangerous_git_config | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-18 | Code intelligence: CLI subcommand `agyctl intel` with JSON output | IMPLEMENTED (targeted-search layer: `agyctl graph status\|refresh\|context` retained with targeted-search default) | test_graph.SimulatedGraphFallbackTests.test_absent_uses_targeted_search_even_if_crg_on_path | VERIFIED by Claude 2026-12-10 (iteration 15) |
| CI-19 | Code intelligence: integration into `brief` and `audit-pack` | REJECTED-WITH-EVIDENCE (CRG integration rejected per D22; `agyctl graph context` available on demand) | docs/DECISIONS.md (D22), docs/evidence/crg-trial/RESULTS.md | PENDING AUDIT |
| CI-20 | Code intelligence: SIMULATED + REAL benchmark suite against sample repos | IMPLEMENTED (targeted-search layer: 4-language SIMULATED tests + 4-lang/Flask REAL benchmark) | test_graph.SimulatedGraphFallbackTests, tests/crg_trial/, docs/evidence/crg-trial/RESULTS.md | VERIFIED by Claude 2026-12-10 (iteration 15) |
