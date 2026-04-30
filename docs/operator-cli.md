# PyDex Operator CLI

`work-020-operator-cli` introduces the packaged Typer operator surface that sits on top of canonical `.pydex` runtime state.

## Supported Commands In This Packet

- `pydex doctor`
- `pydex setup`
- `pydex status`
- `pydex resume`
- `pydex launch`
- `pydex config show`
- `pydex codex policy inspect`
- `pydex codex policy render`
- `pydex plan draft`
- `pydex plan show`
- `pydex plan review`
- `pydex initialize inspect`
- `pydex initialize apply`
- `pydex develop inspect`
- `pydex develop start`
- `pydex develop validate`
- `pydex develop complete`
- `pydex develop block`
- `pydex develop decision`
- `pydex review inspect`
- `pydex review prepare`
- `pydex review run`
- `pydex team inspect`
- `pydex team plan`
- `pydex team provision`
- `pydex team status`
- `pydex team close`

## Operator Defaults

- Project scope is the default.
- The root `pydex` CLI currently exposes only project scope.
- `.pydex/` is canonical runtime state.
- `.codex-memory/` is an explicit ignored compatibility bridge, not tracked source.
- PyDex installs require GitHub access in the current shipping model because PyPlexity is a runtime
  dependency sourced from `git+https://github.com/WolVesz/PyPlexity.git`.
- `pydex launch` prefers the packaged project-local operator under `.pydex/operator` when it exists, otherwise it falls back to the project-local `.venv` interpreter and then the current interpreter.
- The project-local asset lifecycle now exists through `python -m pydex.assets ...`, but root CLI integration for `pydex assets ...` is still later work.
- The planning engine now lives on the root CLI and is allowed to wire `src/pydex/cli/**`
  even though the underlying planning logic lives under `src/pydex/workflows/plan/**`.
- Provisioned worktrees use `.pydex/shared-root.txt` so canonical runtime state continues to live
  under the owner repo instead of drifting into per-worktree copies.
- PyDex stores Codex model and reasoning policy in project config, inspects global Codex settings
  read-only, and reports Fast-mode policy violations instead of mutating user config.

## Setup Modes

`pydex setup` always refreshes canonical current views from `.pydex/state` and verifies that `uv`
is runnable for the active PyDex environment.

Toolchain bootstrap behavior:

- Setup may be the first PyDex command in an empty target directory. If no parent PyDex project,
  Python project, or Git repository is found, setup treats the current directory as the new project
  root and creates `.pydex/` there.
- If setup starts inside an existing parent PyDex project, Python project, or Git repository, it
  uses that parent root instead of creating a second runtime root below it.
- If a working active-environment `uv` is present, setup reports `toolchain_status=ready`.
- If the active virtual environment does not already provide `uv`, setup installs `uv` into that
  same environment with the active interpreter's isolated pip command, then reports
  `toolchain_status=installed`. The install subprocess runs from the interpreter directory, not the
  untrusted target repo root.
- If PyDex is not running inside a virtual environment, setup reports `status=blocked`, includes a
  blocker explaining how to activate or create a venv, and does not use or install global or
  user-scope tools.
- Setup does not create the target project `.venv/` or run dependency sync. Initialize owns project
  scaffold, target `.venv/`, and `uv sync`.
- The shared resolver does not trust a `uv` executable found in the current target repo through
  PATH unless its original PATH location belongs to the active interpreter environment.

JSON setup output includes `status`, `toolchain_status`, `uv_command`, `toolchain_actions`, and
`blocked_reasons` in addition to the runtime-state fields. Plain-text setup output includes the
same status, action, toolchain, and blocker information as key-value lines.

Optional compatibility bridge behavior:

- `--compatibility-bridge import`
  Imports `.codex-memory/*.jsonl` into canonical `.pydex/state` and rebuilds current views.
- `--compatibility-bridge export`
  Refreshes canonical current views, then explicitly exports canonical ledgers to `.codex-memory/`.

## Validation Gate

Generated Python projects include PyPlexity as the default deterministic quality gate:

```powershell
uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json
```

PyDex reports this command as `quality_gate`. Exit code `1` blocks as a quality failure, while exit
code `2` blocks as a PyPlexity configuration or runtime failure. The JSON artifact can be inspected
at `.pydex/artifacts/pyplexity.json`.

## Status And Resume

- `pydex status` summarizes the current plan and work queues from canonical runtime state.
- `pydex resume` surfaces the next ready `work_id`, packet title, and handoff target.
- If canonical state has not been initialized but a compatible `.codex-memory/` bridge exists, both commands tell the operator to run `pydex setup --compatibility-bridge import`.

## Config Discovery

Project-local operator config lives in `config/pydex.yaml` when present.

Supported keys:

- `compatibility_bridge_mode`
- `launch_default_command`
- `logging_profile`
- `codex_policy`

`codex_policy` defaults forbid Fast mode, map planning and QA workflows to `gpt-5.5` with
`xhigh` reasoning, and map develop/initialize workflows to `gpt-5.5` with `medium` reasoning.
`pydex config show` and `pydex doctor` include the current Codex policy status and any blocked
Fast-mode reasons.

Environment variables with the `PYDEX_` prefix override YAML values.

## Codex Policy Surface

- `pydex codex policy inspect --json` reads the project policy plus `~/.codex/config.toml` and
  reports disallowed root/profile `service_tier = "fast"` or `[features].fast_mode = true`.
- `pydex codex policy render --profile planning|qa|develop` prints a safe settings snippet with
  the configured model, reasoning effort, and `fast_mode = false`.
- The policy surface never edits global Codex settings.

## Planning Surface

- `pydex plan draft` creates a planning draft or surfaces blocking material intent questions.
  Production-grade drafts need users, workflows, output shape, acceptance criteria, validation
  evidence, recovery behavior, architecture assumptions, and autonomy boundaries.
- `pydex plan draft --accept-assumptions --preview` lets the operator inspect a planning package,
  but material ambiguity still blocks non-prototype work.
- `pydex plan draft --prototype` is the explicit exploratory path; it records unresolved material
  questions and cannot be used for QA-ready or production-ready claims.
- `pydex plan show` returns the current accepted plan revision, revision-bound intent summary,
  current packet statuses, and packet order from canonical replay.
- `pydex plan review` runs the deterministic local Socratic hardening pass against the current
  canonical plan.
- Plan review flags unresolved material questions, missing user workflows, missing evidence,
  missing stop conditions, root-wide packet scope, speculative abstractions, broad rewrites, and
  other adversarial pre-mortem risks before packets lock.

## Team Surface

- `pydex team inspect` shows the current conservative orchestration posture.
- `pydex team plan` selects a worker wave only from explicitly parallel-safe develop packets with
  non-overlapping write scopes.
- `pydex team provision` creates worktrees under the managed sibling root and moves the selected
  packets to `in_progress`.
- `pydex team status` shows the observed lifecycle state of provisioned worktrees and fails
  closed if the recorded active state no longer matches git or the filesystem.
- `pydex team close` removes a provisioned worktree lane and records the close event durably.

See [team-orchestration.md](team-orchestration.md)
for the detailed contract.
