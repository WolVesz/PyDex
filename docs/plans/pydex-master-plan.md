# PyDex Master Plan

## Product Thesis

PyDex should become the Python-native runtime and operator layer for Codex work. It is not just another skill bundle. It is a packaged Python product that turns the established plan, initialize, develop, and recursive-review workflow into a durable, installable, repo-aware operating system for Python CLI-first projects, with opinionated extension paths for API, data, SQL, and ML repos.

## Scope

In scope:

- packaged installation and operator surface
- project-local runtime state and asset installation
- planning, initialization, development, and recursive QA engines
- conservative team and worktree orchestration
- merge supervision and provenance
- native Codex hook management
- best-effort notifications
- read-mostly MCP state and repo-intel services
- end-to-end dogfooding on representative Python repos

Out of scope for the initial product:

- non-Python language support
- Node as a required runtime dependency
- mixed-provider team routing
- uncontrolled mutation of the existing personal Codex skill stack

## Release-1 Support Envelope

Release-1 replacement claim:

- Python CLI-first repositories
- Currently proven packaged support floor: Python `3.14`

Opinionated extension paths that remain in scope but do not define the minimum replacement claim:

- FastAPI services
- data and SQL pipelines
- ML or neural-net projects

## Core Design Decisions

1. PyDex is a Python package with a Typer CLI, installed through Python tooling such as `uv tool install` and `uvx`.
2. PyDex owns its canonical runtime state under `.pydex/`, not under the existing global Codex skill directories.
3. PyDex can materialize an opt-in compatibility bridge to `.codex-memory/` for Codex interoperability, but `.pydex/` remains canonical.
4. Project-scope installation is the default mental model and the only shipped root-CLI scope today. User-scope installation remains deferred and will be an explicit operator choice when it ships.
5. Serial execution remains the default. Team execution only happens from explicit executable work packets with proven readiness.
6. Hooks, notifications, and MCP services are staged after the core single-lane runtime works.
7. Python-first engineering defaults are part of the product philosophy, not optional afterthoughts.
8. Windows-safe launch and operator behavior are first-class requirements, with Unix parity preserved instead of assumed later.
9. Core workflow semantics are authoritative in Python modules; installed Codex assets are adapters and compatibility surfaces, not the primary source of behavior.

## Runtime Layout

Planned runtime layout:

```text
.pydex/
  state/
    session-ledger.jsonl
    decision-log.jsonl
    repo-map.jsonl
    progress-ledger.jsonl
    worktree-ledger.jsonl
    integration-ledger.jsonl
    notification-ledger.jsonl
  current/
    current-intent.json
    current-plan.json
    current-work.json
    current-blockers.json
  plans/
  hooks/
  mcp/
  logs/
```

Compatibility:

- `.codex-memory/` can be materialized as an opt-in compatibility bridge when a project needs Codex-skill interoperability.
- `.pydex/` remains the single source of truth.

## State Authority

`work-010-runtime-state` is now complete. `.pydex/state/*.jsonl` is the canonical append-only runtime store and `.pydex/current/*` is the canonical derived current view.

Bootstrap rule:

- `.codex-memory/*.jsonl` remains available as explicit bootstrap and compatibility input
- historical draft packet rows remain append-only history
- authoritative execution packets are selected from the latest accepted `plan_revision`
- `work_packet_update` rows can supersede stale packets without rewriting the original packet rows

## Codex Adapter Boundary

PyDex-native Python code owns:

- workflow semantics
- state models and replay
- operator commands
- orchestration and merge rules
- validation gates

PyDex-managed installed assets own:

- project-local Codex prompts
- skill or adapter materialization
- hook wrappers and MCP configuration stubs
- compatibility wiring into Codex environments

Installed assets are adapters. They do not become the authoritative source of PyDex behavior.

## Operator Surface

Current root CLI surface:

- `pydex setup`
- `pydex launch`
- `pydex doctor`
- `pydex status`
- `pydex resume`
- `pydex config`
- `pydex plan`
- `pydex initialize`
- `pydex develop`
- `pydex review`
- `pydex team`

Current standalone adjunct surfaces:

- `python -m pydex.assets ...`
- `python -m pydex.integration ...`
- `python -m pydex.hooks ...`
- `python -m pydex.notifications ...`
- `python -m pydex.mcp ...`

## Install And Activation Lifecycle

Planned operator lifecycle:

1. tool installed
2. repo initialized for PyDex
3. project-local assets materialized
4. compatibility bridge optionally enabled
5. hooks optionally installed
6. MCP services optionally served
7. worktree and orchestration features activated when packet policy allows

Every CLI command must declare which lifecycle states it requires and which paths it may own.

## System Components

### 1. Package and CLI Layer

Owns packaging metadata, config discovery, install surfaces, and operator commands.

### 2. Canonical State Layer

Owns append-only ledgers, schema validation, replay, derived current-state views, and compatibility sync.

### 3. Codex Asset Layer

Owns packaged prompts, skills, templates, hook stubs, MCP config materialization, and asset ownership manifests in project scope.

### 4. Workflow Engine Layer

Owns PyDex-native plan, initialize, develop, and review behavior aligned with the established workflow semantics.

### 5. Orchestration Layer

Owns executable packet readiness, worker-wave planning, worktree provisioning, and serial fallback.

### 6. Integration Layer

Owns merge planning, integration recording, conflict reporting, and integration summaries.

