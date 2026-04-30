# Core Runtime Proof

`work-050-core-runtime-proof` is an evidence gate, not a feature packet.

The proof surface is intentionally outside `src/` so the runtime has to succeed on a real
consumer repository instead of being hand-validated from inside the PyDex source tree.

## Scenarios

The executable proof runner is:

```powershell
.\.venv\Scripts\python scripts\run_core_runtime_proof.py --scenario full-cli --json
```

Supported scenarios:

- `full-cli`
  - creates a temporary Python CLI repo
  - builds a packaged PyDex wheel
  - installs that wheel into a project-local operator environment under `.pydex/operator`
  - runs `setup -> plan -> initialize -> develop -> review` through the packaged operator
  - exercises the packaged operator launcher, `launch`, `status`, `resume`, `develop`, and `review`
  - installs packaged project-local hooks and executes the generated hook command
  - installs packaged project-local MCP config and probes both generated stdio servers
  - captures `.pydex/current/*` replay artifacts
- `blocked-review`
  - creates a temporary Python CLI repo
  - installs a packaged PyDex wheel into a project-local operator environment under `.pydex/operator`
  - runs `setup -> plan -> initialize` through the packaged operator
  - proves that `review inspect` returns an explicit blocked report before a review packet is ready

The runner exits nonzero until the full core-runtime proof is genuinely satisfied.

## Why The Proof Uses A Project-Local Operator Environment

The accepted product posture is project-scope by default. This proof therefore validates a
packaged, consumer-repo-local operator path rather than an in-repo editable dev shortcut.

The operator installation intentionally lives under `.pydex/operator` instead of the managed
application `.venv`. The app environment belongs to the target project and is allowed to be
recreated by `uv sync`, while the packaged PyDex operator must remain stable across that lifecycle.

Consumer-repo proof commands must also run with host virtualenv variables and `PYDEX_*` overrides
scrubbed. The proof is not allowed to pass by relying on source-repo runtime leakage.

That means the proof intentionally checks:

- packaged installation still works after `initialize`
- the packaged operator owns the bootstrap path, not just the post-bootstrap runtime
- the packaged operator launcher itself works from the consumer repo
- `pydex launch` works through the packaged operator surface instead of only through direct module execution
- the packaged operator survives consumer-repo dependency sync without becoming a project runtime dependency
- runtime commands can consume canonical `.pydex/current` state in a real consumer repo
- current-state replay and blocked-state reporting survive the transition from bootstrap runner to
  consumer-local operator

## Local Evidence Bundle

The proof bundle must produce:

- sanitized local summaries under `.pydex/proofs/summaries/*.json`
- command names and return codes for each operator step
- setup/toolchain status
- workflow status and validation command results
- current-state replay facts from `.pydex/current`
- factual proof notes for the packaged operator path

Raw stdout/stderr, usernames, temp paths, interpreter paths, wheelhouse paths, and absolute local
paths are kept out of sanitized summaries. Optional raw transcripts belong under
`.pydex/proofs/raw/`.

## Current Replacement Standard

PyDex is only allowed to claim the CLI-first replacement gate when all of these are true:

- the full `setup -> plan -> initialize -> develop -> review` path passes in the external proof
- the packaged operator launcher and `launch` surface are proven from the consumer repo
- packaged hook installation and the generated hook command succeed from the consumer repo
- packaged MCP installation and both generated stdio server commands answer JSON-RPC probes
- blocked states remain explicit and machine-readable on the real consumer repo
- current-state replay reflects the active packet progression without manual ledger surgery
- the packaged operator remains isolated from the managed application runtime
