# PyDex Merge Supervision

`python -m pydex.integration` is the native merge-supervision surface for PyDex.

## Commands

```powershell
py -3.14 -m uv run python -m pydex.integration inspect --json
py -3.14 -m uv run python -m pydex.integration plan --json
py -3.14 -m uv run python -m pydex.integration record --work-id work-100-alpha --outcome merged --summary "Merged alpha cleanly." --provenance "commit abc123" --json
py -3.14 -m uv run python -m pydex.integration history --json
```

## Runtime Contract

- Merge supervision is derived from:
  - the authoritative current packet set
  - the latest durable worktree lifecycle rows
  - explicit operator-recorded integration outcomes
- PyDex does not run `git merge` here.
- Standalone commands fail closed:
  - blocked owner/worktree conditions return a bounded report instead of mutating canonical artifacts
  - malformed ledgers or missing runtime state return clean blocked CLI output instead of raw tracebacks
- PyDex only records terminal merge outcomes when:
  - the target packet is already complete
  - the worktree-backed branch and base branch still exist
  - the packet declares `merge_priority` and `integration_strategy`
  - the operator supplies explicit provenance
- Conflicts are surfaced explicitly:
  - `--outcome conflicted` requires one or more `--conflict-path` values
  - the latest conflict remains visible in planning output until a later merged outcome is recorded

## Durable Artifacts

- `.pydex/state/integration-ledger.jsonl`
- `.pydex/integration/current-plan.json`
  - owner-root only; blocked worktree-side commands do not overwrite it
- `.pydex/integration/latest-record.json`
- `.pydex/integration/last-report.json`

## Notes

- This packet ships a standalone module surface first so merge supervision can mature inside its own bounded package.
- Root-CLI integration can remain a later hardening step if the standalone contract proves stable.
