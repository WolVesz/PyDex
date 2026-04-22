# PyDex Agent Notes

This repository is the source code for PyDex, a Python-native Codex runtime.

## Working Rules

- Keep all implementation inside this repository.
- Do not edit `C:\Users\Sean\.codex\skills\**` as part of this project.
- Prefer serial execution unless a packet explicitly proves parallel safety.
- Treat `.pydex/` as the canonical runtime state root.
- Treat `.codex-memory/` in this repo as an explicit compatibility bridge and bootstrap history source.

## Engineering Defaults

- Use `uv` with a repo-local `.venv/`.
- Keep tool configuration in `pyproject.toml`.
- Keep runtime configuration in `config/*.yaml`.
- Prefer Typer for CLI surfaces.
- Use Pyright, Ruff, pytest coverage, and `pip-audit` in the baseline harness.
- Require docstrings on modules, classes, and non-trivial functions.
- Treat Python `3.14` as the currently proven packaged support floor until a broader matrix is validated.

## Current Focus

- All scoped packets in the accepted project plan are complete.
- The accepted plan revision is `pydex-plan-r2`.
- Canonical current state reports no active packet and no next ready packet.
- Current release work is whole-solution QA, artifact freshness, and final confirmation.

## Completed Packets

- `work-000-foundation-bootstrap`
- `work-010-runtime-state`
- `work-020-operator-cli`
- `work-030-codex-asset-install`
- `work-040-planning-engine`
- `work-045-initialize-engine`
- `work-048-develop-engine`
- `work-049-review-runtime`
- `work-050-core-runtime-proof`
- `work-055-team-orchestration`
- `work-060-merge-supervision`
- `work-070-hooks-and-notifications`
- `work-080-mcp-state-tooling`
- `work-090-release-hardening`
- `work-095-extension-surface-proof`
