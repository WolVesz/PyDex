# PyDex Planning Engine

`work-040-planning-engine` introduces a native planning surface to PyDex.

## Supported Commands

- `pydex plan draft`
- `pydex plan followup`
- `pydex plan show`
- `pydex plan review`

## Planning Behavior

- `pydex plan draft` captures the request, selected Python profile, and any explicit intent
  inputs such as purpose, success criteria, imperatives, or anti-goals.
- By default, PyDex surfaces material unresolved questions before it writes canonical plan state.
  Production-grade work must identify target users, primary workflows, final output, acceptance
  criteria, validation evidence, failure/recovery behavior, architecture assumptions, and autonomy
  boundaries.
- `--accept-assumptions` can only fill low-risk defaults. It does not bypass material ambiguity
  that could change implementation, validation, architecture, scope, user acceptance, security,
  data handling, or recovery behavior.
- `--prototype` is the explicit escape hatch for exploratory work. Prototype plans can carry
  unresolved material questions, but PyDex records `readiness_posture=prototype_only` and the work
  must not be labeled QA-ready, customer-ready, release-ready, or production-ready.
- `--preview` builds the intent contract, generated packets, and review result without mutating
  `.pydex/state` or `.codex-memory/`.
- When a roadmap is already active, persisted drafting only updates the active revision when the
  new intent still matches the current executable packet set closely enough to be safe. The
  compatibility check is packet-authoritative: it follows the active packet set rather than any
  stale same-revision intent row.
- If an earlier same-revision intent row drifted away from the active packet set, a compatible
  replan can realign the current intent back to the executable roadmap without replacing the
  packet projection.
- If the new request would rebind the roadmap to a different problem, PyDex blocks both preview
  and persisted drafting against that active roadmap until the operator performs an explicit
  roadmap revision.
- If the active roadmap has no replayable current intent contract, PyDex also blocks preview and
  persisted drafting until that control-plane state is repaired.
- `pydex plan followup` creates a new authoritative plan revision for post-completion work. It
  carries prior state as context and starts at the first develop packet when setup evidence is fresh
  and reusable, avoiding an unnecessary initialize packet.

## Generated Artifacts

When a draft is persisted, PyDex appends:

- an accepted `intent_contract` decision in canonical `.pydex/state/decision-log.jsonl`
- an accepted `plan_revision` row plus executable packet projection when no active plan exists
- or a revision-bound intent update that preserves the active executable packet set when the
  current roadmap is already in flight
- a queued work-status row for the first dependency-ready packet when a new packet projection is
  created
- planning session events in canonical `.pydex/state/session-ledger.jsonl`

The canonical `.pydex/current` views are then regenerated from those append-only ledgers.

## Review Rules

`pydex plan review` runs the local Socratic hardening pass over the current canonical plan.

The local review fails closed when:

- intent confidence is too low
- the desired final output or purpose is missing
- unresolved material questions remain on a non-prototype intent
- target users, primary workflows, validation evidence, failure/recovery behavior, architecture
  assumptions, or autonomy boundaries are missing
- a packet is not traceable to the accepted intent or lacks stop conditions
- packets are too coarse to execute safely
- initialize is not the first handoff
- review is not the final handoff
- packet write boundaries are missing
- the baseline Python harness markers are missing
- a parallel-safe claim lacks rationale, worker bounds, or an integration strategy
- a packet claims User QA, production, business-ready, or guided-UX readiness without a
  `ReadinessContract`
- a QA-ready or production-ready packet lacks mapped validation or artifact evidence
- a UI surface lacks observable user journeys
- a data or upload surface lacks explicit input-validation and recovery evidence

Socratic review is intentionally adversarial: it must answer whether an engineer could implement
the plan without guessing and surface what a user, engineer, architect, QA reviewer, operator, or
future maintainer would regret not knowing before work starts. Material critiques become blocking
clarification questions.

## Readiness Contracts

Work packets can include a `readiness_contract` with:

- `production_tier`: `prototype`, `qa_ready`, or `production_ready`
- `product_surfaces`: `cli`, `api`, `ui`, `data`, `ml`, or `docs`
- target users, observable journeys, evidence requirements, failure modes, and notes

Prototype packets may be useful, but PyDex must not label them QA-ready. QA-ready and
production-ready packets require evidence requirements mapped to packet validation commands or
concrete artifact paths so static checks cannot masquerade as user-workflow proof.

## Python Defaults

Generated packets preserve the accepted Python-first defaults:

- `uv` with a local `.venv/`
- Pyright, Ruff, pytest with `>95%` coverage, `pip-audit`, and PyPlexity
- Typer for CLI surfaces
- FastAPI for API surfaces
- raw parameterized SQL for data-heavy paths
- PyTorch plus PyTorch Lightning for neural-net surfaces

## Operator Notes

- `pydex plan show` reflects the current canonical planning state, revision-bound intent, and
  replayed packet statuses instead of raw packet rows.
- The planning engine uses `.pydex/` as canonical state and respects `.codex-memory/` only as
  an explicit compatibility bridge.
- The root `pydex plan ...` command is the supported operator surface; the planning logic itself
  lives under `src/pydex/workflows/plan/` and `src/pydex/review/plan/`.
