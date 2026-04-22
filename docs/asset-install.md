# Asset Install Framework

`work-030-codex-asset-install` owns the project-local asset ownership boundary for PyDex.

This packet does not make installed assets the source of product behavior. The Python runtime in
`src/pydex/**` remains authoritative. The asset layer only materializes project-local Codex-facing
adapter files that later packets can extend safely.

## Ownership Model

- canonical ownership state lives in `.pydex/assets/ownership-manifest.json`
- project-local adapter files are installed under `.codex/pydex/`
- only PyDex-owned files inside that namespace are managed by this packet
- unmanaged files are never overwritten
- locally modified owned files are never refreshed or removed unless the operator explicitly uses
  `--force`

## Current Bundle

The first bundled asset set is a project-local skeleton:

- `.codex/pydex/README.md`
- `.codex/pydex/project.json`
- `.codex/pydex/prompts/README.md`
- `.codex/pydex/skills/README.md`
- `.codex/pydex/hooks/README.md`
- `.codex/pydex/mcp/README.md`

That gives later packets a safe project-local namespace for prompt, skill, hook, and MCP adapters
without mutating unrelated personal Codex files by default.

## Command Surface

This packet ships a standalone asset command surface without rewiring the root `pydex` CLI outside
the packet boundary:

```powershell
py -3.14 -m uv run python -m pydex.assets install
py -3.14 -m uv run python -m pydex.assets refresh
py -3.14 -m uv run python -m pydex.assets status --json
py -3.14 -m uv run python -m pydex.assets remove
```

The root `pydex assets ...` command family remains later CLI integration work.

## Safety Rules

- install fails closed if an unmanaged target already exists
- refresh fails closed if a PyDex-owned file was locally edited
- remove fails closed if a PyDex-owned file was locally edited
- the ownership manifest is removed only after all owned files are removed cleanly
- project scope is the only supported scope in this packet
