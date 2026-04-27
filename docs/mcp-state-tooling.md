# MCP State Tooling

PyDex exposes two project-local, read-mostly MCP surfaces for the active repository:

- `memory-state`
  - current intent
  - current plan
  - current work
  - current blockers
  - full current snapshot
  - `snapshot` and `work_packet` tools
- `repo-intel`
  - project and runtime layout
  - Codex policy status and workflow-profile mapping
  - latest repo-map entities
  - aggregated harness summary
  - `repo_entities` and `harness_summary` tools

## Installation Model

- Canonical install state lives in `.pydex/mcp/install-state.json`.
- Project-local MCP config lives in `.codex/pydex/mcp/servers.json`.
- Installed server commands prefer the packaged project-local operator under `.pydex/operator`,
  but they may fall back to the repo-local `.venv` only when that interpreter can actually run
  `python -m pydex` for the active checkout.
- Install and status fail closed if no checkout-local auxiliary interpreter exists or the generated
  server commands no longer match that checkout's operator runtime.
- Installation is explicit and reversible:
  - `python -m pydex.mcp install`
  - `python -m pydex.mcp status`
  - `python -m pydex.mcp inspect`
  - `python -m pydex.mcp remove`

PyDex treats the installed `servers.json` as an owned file. If it is changed outside PyDex, removal and refresh operations fail closed unless `--force` is used.

## Serving Model

Each server runs over `Content-Length` framed JSON-RPC on stdio:

- `python -m pydex.mcp serve --server memory-state --project-root <repo>`
- `python -m pydex.mcp serve --server repo-intel --project-root <repo>`

The running server does not mutate canonical runtime state. It recomputes every answer from the canonical `.pydex/state/*.jsonl` ledgers through read-only replay; `.pydex/current/*.json` remains a derived artifact, not an MCP source of truth.
If canonical runtime state is missing or malformed, requests fail closed with protocol errors instead of bootstrapping or repairing state implicitly.

## Scope Guardrails

- The MCP layer is read-mostly by design.
- Installation only writes the explicit project-local server config and its own install-state manifest.
- Server responses derive from canonical state and the repo map at request time.
- `pydex://repo/project` includes Codex policy status and blocked Fast-mode reasons.
- PyDex does not create a second planning, progress, or repo-intel store for these surfaces.
