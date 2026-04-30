# PyDex Review Engine

`pydex review` is the native review-runtime surface for PyDex.

## Commands

- `pydex review inspect`
  - resolves the active or next-ready review packet
  - surfaces the derived bounded scope and reviewer roles
- `pydex review prepare`
  - runs the packet validation commands as a hard pre-review gate
  - writes the current review bundle, including blocked prepare outcomes, to `.pydex/review/current-review.json`
- `pydex review run`
  - reruns prepare, applies the deterministic local review checks, and writes blocked, non-clean, and clean outcomes to:
    - `.pydex/review/latest-pass.json`
    - `.pydex/review/latest-release-pass.json` only when a clean run covers the terminal review-handoff packet, canonical work state is quiescent, and the review scope widens to the full completed authoritative packet set for repo-level sign-off
    - `.pydex/review/pass-history.jsonl`
- `pydex review history`
  - shows recent persisted review passes

## Runtime Contract

- Review is fail-closed when:
  - there is no active or next-ready review-target packet
  - an explicit target packet does not hand off through the native review workflow
  - an explicit target packet is already blocked
  - dependencies are unresolved
  - the pre-review harness fails
- Review scope is bounded to:
  - the target review packet
  - its done dependency chain
  - concrete files inside the project root only
  - allowed packet scope minus forbidden packet scope
- Every review pass includes a plan scope guard:
  - `in_scope` findings block when they affect packet acceptance, guardrails, or validation
  - `scope_creep` findings block when reviewed changes add unplanned behavior, abstractions,
    dependencies, files, or policy outside the accepted plan
  - `needs_user_decision` findings block when a change may be valuable but needs plan revision
    before acceptance
- Repo-level release sign-off widens the terminal review packet into:
  - the full completed authoritative packet set in the accepted plan
  - the terminal target packet itself
  - the union of their concrete in-repo artifacts
  - no packet-local forbidden-scope carryover from the terminal packet alone
  - this applies whether the accepted plan has one terminal review packet or several
- In-scope review findings currently cover:
  - missing concrete review artifacts
  - missing tests for source-bearing review scopes
  - missing docs for source-bearing review scopes
  - missing Python-first harness markers
  - source artifacts that drift beyond the accepted packet intent and allowed path scope
  - missing or stale readiness evidence for QA-ready and production-ready packets
  - UI readiness without project-provided journey evidence
  - user-facing error or recovery claims without mapped proof
  - required visual evidence that is absent from the prepared review scope
  - missing module docstrings in reviewed Python source
  - missing docstrings on reviewed public Python symbols
  - bare `except:` handlers in reviewed Python source
  - direct `print()` calls in reviewed Python runtime code
  - TODO/FIXME/HACK comment markers inside the reviewed Python scope

## Durable Artifacts

- `.pydex/review/current-review.json`
- `.pydex/review/latest-pass.json`
- `.pydex/review/latest-release-pass.json`
- `.pydex/review/pass-history.jsonl`

## Notes

- This packet implements a deterministic local review runtime, not embedded LLM reviewers.
- Recursive multi-agent QA still remains the higher-order external quality gate for major implementation work.
- `.pydex/review/latest-pass.json` is packet-scoped and may reflect a later targeted blocked recheck.
- `.pydex/review/latest-release-pass.json` preserves the latest clean repo-level sign-off for the terminal review-handoff packet and the completed authoritative packet set in the accepted plan.
- `prepare` and `run` reuse validation evidence by default when the fingerprint still matches.
  `--no-reuse` forces fresh validation, and `--explain-reuse` adds reuse reasoning to the report.
- Review treats scope creep as a QA failure, not a harmless note. If a change adds behavior,
  abstractions, dependencies, files, or policy outside the accepted plan, the plan must be revised
  before review can accept it.
