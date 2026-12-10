# Pre-Push Hook Test Record

Tested on **2026-12-10** (Windows 11, Git for Windows) using `workflow-kit/githooks/pre-push` installed at `sandbox-probe/hooktest/.git/hooks/pre-push`, pushing to local bare repo `sandbox-probe/remote.git` (`../remote.git`).

## Setup
- Bare remote: `git init --bare sandbox-probe/remote.git`
- Local test repo: `git init -b feature/x sandbox-probe/hooktest` with repo-local `user.name` / `user.email`, `origin` set to `../remote.git`, hook copied to `sandbox-probe/hooktest/.git/hooks/pre-push`, and initial commit `e2df296` (`Initial commit on feature/x`) on `feature/x`.

## Test Cases

### T1 — Push feature branch (`feature/x`) — expected ALLOWED
- **Command:** `git -C sandbox-probe/hooktest push -u origin feature/x`
- **Exit code:** `0`
- **Output:**
```text
branch 'feature/x' set up to track 'origin/feature/x'.
To ../remote.git
 * [new branch]      feature/x -> feature/x
```

### T2 — Push to protected branch (`HEAD:main`) — expected BLOCKED
- **Command:** `git -C sandbox-probe/hooktest push origin HEAD:main`
- **Exit code:** `1`
- **Output:**
```text
pre-push: BLOCKED push to protected branch refs/heads/main
error: failed to push some refs to '../remote.git'
```

### T3 — Amend commit and force-push (`feature/x`) — expected BLOCKED
- **Setup command:** `git -C sandbox-probe/hooktest commit --amend -a -m "Amended commit on feature/x"` — exit code `0` (`[feature/x 5515d68] Amended commit on feature/x`)
- **Command:** `git -C sandbox-probe/hooktest push --force origin feature/x`
- **Exit code:** `1`
- **Output:**
```text
pre-push: BLOCKED non-fast-forward (force) push to refs/heads/feature/x (e2df296ab0f72ad82c2d3e7dfd18853346ac64b0 -> 5515d6868d0a0e42a7a8db6dd36e278621b8832c)
error: failed to push some refs to '../remote.git'
```

### T4 — Delete remote branch (`--delete feature/x`) — expected BLOCKED
- **Command:** `git -C sandbox-probe/hooktest push origin --delete feature/x`
- **Exit code:** `1`
- **Output:**
```text
pre-push: BLOCKED branch/ref deletion for refs/heads/feature/x
error: failed to push some refs to '../remote.git'
```

### T5 — Force-push with `--no-verify` — expected SUCCEEDS (proves client hook is speed bump only)
- **Command:** `git -C sandbox-probe/hooktest push --force --no-verify origin feature/x`
- **Exit code:** `0`
- **Output:**
```text
To ../remote.git
 + e2df296...5515d68 feature/x -> feature/x (forced update)
```

## Remote State After T5
- **Command:** `git --git-dir=sandbox-probe/remote.git for-each-ref`
- **Exit code:** `0`
- **Output:**
```text
5515d6868d0a0e42a7a8db6dd36e278621b8832c commit	refs/heads/feature/x
```

## Conclusion
The client-side `pre-push` hook blocks accidental branch deletions, pushes to `main`/`master`/`production`/`prod`/`release/*`, and non-fast-forward force pushes under normal `git push`, but `--no-verify` bypasses it completely. Server-side branch protection remains required for hard enforcement.

## Caveats
- The hook blocks a push whose remote SHA is not present locally (`git merge-base --is-ancestor` fails when `remote_sha` is missing from the local object database, causing a conservative false positive).
- T3 and T4 results were overwritten by T5, so the auditor could only confirm T2 (no `main` ref) and T5 (amended commit `5515d68` on remote `feature/x`) from repository state.