### 7. Hook and Notification Layer

Owns project-managed Codex hook wiring and best-effort event delivery.

### 8. MCP Service Layer

Owns read-mostly memory-state, repo-intel, and runtime-trace services.

## Worktree Root Policy

For target repositories that PyDex manages:

- the default worktree root is a PyDex-managed sibling directory outside the target repo, such as `../.pydex-worktrees/<repo-name>/`
- PyDex may not create worktrees at arbitrary paths
- provenance and lifecycle must be tracked in canonical runtime state

For the PyDex codebase itself:

- planning and implementation stay inside this repository
- example repos and fixtures for dogfooding live under `examples/**` or `tests/e2e/**`
- no plan packet may assume arbitrary writes outside this repository during PyDex implementation

## Delivery Stages

### Stage 0

Bootstrap the package, harness, and repository shape.

### Stage 1

Implement the canonical `.pydex` state model and the packaged operator CLI.

### Stage 2

Implement project-local asset installation plus the single-lane planning, initialize, develop, and review engines.

Stage-order rule:

- stage order defines the default sequencing preference
- the current `work-010` state layer only derives execution readiness from dependency satisfaction plus authoritative packet order
- richer non-blocking exceptions, approval gates, and stage gates remain later packet work until those controls are encoded durably in packet/state schemas

### Stage 3

Prove the core single-lane runtime on the CLI-first profile, then implement conservative team orchestration and merge supervision.

### Stage 4

Add native hook management, notifications, and read-mostly MCP services.

### Stage 5

Harden the full release and then validate the extension-surface profiles.

## Proof Gates

### Gate A: Core Runtime Proof

Must pass before orchestration, merge supervision, hooks, or MCP surfaces are allowed to influence the release claim:

- CLI-first repo profile passes end to end
- packaged setup, launch, resume, and review behavior are proven on a real consumer repo
- current-state replay is deterministic
- blocked states are inspectable and not hidden in opaque runtime behavior
- bounded proof-driven remediations are allowed when the external proof harness exposes a core-runtime defect that directly prevents Gate A from passing

### Gate B: Replacement Readiness

Must pass before PyDex is allowed to claim it replaces OMX for the user's primary workflow:

- Gate A is already passing
- orchestration and merge supervision are proven
- optional hooks and notifications are safe and non-blocking
- read-mostly MCP services remain adapters, not a competing source of truth
- release hardening backlog is cleared or explicitly deferred

### Gate C: Extension-Surface Validation

Optional proof after the core replacement claim:

- FastAPI
- data/SQL
- ML

## Socratic Hardening Summary

Local planning hardening surfaced these issues in the first draft:

- The first draft blurred the boundary between PyDex-owned state and the existing `.codex-memory` contract.
- The first draft risked mutating the existing personal Codex skill stack too casually.
- The first draft introduced hooks and MCP services too early relative to the core state and workflow layers.
- The first draft did not make the packaging and operator CLI sufficiently independent from the workflow-engine work.
- The first draft needed a cleaner boundary between orchestration and merge supervision.
- The first draft kept planning, initialize, develop, and review in one oversized packet that was too broad for safe execution.

The plan was revised to address those issues:

- `.pydex/` is now canonical, with `.codex-memory/` treated as a compatibility bridge.
- project-local asset installation is now the default operating model
- hooks and MCP services are staged after the core runtime
- the operator CLI now includes an explicit runtime launch surface and Windows-safe behavior expectations
- the operator CLI is now its own packet before asset installation and workflow engines
- the single large workflow-engine packet is split into planning, initialize, and develop-review packets
- the asset packet is now an installer framework and ownership layer, not a blocker for implementing the core workflow engines
- merge supervision is split from team orchestration and made explicitly derived from packet and progress state
- the planning package now uses explicit accepted defaults for compatibility and installation posture
- core replacement proof is now CLI-first and happens before optional hooks and MCP surfaces are allowed to influence the release claim

## Initialize Readiness

Status: `all scoped plan packets complete`

The repository now has a real Python package, uv-managed environment, centralized logging config,
canonical `.pydex` runtime state, schema-validated append-only replay, a packaged Typer operator
surface, project-local asset ownership, native plan/initialize/develop/review workflows,
CLI-first proof coverage, conservative team orchestration, merge supervision, project-owned
hooks and notifications, read-mostly MCP state tooling, release hardening, and extension-surface
proof coverage. All scoped plan packets are complete. Remaining release work is whole-solution QA,
artifact freshness, and final confirmation, not new product scope.

## User Decision Checkpoints

These are the remaining choices that matter later, but they do not block the initial foundation work:

1. Whether first-release Windows hook management should remain observational-first.
2. Whether later extension-surface proof should include FastAPI, data/SQL, and ML repo profiles in the first major release or a later expansion.

## Replacement Readiness Gate

PyDex is allowed to claim it replaces OMX for the user's workflow only when all of these are true:

- Gate A core runtime proof is already passing
- packaged setup, launch, resume, and review behavior are proven on a real consumer repo
- state provenance and replay are deterministic
- orchestration and merge supervision are proven on packetized CLI-first work
- optional hooks and notifications are safe and non-blocking
- read-mostly MCP services remain adapters, not a competing source of truth
- release hardening backlog is cleared or explicitly deferred
- the replacement-evidence bundle exists: transcripts, current-state artifacts, validation outputs, and factual packaged-operator proof notes
