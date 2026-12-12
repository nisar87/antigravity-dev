# Iteration loop: exact steps

CTL = `python -B "${CLAUDE_PLUGIN_ROOT}/tools/agyctl.py" <command> --data-dir "${CLAUDE_PLUGIN_DATA}"`.
`<dir>` is the absolute project path. `<base>` is the commit noted before the iteration (`git rev-parse HEAD`).

1. Budget & model: `CTL state <dir>` (if iteration >= budget, stop and ask the user);
   `CTL models --select --category <cat> --complexity simple|normal|complex [--failures F]` (returns `model`, `reason`, and `decision_id`; exit 8 -> stop with `resume_after_utc`; exit 6 -> no usable model).
2. Preflight-all: `CTL preflight-all --project <dir> --model <picked>` (checks supervisor lock, git config safety, no live agy/guard, protected-file hashes, git HEAD/status, guard env, and fail-closed quota gate in one call; exit nonzero -> stop with its plain reason). Remember `<base>` from `git.head`.
3. Brief: `CTL usage-snapshot <dir> --iteration N --label before`, then
   `CTL brief <dir> --iteration N --req R1,R2 --set-iteration [--task-file F] [--extra "precise fix instructions"]`.
4. Dispatch & record:
   `dispatch_agy(prompt="Read and follow the brief at <brief_path>. Working directory: <dir>. Do not touch anything outside it.", model=<picked>, cwd=<dir>, wait_seconds=60, timeout_seconds=3600)`.
   Always pass `model=<picked>` explicitly on every `dispatch_agy` call (do not rely on `AGY_MCP_MODEL`). Never pass `force=True`.
   Record dispatch metadata: `CTL record-dispatch <dir> --iteration N --run-id <run_id> --model <picked> --reason "<selection reason>" [--decision-id <decision_id>] [--paths ...]` (pass the `decision_id` returned by `CTL models --select`).
   `PreToolUse` / `PostToolUse` hooks are authoritative and fail closed: on deny/incident block, stop and run `CTL repair --yes` + restart Claude Desktop/Code.
5. Wait in background: run `CTL wait-run --run-id <run_id> --max-wait 3900` in the background (single Bash call, no AI polling, no repeated `check_run`).
   `agy-guard` is authoritative, not the wrapper. Exit 12 (non-installed guard / incident) -> `cancel_run` and stop; exit 3 (`crashed`) or exit 9 (`unknown`) -> stop and report.
   `wait-run` reports guard state/exit/ended, wrapper vs guard disagreement, `agy` usage (`total = input + output`, `thinking` kept separate and never added to `output` or `total`), commits since `<base>`, git status, and report presence.
6. After run: `CTL usage-snapshot <dir> --iteration N --label after`, `CTL quota-record --from-run <run_id>` (`quota_exhausted` -> stop; `invalid_model` -> retry once with `next_model` + `CTL log <dir> --kind decision --text "..."`), `CTL reap`.
7. Audit (audit content is unchanged — the supervisor still reads diffs and re-runs tests independently):
   - `CTL check-lock <dir>` (if config lock enabled).
   - `CTL audit-pack <dir> --since <base> --tests "<cmd>"` (secret/PII scan, protected-file comparison, test summary + failing names, last guard result, evidence bundle with `SHA256SUMS`) and `CTL graph context <dir> [--symbol <name>] [--max-bytes 8000]` (capped). Any security alert -> stop.
   - Read the report (`report.path`), read changed files and `git diff <base> -- <file>` yourself (never read the whole repo unless the diff touches >50% of files), and re-run targeted/full tests independently (`CTL test <dir>` when needed) before marking anything verified.
8. Verdict:
   - `CTL finding <dir> --id F<n> --req R<x> --text "..."` (or `--close`; exit 5 `loop_detected` -> stop) and `CTL progress <dir>` (exit 5 `no_progress` -> stop).
   - `CTL verify <dir> --req R<x> --evidence "<what you observed>"` (own evidence only).
   - `CTL outcome <dir> --iteration N --model <picked> --category <cat> --result pass|fail` and `CTL log <dir> --kind audit --text "<verdict per requirement, findings, test result>"`.
   - Token-accounting rule: `total = input + output`; `thinking` is reported separately and never added to `output` or `total`.
   - All requirements VERIFIED -> `CTL state <dir> --status done`, `CTL lock release <dir>`, `CTL summary <dir>`, report to user.
