# PyDex Team Orchestration

`pydex team` is the conservative control-plane surface for packet-based fan-out.

## Commands

```powershell
py -3.14 -m uv run pydex team inspect --json
py -3.14 -m uv run pydex team plan --max-workers 2 --json
py -3.14 -m uv run pydex team provision --max-workers 2 --json
py -3.14 -m uv run pydex team status --json
py -3.14 -m uv run pydex team close --work-id work-100-alpha --force --json
```

## Selection Rules

PyDex only selects packets for a worker wave when all of these are true:

- the packet is dependency-ready in canonical state
- the packet hands off through `pydex develop`
- `parallel_safe` is `true`
- `worktree_policy` is `required`
- `branch_policy`, `merge_priority`, and `integration_strategy` are all explicit
- the packet has concrete allowed write-scope roots
- relative traversal outside the repo root is rejected during scope normalization
- canonical runtime paths such as `.pydex/` and `.codex-memory/` are rejected even when
  they are disguised behind a relative alias like `docs/../.pydex/`
- those roots do not overlap with any already selected packet

If no safe wave exists, PyDex returns `serial_fallback` instead of inventing a risky plan.

## Worktree Policy

- PyDex-managed worktrees live under a single sibling root:
  - `../.pydex-worktrees/<repo-name>/`
- branch names are deterministic:
  - `pydex/<work-id>`
- provisioning is only allowed from the canonical owner repo, not from an already provisioned
  worktree

## Shared Runtime State

Provisioned worktrees do not get their own canonical runtime state.

Instead, PyDex writes:

- `.pydex/shared-root.txt`

inside the worktree so the worktree resolves canonical `.pydex/` and `.codex-memory/` back to
the owner repo. That keeps:

- packet state
- review state
- session history
- worktree provenance

in one canonical runtime store.

## Durable State

Provisioning appends:

- `work_status` rows that move selected packets to `in_progress`
- `session-ledger` checkpoints for `team_provision`
- `worktree-ledger` rows with `event=provision`

Closing appends:

- `worktree-ledger` rows with `event=close`
- `session-ledger` checkpoints for `team_close`

If an active worktree is force-closed, PyDex also moves that packet to `blocked` so canonical
state does not pretend the lane is still running.

If provisioning fails after creating one or more real worktrees, PyDex records any residual
provisioned lanes durably and blocks those packets until an operator inspects the leftover state.

## Safety Notes

- PyDex fails closed when any active packet already exists.
- PyDex fails closed on detached HEAD or missing branch context.
- PyDex fails closed when a worktree path escapes the managed sibling root.
- `pydex team close` blocks active lanes unless the operator explicitly passes `--force`.
- `pydex team status` returns a blocked result when the recorded active worktree state no longer
  matches git or the filesystem.
