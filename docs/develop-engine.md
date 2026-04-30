# Develop Engine

The develop engine turns the active executable work packet into a durable operator workflow.

## Command Surface

The native develop commands are:

```powershell
.\.venv\Scripts\pydex develop inspect --json
.\.venv\Scripts\pydex develop start --json
.\.venv\Scripts\pydex develop validate --json
.\.venv\Scripts\pydex develop complete --summary "Completed the packet." --json
.\.venv\Scripts\pydex develop block --summary "Blocked on validation." --reason "Tests failed." --json
.\.venv\Scripts\pydex develop decision --kind architecture --summary "Keep serial execution." --rationale "The develop lane should stabilize before orchestration expands." --json
```

## Packet Resolution

- `inspect` and the mutation commands prefer the single active develop packet.
- If no develop packet is active, they fall back to the current `next_ready_work_id`.
- If multiple packets are active, the workflow fails closed on packet-authority ambiguity.
- Packets that do not hand off through `pydex develop` are out of scope for this command group.

## Guardrails

The develop engine enforces:

- dependency readiness from canonical state
- packet handoff compatibility
- packet-authority ambiguity blocking
- changed-file scope checks against `allowed_write_paths` and `forbidden_write_paths`
- targeted packet validation commands before completion

PyDex ignores runtime byproducts such as `.pydex/**`, `.codex/**`, `.codex-memory/**`,
`.cache/**`, `__pycache__/**`, `.pytest_cache/**`, `.ruff_cache/**`, `.mypy_cache/**`,
`.coverage*`, and `htmlcov/**` when it checks changed-file scope.
Pre-existing dirty files do not block a queued or ready packet before activation. Once a packet
becomes active, scope checks tighten to the files changed during that packet's active window.
If `git status` is unavailable, PyDex fails closed instead of claiming that packet write-boundary
checks still ran safely.

## Durable State

The develop engine writes:

- progress transitions into `.pydex/state/progress-ledger.jsonl`
- session checkpoints into `.pydex/state/session-ledger.jsonl`
- optional develop-time decisions into `.pydex/state/decision-log.jsonl`

After each mutation, PyDex rewrites `.pydex/current/*` so `status` and `resume` stay aligned with
the latest progress state.

## Validation Behavior

- `validate` runs the packet's current `validation_commands` without mutating the progress status.
- `complete` reruns the packet validation commands and refuses to mark the packet done until they
  pass.
- If `complete` is called against a ready packet, PyDex appends an implicit `in_progress` row
  before it records the final `done` state.
- If validation fails during completion, PyDex records a blocked status instead of claiming the
  packet is done.
- `validate` and `complete` use validation evidence reuse by default. Operators can force a fresh
  run with `--no-reuse` and can ask PyDex to describe reuse decisions with `--explain-reuse`.
- If `inspect` or `validate` explicitly target a completed packet, PyDex fails closed instead of
  presenting that packet as actionable.
- If `decision` hits a guardrail, PyDex returns the same blocked report shape as the other develop
  commands, including machine-readable JSON under `--json`.
- If a validation command cannot be started, PyDex returns a blocked result instead of crashing the
  workflow.
- PyPlexity validation is reported as `quality_gate`. Exit code `1` blocks as a quality failure;
  exit code `2` blocks as a config/runtime failure. When it runs, PyDex notes the JSON artifact at
  `.pydex/artifacts/pyplexity.json`.
- When a packet has a readiness contract, completion requires mapped readiness evidence. A
  prototype packet is blocked if the completion summary tries to call it QA-ready or
  production-ready.

## Evidence Reuse

The develop engine records every validation command in `.pydex/state/validation-ledger.jsonl`.
Successful evidence can be reused only when the current command, environment fingerprint, packet
scope, and relevant project files still match. Reused validation is reported explicitly in command
results and done evidence. Incomplete fingerprints, changed source/config/lock files, failed
records, or weaker validation tiers require a fresh run.

## Current Packet Contract

`work-048-develop-engine` now uses targeted packet validation:

```powershell
uv run pytest tests/workflows/develop tests/cli/test_develop_commands.py -q --no-cov
uv run pyright src/pydex/workflows/develop src/pydex/cli tests/workflows/develop tests/cli/test_develop_commands.py
uv run ruff check src/pydex/workflows/develop src/pydex/cli tests/workflows/develop tests/cli/test_develop_commands.py
uv run pip-audit
uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json
```

The packet-local pytest command uses `--no-cov` so targeted develop-engine validation does not
inherit the repo-wide coverage gate.
