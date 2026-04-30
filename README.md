# PyDex

PyDex is a Python-native runtime for running Codex work like a real software project.

It gives a repository a durable workflow for AI-assisted development: capture the goal, turn it
into bounded work packets, initialize the Python project, develop one packet at a time, run the
same local quality gates every time, and record enough state that a future session can continue
without guessing.

PyDex is built for Python developers and AI-assisted teams who want Codex to work inside normal
engineering boundaries: local files, repeatable commands, visible blockers, reviewable scopes, and
clear handoffs.

## Why PyDex Exists

AI coding sessions often fail for ordinary engineering reasons. The goal gets buried in chat
history. The next task is unclear after context changes. Tests are run inconsistently. Generated
hooks point at an old checkout. Parallel edits overlap. Review happens without a stable scope.

PyDex makes those pieces explicit in the repo. The project carries its current intent, plan, work
queue, blockers, validation commands, review history, and local adapters.
Codex and the human operator can inspect the same source of truth.

## What Makes It Valuable

- **Repo-owned workflow state.** `.pydex/` is the canonical local runtime state for plans, current
  views, review history, integration records, notifications, MCP state, and asset ownership.
- **Packet-based delivery.** Work is split into bounded packets with dependencies, allowed write
  paths, forbidden paths, validation commands, stop conditions, and handoff targets.
- **Fail-closed behavior.** PyDex blocks on missing tools, ambiguous package layouts, unsafe scopes,
  failed validation, and stale workflow state instead of pretending the repo is ready.
- **Python-first defaults.** Generated projects use `uv`, a repo-local `.venv/`, pytest coverage,
  Pyright, Ruff, `pip-audit`, PyPlexity, Typer for CLIs, FastAPI for APIs, and explicit SQL for data
  paths.
- **Deterministic quality gate.** PyPlexity adds static maintainability, readability, architecture,
  and predictability checks beyond tests, type checking, linting, and dependency audit.
- **Project-local adapters.** Hooks and MCP definitions can be installed into the target checkout so
  the repo owns its Codex integration points.

## Install

PyDex is distributed from source/GitHub for now. Installation requires GitHub access because PyDex
depends on PyPlexity directly from GitHub:

```toml
pyplexity @ git+https://github.com/WolVesz/PyPlexity.git
```

Recommended install inside the target repo:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install "pydex @ git+https://github.com/WolVesz/PyDex.git"
.\.venv\Scripts\pydex setup
```

For local PyDex development, install from a source checkout:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -e <path-to-PyDex>
.\.venv\Scripts\pydex setup
```

`pydex setup` is the first PyDex command to run in the target repo. It refreshes runtime views and
ensures `uv` is available. If `uv` is missing and PyDex is running from an active virtual
environment, setup installs `uv` into that same environment. If PyDex is not running from a virtual
environment, setup blocks with guidance instead of installing a global tool.
Run setup from the directory that should become the PyDex project root. If the directory is empty,
setup will create the initial `.pydex/` runtime state there. If setup starts from a subdirectory of
an existing PyDex project, Python project, or Git repository, it uses that existing parent root.

Setup does not create the project scaffold or sync project dependencies. `pydex initialize apply`
owns the target `.venv/`, `pyproject.toml`, generated config, dev dependencies, and validation
harness.

## Quickstart

```powershell
.\.venv\Scripts\pydex setup --json
.\.venv\Scripts\pydex plan draft `
  --request "Build a Python CLI for invoice export." `
  --profile cli `
  --json
.\.venv\Scripts\pydex initialize inspect --json
.\.venv\Scripts\pydex initialize apply --json
.\.venv\Scripts\pydex develop inspect --json
.\.venv\Scripts\pydex develop start --json
.\.venv\Scripts\pydex develop validate --json
.\.venv\Scripts\pydex review prepare --json
.\.venv\Scripts\pydex review run --json
```

The common workflow is:

1. `setup` prepares PyDex state and the local `uv` tool.
2. `plan draft` turns a request into an accepted intent and ordered work packets.
3. `initialize apply` creates or repairs the Python baseline and runs the harness.
4. `develop start` activates one packet.
5. `develop validate` runs that packet's validation commands.
6. `review run` reruns the gate, builds a bounded review bundle, and records the result.

Check the repo at any point:

```powershell
.\.venv\Scripts\pydex doctor
.\.venv\Scripts\pydex status --json
.\.venv\Scripts\pydex resume --json
.\.venv\Scripts\pydex config show --json
.\.venv\Scripts\pydex codex policy inspect --json
```

## Planning

Planning starts with a plain-language request and produces an intent contract plus executable work
packets.

```powershell
.\.venv\Scripts\pydex plan draft `
  --request "Build an API that accepts CSV uploads and returns validation results." `
  --profile api `
  --target-outcome "A tested FastAPI service." `
  --success-criterion "pytest, pyright, ruff, pip-audit, and PyPlexity pass." `
  --json
```

