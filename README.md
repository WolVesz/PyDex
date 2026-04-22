# PyDex

PyDex is a Python-native Codex runtime for disciplined Python development workflows.

## Current Status

The package foundation, canonical runtime-state layer, packaged operator CLI, project-local
asset ownership framework, native planning engine, native initialize engine, native
develop engine, native review runtime, core runtime proof, conservative team orchestration,
merge supervision, hooks and notifications, MCP state tooling, and release hardening are
complete. The final scoped packet, `work-095-extension-surface-proof`, is now complete with
a seeded external fixture evidence bundle for the API and data execution paths plus the ML
planning-and-initialize posture path.

## Engineering Baseline

- Python-first, CLI-first
- Validated packaged support floor: Python `3.14`
- `uv` with a local `.venv/`
- Typer for CLI surfaces
- Pyright for static typing
- Ruff for linting and import normalization
- pytest with `>95%` coverage
- `pip-audit` for dependency auditing
- Runtime configuration in `config/*.yaml`
- Tool configuration in `pyproject.toml`
- Set `PYDEX_LOGGING_PROFILE=prod` to switch the runtime logger to JSON output.
- `.pydex/` is the canonical runtime-state root.
- `.codex-memory/` is an explicit compatibility bridge, not a default mirror.

## Quick Start

```powershell
py -3.14 -m uv sync
py -3.14 -m uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=95
py -3.14 -m uv run pyright
py -3.14 -m uv run ruff check .
py -3.14 -m uv run pip-audit
```

Once the environment is synced, the package entrypoint is available through:

```powershell
py -3.14 -m uv run pydex --help
```

The packaged operator surface now includes:

```powershell
py -3.14 -m uv run pydex doctor
py -3.14 -m uv run pydex setup
py -3.14 -m uv run pydex status
py -3.14 -m uv run pydex resume
py -3.14 -m uv run pydex launch --dry-run status
py -3.14 -m uv run pydex config show --json
```

The planning surface is now available through:

```powershell
py -3.14 -m uv run pydex plan draft --request "Build a Python CLI." --profile cli --json
py -3.14 -m uv run pydex plan draft --request "Build a Python CLI." --profile cli --accept-assumptions --preview --json
py -3.14 -m uv run pydex plan show --json
py -3.14 -m uv run pydex plan review --json
```

Active-roadmap planning is packet-authoritative. In practice, that means `pydex plan draft`
will block incompatible replans against the current executable roadmap and can safely realign
the current intent back to that roadmap if an older same-revision intent row drifted.

The initialize surface is now available through:

```powershell
py -3.14 -m uv run pydex initialize inspect --json
py -3.14 -m uv run pydex initialize apply --json
py -3.14 -m uv run pydex initialize apply --allow-toolchain-install --json
```

`pydex initialize apply` now normalizes the Python-first repo baseline, repairs legacy
operator-config bridge-mode values when needed, reuses a matching valid repo-local `.venv/`,
recreates a drifted `.venv/`, normalizes existing minimal `pyproject.toml` files into a
runnable baseline, generates a project-local `src/<module>/logging_config.py` helper for
consumer repos, reuses flat or `src/` package roots when they already exist, blocks ambiguous
multi-package layouts instead of guessing, blocks conflicting `.python-version` pins before
mutation, blocks unsupported dynamic-version projects before `uv sync`, isolates initialize-run
coverage from the repo's default `.coverage` database, runs `uv sync`, and enforces the post-init
harness before handing the repo to development. When you bootstrap an external repo that is not initialized yet, run PyDex
from an already installed environment or binary instead of `uv run pydex ...` inside that
target repo, because `uv` parses the target `pyproject.toml` before PyDex can repair it.

The develop surface is now available through:

```powershell
py -3.14 -m uv run pydex develop inspect --json
py -3.14 -m uv run pydex develop start --json
py -3.14 -m uv run pydex develop validate --json
py -3.14 -m uv run pydex develop complete --summary "Completed the packet." --json
py -3.14 -m uv run pydex develop block --summary "Blocked on validation." --reason "Tests failed." --json
py -3.14 -m uv run pydex develop decision --kind architecture --summary "Keep serial execution." --rationale "Packet execution should stabilize before orchestration expands." --json
```

