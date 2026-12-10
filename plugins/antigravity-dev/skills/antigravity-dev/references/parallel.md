# Parallel dispatch (opt-in only)

Only when the user explicitly asks for it in this session:
1. One git worktree per stream, created by the USER or by Antigravity in a brief (you never run git write commands).
2. Each worktree is its own `<dir>`: `CTL init-project <worktree>` and its own requirements.
3. The guard allows at most AGY_GUARD_MAX_PARALLEL concurrent dispatches machine-wide (default 1, max 4); the user
   sets it in their settings env and restarts Claude. One dispatch per worktree at any time (mutex).
4. `CTL quota-gate` before EVERY dispatch; parallel runs share the same quota pool and burn it faster.
5. Audit each worktree separately; merge is the user's decision.
