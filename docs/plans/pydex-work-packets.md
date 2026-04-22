# PyDex Executable Work Packets

This file is the authoritative current projection of executable work packets for the latest accepted planning revision.

Historical packet rows remain append-only in `.codex-memory/progress-ledger.jsonl`, but only the latest authoritative `plan_revision` packet set is executable.

## Current State

- Accepted plan revision: `pydex-plan-r2`
- Active packets: none
- Next ready packet: none
- All scoped packets are complete

## Completed Packets

### `work-000-foundation-bootstrap`

- Objective: bootstrap the PyDex package foundation
- Depends on: none
- Handoff target: `$initialize`
- Status: completed
- Result: runnable Python package, uv-managed `.venv`, Typer entrypoint, centralized logging config, and passing baseline harness

### `work-010-runtime-state`

- Objective: implement the canonical PyDex runtime state model
- Depends on: `work-000-foundation-bootstrap`
- Handoff target: `$develop`
- Status: completed
- Result: canonical `.pydex/state` ledgers, deterministic replay, derived `.pydex/current` views, and explicit compatibility-bridge actions

### `work-020-operator-cli`

- Objective: build the packaged PyDex operator CLI
- Depends on: `work-000-foundation-bootstrap`, `work-010-runtime-state`
- Handoff target: `$develop`
- Status: completed
- Result: packaged `pydex` CLI with project-scope setup, launch, doctor, status, resume, config, plan, initialize, develop, review, and team surfaces

### `work-030-codex-asset-install`

- Objective: build the generic PyDex asset installation framework and ownership model
- Depends on: `work-020-operator-cli`
- Handoff target: `$develop`
- Status: completed
- Result: project-local asset ownership, standalone asset install/refresh/status/remove surfaces, and reversible adapter materialization under `.codex/pydex/`

### `work-040-planning-engine`

- Objective: implement the PyDex-native planning engine
- Depends on: `work-010-runtime-state`, `work-020-operator-cli`
- Handoff target: `$develop`
- Status: completed
- Result: native `pydex plan draft/show/review`, durable intent capture, accepted-plan preservation, and executable work-packet generation

### `work-045-initialize-engine`

- Objective: implement the PyDex initialize engine
- Depends on: `work-010-runtime-state`, `work-020-operator-cli`, `work-040-planning-engine`
- Handoff target: `$develop`
- Status: completed
- Result: native `pydex initialize inspect/apply`, Python-first repo normalization, post-init harness gating, and generic managed-repo support

### `work-048-develop-engine`

- Objective: implement the PyDex develop engine
- Depends on: `work-010-runtime-state`, `work-020-operator-cli`, `work-040-planning-engine`, `work-045-initialize-engine`
- Handoff target: `$develop`
- Status: completed
- Result: native `pydex develop` lifecycle, packet guardrails, durable decision/progress updates, and scoped validation

### `work-049-review-runtime`

- Objective: implement the PyDex review runtime
- Depends on: `work-010-runtime-state`, `work-020-operator-cli`, `work-040-planning-engine`, `work-045-initialize-engine`, `work-048-develop-engine`
- Handoff target: `$develop`
- Status: completed
- Result: native `pydex review inspect/prepare/run/history`, durable review artifacts, deterministic local reviewer outcomes, and bounded dependency-chain review scope

### `work-050-core-runtime-proof`

- Objective: prove the single-lane CLI-first runtime on real repositories
- Depends on: `work-040-planning-engine`, `work-045-initialize-engine`, `work-048-develop-engine`, `work-049-review-runtime`
- Handoff target: `$recursive-review-qa`
- Status: completed
- Result: packaged operator proof transcripts, current-state replay evidence, blocked-state proof, and real consumer-repo CLI workflow validation

### `work-055-team-orchestration`

- Objective: implement conservative team and worktree orchestration
- Depends on: `work-010-runtime-state`, `work-020-operator-cli`, `work-050-core-runtime-proof`
- Handoff target: `$develop`
- Status: completed
- Result: packet-based worker-wave planning, managed worktree provisioning, serial fallback, and shared canonical runtime state through the owner repo

### `work-060-merge-supervision`

- Objective: implement merge supervision and integration reporting
- Depends on: `work-055-team-orchestration`
- Handoff target: `$develop`
- Status: completed
- Result: canonical integration history, merge planning, terminal integration validation, and explicit conflict-path reporting

### `work-070-hooks-and-notifications`

- Objective: implement native hook management and best-effort notifications
- Depends on: `work-020-operator-cli`, `work-030-codex-asset-install`, `work-049-review-runtime`, `work-055-team-orchestration`, `work-060-merge-supervision`
- Handoff target: `$develop`
- Status: completed
- Result: project-owned observational hooks, non-blocking notification scanning, project-local install/remove/status flows, and durable notification ledgers

### `work-080-mcp-state-tooling`

- Objective: implement read-mostly MCP state and repo-intel services
- Depends on: `work-010-runtime-state`, `work-020-operator-cli`, `work-030-codex-asset-install`, `work-040-planning-engine`
- Handoff target: `$develop`
- Status: completed
- Result: standalone MCP install/status/inspect/remove/serve flows, project-local MCP ownership, and canonical-state-derived `memory-state` and `repo-intel` resources

### `work-090-release-hardening`

- Objective: harden the full product release
- Depends on: `work-030-codex-asset-install`, `work-050-core-runtime-proof`, `work-055-team-orchestration`, `work-060-merge-supervision`, `work-070-hooks-and-notifications`, `work-080-mcp-state-tooling`
- Handoff target: `$recursive-review-qa`
- Status: completed
- Result: packaged-operator bootstrap proof, checkout-local hook and MCP locality enforcement, fail-closed manifest ownership checks, recovery when `.pydex/current` is missing, and wheel-boundary coverage

### `work-095-extension-surface-proof`

- Objective: validate the FastAPI, data/SQL, and ML extension paths without broadening the release-1 replacement claim
- Depends on: `work-070-hooks-and-notifications`, `work-080-mcp-state-tooling`
- Handoff target: `$recursive-review-qa`
- Status: completed
- Result: packaged external proof coverage for FastAPI and data/SQL flows, a bounded ML planning-and-initialize posture proof, and a durable extension proof transcript under `docs/proofs/`

## Packet Guardrails

- Authoritative execution packets come only from the latest accepted `plan_revision`.
- Scheduling derives from dependency readiness plus authoritative packet order.
- Every packet declares write boundaries and validation commands.
- Parallel work remains opt-in and packet-proven, not inferred.
- Hooks and MCP surfaces remain adapters over canonical runtime state, not competing sources of truth.
- Baseline stop contract for every packet:
  - stop on ambiguous packet authority
  - stop on writes outside allowed scope
  - stop on unresolved approval gates
  - stop on blocked validation or missing provenance
  - stop when dependency state is ambiguous or contradictory