`pydex develop` resolves the single active develop packet first and falls back to the current
`next_ready_work_id` when no develop packet is active. It fails closed on packet-authority
ambiguity, enforces changed-file scope against the current packet's `allowed_write_paths` and
`forbidden_write_paths`, records progress and session checkpoints durably in `.pydex/state`,
and reruns the packet validation commands before it allows a `done` transition. Pre-existing
dirty files do not block a queued or ready packet before activation; once the packet is active,
scope checks tighten to the files changed during that packet's active window. If `git status` is
unavailable, PyDex fails closed instead of pretending packet write-boundary checks still ran, and
blocked `decision` calls now return the same machine-readable JSON report shape as the other
develop commands. The packet-local pytest command uses `--no-cov` so targeted develop-engine
validation does not inherit the repo-wide coverage gate. See
[docs/develop-engine.md](docs/develop-engine.md)
for the full contract.

The review surface is now available through:

```powershell
py -3.14 -m uv run pydex review inspect --json
py -3.14 -m uv run pydex review prepare --json
py -3.14 -m uv run pydex review run --json
py -3.14 -m uv run python -m pydex.review history --json
```

`pydex review` derives a bounded review scope from the target packet and its done dependency
chain, runs the packet validation commands before review, persists the current review bundle in
`.pydex/review/current-review.json`, records pass history in `.pydex/review/pass-history.jsonl`,
and emits deterministic reviewer outcomes for architecture, engineering, testing, optimization,
and Python-specific perspectives. Explicit `--work-id` review is supported for targeted rechecks
of review-target packets, including completed-packet rechecks when you need to re-run the review
after a later fix. The runtime fails closed when the review harness is broken, when a targeted
packet is already blocked, when a packet does not hand off through the native review workflow, or
when packet scope points outside the repo boundary. Review scope stays bounded to project-local
concrete files within the allowed packet scope minus forbidden packet scope, and blocked prepare
or run outcomes are also persisted as durable review artifacts for operator debugging. If the
bounded scope resolves to no artifacts, missing tests, or missing documentation, the pass remains
non-clean. Reviewed Python runtime code is also checked for missing docstrings on modules and
public symbols, bare `except:` handlers, direct `print()` calls, and TODO/FIXME/HACK comment
markers. See
[docs/review-engine.md](docs/review-engine.md)
for the full contract. Use explicit `--work-id` rechecks only for packets that actually hand off
through the native review workflow.

The team orchestration surface is now available through:

```powershell
py -3.14 -m uv run pydex team inspect --json
py -3.14 -m uv run pydex team plan --max-workers 2 --json
py -3.14 -m uv run pydex team provision --max-workers 2 --json
py -3.14 -m uv run pydex team status --json
py -3.14 -m uv run pydex team close --work-id work-100-alpha --force --json
```

`pydex team` keeps serial execution as the default and only selects a worker wave when packets are
explicitly `parallel_safe`, dependency-ready, develop-targeted, and non-overlapping in allowed
write scope. Provisioned worktrees are created under a managed sibling root and receive a local
`.pydex/shared-root.txt` pointer so canonical runtime state stays shared through the owner repo's
`.pydex/` instead of drifting into per-worktree copies. If no safe wave exists, PyDex returns a
serial fallback recommendation instead of inventing fake parallelism. Force-closing an active lane
moves that packet to `blocked` so canonical state remains honest. See
[docs/team-orchestration.md](docs/team-orchestration.md)
for the full contract.

The project-local asset framework is available through the standalone module command surface:

```powershell
py -3.14 -m uv run python -m pydex.assets install
py -3.14 -m uv run python -m pydex.assets status --json
py -3.14 -m uv run python -m pydex.assets refresh
py -3.14 -m uv run python -m pydex.assets remove
```

Project-local operator settings can live in `config/pydex.yaml`. Environment variables with the
`PYDEX_` prefix override those values. See [docs/operator-cli.md](docs/operator-cli.md)
for the command contract, [docs/planning-engine.md](docs/planning-engine.md)
for the intent and packet-generation workflow, and
[docs/asset-install.md](docs/asset-install.md)
for the project-local asset ownership model.

The extension-surface proof is documented in
[docs/extension-surface-proof.md](docs/extension-surface-proof.md),
and the latest seeded external fixture proof transcript lives at
[docs/proofs/work-095-extension-surface-proof.json](docs/proofs/work-095-extension-surface-proof.json).

The runtime-state layer can seed canonical current views from the bootstrap planning ledgers when `.pydex/state` is empty, already matches the compatibility snapshot, or the compatibility snapshot is a strict append-only extension of canonical history:

```powershell
@'
from pathlib import Path
from pydex.state import RuntimeStateService

service = RuntimeStateService(Path.cwd())
service.bootstrap_from_codex_memory()
'@ | py -3.14 -m uv run python -
```
