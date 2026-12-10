# Requirements tracker

Status: OPEN / IMPLEMENTED / BLOCKED (set by the developer session; IMPLEMENTED only where passing SIMULATED or REAL tests cover the whole requirement, checkpoint 2026-12-10). "Auditor verdict" is filled ONLY by the
supervisor session. Test names are `file.Class.test` shortened to `file.test`; all tests listed are SIMULATED unless
marked REAL. Commits: see `docs/DEV-REPORT-1.md`.

## Earlier requirements (handoff, iterations 1-11)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| R-01 | Windows cancel really kills agy and its whole tree | IMPLEMENTED | test_scenarios.test_hang_cancel_kills_tree (agyctl cancel, tasklist); test_agyctl (iteration-11 cancel tests); real agy: IT-03 pending | PENDING AUDIT |
| R-02 | Wall-clock timeout kills the tree | IMPLEMENTED | test_guard.test_t5_wall_clock_limit; test_scenarios.test_hang_timeout_kills_tree; real: IT-04 pending | PENDING AUDIT |
| R-03 | Orphan detection and cleanup | IMPLEMENTED | test_agyctl (preflight/reap/status tests); test_scenarios.test_interrupted_crash_and_guard_kill (Job Object, preflight clean) | PENDING AUDIT |
| R-04 | Duplicate dispatch prevention | IMPLEMENTED | test_scenarios.test_duplicate_dispatch_same_workspace_refused; test_guard.test_t6_single_run_lock; test_guard_ext.test_parallel_* | PENDING AUDIT |
| R-05 | Quota exhaustion: detect, stop, record reset, refuse next dispatch | IMPLEMENTED | test_scenarios.test_quota_exhaustion_blocks_and_auto_unblocks; test_agyctl_ext.test_quota_record_from_stderr_file; REAL e2e: docs/evidence/e2e-quota.md; real 429: IT-02 pending | PENDING AUDIT |
| R-06 | Isolation: enforce what is possible, report the rest honestly | OPEN (no isolation exists; only honest reporting via security-check is tested) | security-check (test_agyctl_ext.test_security_check_fail_safe); docs/SECURITY.md isolation options | PENDING AUDIT |
| R-07 | Credential protection (env not inherited by agy) | IMPLEMENTED | test_guard.test_t2_env_scrub_and_allow; test_guard_ext.test_scrub_mode_drops_secrets; on-disk credentials NOT protected (documented) | PENDING AUDIT |
| R-08 | Supervisor-config protection | IMPLEMENTED (lock opt-in + detection) | test_config_lock.*; test_agyctl_ext.test_protected_file_change_alert; lock gaps reported in docs/evidence/lock-probe-latest.json | PENDING AUDIT |
| R-09 | Zero-config onboarding | OPEN (ensure flow tested SIMULATED; OS-clean install and bootstrap without Python untested: IT-12, IT-13) | test_agyctl_ext.test_doctor_and_ensure_actions; REAL e2e success (ensure -> none); OS-clean: IT-12/IT-13 pending | PENDING AUDIT |
| R-10 | Idempotent setup | IMPLEMENTED | test_agyctl_ext.test_setup_merges_only_managed_keys_and_is_idempotent; REAL clean-install steps 5, 10 | PENDING AUDIT |
| R-11 | Uninstall / rollback | IMPLEMENTED | test_agyctl_ext.test_setup_* / test_uninstall_leaves_user_changed_values; REAL docs/evidence/clean-install.md steps 11-15 | PENDING AUDIT |
| R-12 | Model discovery and fallback | IMPLEMENTED (sim) | test_agyctl_ext.test_models_tiers_and_xhigh; test_scenarios.test_invalid_model_fallback; real ids: IT-05 pending | PENDING AUDIT |
| R-13 | Loop prevention | IMPLEMENTED | test_scenarios.test_loop_detected_on_third_reopen; test_failure_exit_code_and_no_progress | PENDING AUDIT |
| R-14 | False-completion prevention | IMPLEMENTED | test_agyctl_ext.test_verified_only_via_verify; test_scenarios.test_incorrect_then_correction; test_malformed_report_flagged | PENDING AUDIT |
| R-15 | Context management (token economy) | IMPLEMENTED | brief (test_agyctl_ext.test_brief_is_compact_and_incremental), summary < 60 lines (test_summary_under_60_lines), SKILL.md < 120 lines + references (test_distribution) | PENDING AUDIT |
| R-16 | Persistent state with tamper detection | IMPLEMENTED | test_agyctl_ext.test_tamper_detected_by_summary; test_init_never_overwrites_and_never_touches_config | PENDING AUDIT |
| R-17 | Safe parallelism (opt-in) | OPEN (guard mutex/semaphore tested; opt-in worktree flow untested: IT-17) | test_guard_ext.test_parallel_default_one_across_workspaces / _two_ / _clamped_to_four; references/parallel.md; IT-17 pending | PENDING AUDIT |
| R-18 | Stack detection without code execution | IMPLEMENTED | test_agyctl_ext.test_detect_python_and_node, test_detect_refuses_dangerous_git_config | PENDING AUDIT |
| R-19 | Normal Claude sessions unaffected | IMPLEMENTED | disable-model-invocation (test_distribution); hook silent outside projects and with missing python (test_agyctl_ext.test_hook_*); slash probe docs/evidence/slash-name-probe.md | PENDING AUDIT |

## This brief (sections 1-8)

| ID | Requirement | Status | Evidence (test names, commit) | Auditor verdict |
| --- | --- | --- | --- | --- |
| R-20 | Marketplace layout; plugin.json dependency; cross-marketplace allowlist; `claude plugin validate` passes | IMPLEMENTED | test_distribution.test_manifests; `claude plugin validate` (DEV-REPORT-1); clean-install.md | PENDING AUDIT |
| R-21 | Skill: not model-invocable, argument-hint, restricted allowed-tools, short SKILL.md + references | IMPLEMENTED | test_distribution.test_skill_* | PENDING AUDIT |
| R-22 | SessionStart hook (startup/resume/compact), silent outside workflow projects, never fails visibly | IMPLEMENTED (startup verified REAL; resume/compact IT-14 pending) | test_agyctl_ext.test_hook_silent_outside_and_summary_inside, test_hook_command_survives_missing_python (cmd + Git Bash); REAL docs/evidence/hook-real.md | PENDING AUDIT |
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
| R-35 | Model tiering; no -xhigh unless --allow-xhigh; invalid model -> next id | IMPLEMENTED | test_agyctl_ext.test_models_tiers_and_xhigh; test_scenarios.test_invalid_model_fallback | PENDING AUDIT |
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
| R-47 | Docs: README, SECURITY, RECOVERY, INTEGRATION-TESTS-PENDING, DEV-REPORT per milestone | OPEN (docs written; no automated test) | docs/ | PENDING AUDIT |
| R-48 | No personal paths / user names in plugins/ (test) | IMPLEMENTED | test_distribution.test_no_personal_paths_or_user_names | PENDING AUDIT |
| R-49 | Stdlib-only Python; C# 5 guard built with csc v4.0.30319 (documented) | IMPLEMENTED | test_distribution.test_python_is_stdlib_only, test_guard_source_matches_build; README "Building the guard" | PENDING AUDIT |
| R-50 | Every test labelled SIMULATED or REAL | IMPLEMENTED | test_distribution.test_every_test_class_is_labelled; tests/e2e/run_e2e.py docstring (REAL) | PENDING AUDIT |
