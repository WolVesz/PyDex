# PyDex Runtime State Contract

`work-010-runtime-state` establishes the canonical runtime state for PyDex under `.pydex/`.

## Canonical Layout

```text
.pydex/
  state/
    session-ledger.jsonl
    decision-log.jsonl
    repo-map.jsonl
    progress-ledger.jsonl
    validation-ledger.jsonl
    worktree-ledger.jsonl
    integration-ledger.jsonl
    notification-ledger.jsonl
    compatibility-bridge.json
  current/
    current-intent.json
    current-plan.json
    current-work.json
    current-blockers.json
```

## Canonical Rules

- Canonical state lives under `.pydex/`.
- Shared-root pointers are valid only for PyDex-managed worktrees under the accepted worktree roots.
- Ledger files are append-only JSONL and schema-strict.
- Current views are derived from the ledgers and are never the source of truth.
- Canonical ledger writes use atomic replace semantics to avoid truncated state files.
- Current-view materialization stages the full snapshot before replacing the derived JSON files.
- Deterministic replay supports the real bootstrap progress shape:
  - `plan_revision`
  - `work_packet`
  - `work_packet_update`
  - `work_status`
- Deterministic replay prefers authoritative packet rows from the latest accepted `plan_revision` when they exist.
- `work_packet_update` rows can supersede stale packet IDs without rewriting the original packet rows.
- Validation evidence is stored in `validation-ledger.jsonl` and remains append-only. Reuse markers
  are new rows that point back to the original evidence instead of mutating old records.
- Compatibility with `.codex-memory/` is explicit and opt-in.

## Validation Evidence

Validation evidence records capture the command, argv, cwd, return code, tier, artifact paths, and
a fingerprint over cheap local inputs such as Python runtime identity, project config, lockfiles,
packet write boundaries, and matching tracked or untracked files. PyDex reuses evidence only when a
prior successful record has the same fingerprint and the same or stronger tier. If fingerprinting is
incomplete, reuse fails closed.

Operators can inspect the ledger with:

```powershell
pydex evidence status --json
pydex evidence explain <evidence-id-or-command>
```

Compact evidence posture appears in `pydex status`, `pydex doctor`, develop/review/initialize
inspection reports, and the MCP `repo-intel` resource as `evidence_ready`, `missing_evidence`,
`stale_evidence`, and `reusable_evidence`.

## Compatibility Bridge

PyDex does not dual-write to `.codex-memory/` by default.

Instead, the runtime state layer exposes two explicit bridge actions:

- seed supported `.codex-memory/` ledgers into `.pydex/state/` only when canonical ledgers are empty, already identical, or the compatibility source is a strict append-only extension
- export canonical `.pydex/state/` ledgers into a `.codex-memory/` bridge

Every bridge action writes `compatibility-bridge.json` so the repo can tell when interoperability was requested and which ledgers were copied. Compatibility seeding fails closed if the source root is missing required ledgers or if canonical `.pydex/state` has already diverged from the compatibility source.
Compatibility import and export replace the full ledger batch with rollback if any ledger replace fails, so bridge operations do not leave mixed canonical/source state behind.
Compatibility seeding validates the source before creating the canonical runtime layout, so failed imports do not leave behind a misleading partial `.pydex/` footprint.
Compatibility export preserves typed ledgers such as `integration-ledger.jsonl`; it does not downgrade those records into the generic event schema.

## Derived Current Views

- `current-intent.json`: latest accepted intent contract
- `current-plan.json`: authoritative plan revision and packet order
- `current-work.json`: active, ready, blocked, and completed work plus the next ready work item derived from dependency readiness and authoritative packet order
- `current-blockers.json`: unresolved blockers from the latest status rows

`work-010-runtime-state` also materializes the canonical state in this repository by explicitly seeding from the bootstrap `.codex-memory` ledgers into `.pydex/state/` and writing the derived current views.

## Current Scope Boundary

This packet only implements the canonical state contract, replay rules, and compatibility bridge behavior. It does not broaden project discovery beyond the current PyDex bootstrap repo shape; that remains later runtime work when consumer-repo support is in scope.
