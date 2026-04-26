# Extension Surface Proof

`work-095-extension-surface-proof` validates the supported extension paths without widening the
release-1 replacement claim beyond CLI-first repositories. The proof uses seeded temporary
external fixture repos executed through the packaged PyDex operator, not hand-maintained
consumer repositories outside this workspace.

The executable proof runner is:

```powershell
.\.venv\Scripts\python scripts/run_extension_surface_proof.py --scenario all --json
```

## Scenarios

- `api`
  - creates a seeded temporary FastAPI-oriented fixture repo
  - installs the packaged PyDex wheel into a project-local operator environment under `.pydex/operator`
  - runs `setup -> plan -> initialize -> develop -> review` through the packaged operator
  - proves the accepted FastAPI + async + typed-boundary defaults on a seeded temporary external fixture repo
- `data`
  - creates a seeded temporary SQL-oriented fixture repo
  - runs the same packaged operator lifecycle
  - proves raw parameterized SQL from `sql/*.sql` and a dataclass-based internal result model on a seeded temporary external fixture repo
- `ml`
  - creates a seeded temporary ML-oriented fixture repo with optional `torch` and `pytorch-lightning` dependencies
  - runs `setup -> plan -> initialize -> develop inspect` through the packaged operator
  - proves the accepted ML planning and initialize posture without claiming full ML execution or heavyweight training installs as part of the release-1 replacement bar

## Why ML Stops Earlier

The accepted product posture is still CLI-first for the replacement claim. The ML extension path
is in scope, but its purpose here is to prove that PyDex preserves the correct planning and
initialize defaults for neural-net repos.

That means the ML proof validates:

- profile-specific planning packets
- the PyTorch and PyTorch Lightning imperative
- initialize profile detection from repo metadata and accepted intent
- the correct next-ready packet transition into the ML build packet

It does not claim that heavyweight ML runtime execution is required for release-1 replacement
readiness.

## Public Evidence Bundle

The extension proof bundle must produce:

- sanitized public summaries under `docs/proofs/*.json`
- packaged-operator command names and return codes for each profile
- setup/toolchain status for each fixture repo
- workflow status and validation command results across every scenario
- review-clean evidence for the API and data scenarios
- current-state replay facts from the seeded temporary external fixture repos
- profile-specific proof notes that explain exactly what was proven

Raw proof transcripts are local-only evidence and belong under `.pydex/proofs/raw/`, not
`docs/proofs/`.