Supported profiles are `cli`, `api`, `data`, and `ml`.

Useful planning commands:

```powershell
.\.venv\Scripts\pydex plan draft --request "Build a Python CLI." --profile cli --preview --json
.\.venv\Scripts\pydex plan show --json
.\.venv\Scripts\pydex plan review --json
```

PyDex treats the current accepted plan as authoritative. If a new request does not fit the active
roadmap, planning blocks instead of silently replacing the work direction.
Plan review also flags root-wide packet scope, speculative abstractions, broad rewrites, and
missing validation or acceptance evidence before packets lock.

## Initialize

Initialize prepares the target repo for Python development.

```powershell
.\.venv\Scripts\pydex initialize inspect --json
.\.venv\Scripts\pydex initialize apply --json
```

Initialize can create or repair:

- `.python-version`
- `pyproject.toml`
- `README.md`
- `AGENTS.md`
- `.gitignore`
- `config/logging.yaml`
- `config/pydex.yaml`
- `src/<module>/__init__.py`
- `src/<module>/logging_config.py`
- `tests/test_smoke.py`
- repo-local `.venv/` and dependency sync through `uv`

Generated projects include `[tool.pyplexity]` with:

- `preset = "balanced"` for new projects
- `preset = "brownfield"` for existing projects
- `json_out = ".pydex/artifacts/pyplexity.json"`
- excludes for `.pydex/`, `.codex/`, `.codex-memory/`, `.venv/`, caches, builds, generated/vendor
  paths, `docs/plans/`, and `docs/proofs/`

See [docs/initialize-engine.md](docs/initialize-engine.md).

## Develop

Develop runs one packet at a time and enforces packet write boundaries.

```powershell
.\.venv\Scripts\pydex develop inspect --json
.\.venv\Scripts\pydex develop start --json
.\.venv\Scripts\pydex develop validate --json
.\.venv\Scripts\pydex develop complete --summary "Completed the packet." --json
```

When PyPlexity runs, PyDex reports it as `quality_gate`. Exit code `1` blocks as a quality failure;
exit code `2` blocks as a configuration or runtime failure. The JSON report is written to:

```text
.pydex/artifacts/pyplexity.json
```

See [docs/develop-engine.md](docs/develop-engine.md).

## Review

Review reruns the packet harness, builds a bounded review bundle, and records clean, blocked, or
needs-fixes outcomes.

```powershell
.\.venv\Scripts\pydex review inspect --json
.\.venv\Scripts\pydex review prepare --json
.\.venv\Scripts\pydex review run --json
.\.venv\Scripts\python -m pydex.review history --json
```

When a project has `[tool.pyplexity]`, review requires the PyPlexity validation command for a clean
pass.
Every review pass also checks for scope creep against the accepted plan, intent contract, packet
boundaries, and allowed write paths.

See [docs/review-engine.md](docs/review-engine.md).

## Advanced Features

Codex policy inspection:

```powershell
.\.venv\Scripts\pydex codex policy inspect --json
.\.venv\Scripts\pydex codex policy render --profile planning
.\.venv\Scripts\pydex codex policy render --profile qa
.\.venv\Scripts\pydex codex policy render --profile develop
```

The project policy forbids Fast mode, defines planning and QA workflow profiles as `gpt-5.5`
with `xhigh` reasoning, and defines initialize/develop as `gpt-5.5` with `medium` reasoning.
PyDex reports global Codex settings violations read-only; it does not edit user Codex config.

Team/worktree orchestration:

```powershell
.\.venv\Scripts\pydex team inspect --json
.\.venv\Scripts\pydex team plan --max-workers 2 --json
.\.venv\Scripts\pydex team provision --max-workers 2 --json
.\.venv\Scripts\pydex team status --json
.\.venv\Scripts\pydex team close --work-id work-100-alpha --force --json
```

Project-local adapters:

```powershell
.\.venv\Scripts\python -m pydex.assets install --json
.\.venv\Scripts\python -m pydex.hooks install --json
.\.venv\Scripts\python -m pydex.mcp install --json
.\.venv\Scripts\python -m pydex.notifications scan --json
```

Read-mostly MCP surfaces:

- `memory-state` for current intent, plan, work, blockers, and snapshots
- `repo-intel` for repo layout, repo-map entities, and harness summaries

## Runtime Files

- `.pydex/` is canonical local runtime state.
- `.pydex/current/*.json` are derived current views.
- `.pydex/state/*.jsonl` are append-only ledgers.
- `.pydex/review/` stores review bundles and pass history.
- `.pydex/artifacts/pyplexity.json` stores the latest PyPlexity JSON result.
- `.codex-memory/` is an ignored local compatibility bridge when explicitly exported.
- `.codex/pydex/` is an ignored local adapter install target.
- `config/pydex.yaml` stores project-local operator settings.

Do not commit generated runtime state, raw proof transcripts, virtual environments, caches, or local
adapter outputs.

## Current Status

The scoped release plan is complete. The strongest release claim is for CLI-first Python
repositories. API and data extension paths are proven through seeded external fixture workflows.
The ML path is proven through planning and initialize posture so PyDex can preserve PyTorch and
PyTorch Lightning defaults without making heavyweight training installs part of the first release
bar.

Validated packaged support floor: Python `3.14`.

## Local Proof Evidence

Proof evidence is generated locally under `.pydex/proofs/`, not released as tracked source.
Sanitized summaries may be written under `.pydex/proofs/summaries/`. These files include scenario
names, success state, command names, return codes, setup/toolchain status, workflow status, and
validation command results. They do not include raw stdout/stderr, usernames, temp paths, interpreter
paths, wheelhouse paths, or absolute local paths.

Raw local proof transcripts are optional and ignored under `.pydex/proofs/raw/`.

```powershell
.\.venv\Scripts\python scripts\run_core_runtime_proof.py `
  --scenario full-cli `
  --output .pydex\proofs\summaries\work-050-full-cli-proof.json `
  --raw-output .pydex\proofs\raw\work-050-full-cli-proof.raw.json `
  --json

.\.venv\Scripts\python scripts\run_extension_surface_proof.py `
  --scenario all `
  --output .pydex\proofs\summaries\work-095-extension-surface-proof.json `
  --raw-output .pydex\proofs\raw\work-095-extension-surface-proof.raw.json `
  --json
```

## Developing PyDex Itself

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install uv==0.11.7
.\.venv\Scripts\uv sync --locked --group dev
.\.venv\Scripts\pydex setup
```

Run the baseline harness:

```powershell
.\.venv\Scripts\python -m pytest --cov=src --cov-report=term-missing --cov-fail-under=90
.\.venv\Scripts\pyright src tests
.\.venv\Scripts\ruff check .
.\.venv\Scripts\pip-audit .
.\.venv\Scripts\pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json
git diff --check
```

## Documentation

- [docs/operator-cli.md](docs/operator-cli.md)
- [docs/runtime-state-contract.md](docs/runtime-state-contract.md)
- [docs/planning-engine.md](docs/planning-engine.md)
- [docs/initialize-engine.md](docs/initialize-engine.md)
- [docs/develop-engine.md](docs/develop-engine.md)
- [docs/review-engine.md](docs/review-engine.md)
- [docs/team-orchestration.md](docs/team-orchestration.md)
- [docs/merge-supervision.md](docs/merge-supervision.md)
- [docs/asset-install.md](docs/asset-install.md)
- [docs/hooks-and-notifications.md](docs/hooks-and-notifications.md)
- [docs/mcp-state-tooling.md](docs/mcp-state-tooling.md)
- [docs/core-runtime-proof.md](docs/core-runtime-proof.md)
- [docs/extension-surface-proof.md](docs/extension-surface-proof.md)
