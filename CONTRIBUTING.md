# Contributing

Thanks for improving PyDex. The project is a Python-native Codex runtime, so
changes should preserve the plan, initialize, develop, and review workflow.

## Local Setup

PyDex is source-distributed and requires GitHub access during install because it
depends on PyPlexity directly from GitHub.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install uv==0.11.7
.\.venv\Scripts\uv sync --locked --group dev
.\.venv\Scripts\pydex setup
```

## Before Opening a Change

Run the focused checks that match your change. For release-facing changes, use
the full local gate:

```powershell
.\.venv\Scripts\python -m pytest --cov=src --cov-report=term-missing --cov-fail-under=90 -q
.\.venv\Scripts\ruff check .
.\.venv\Scripts\pyright src tests
.\.venv\Scripts\pip-audit .
.\.venv\Scripts\pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json
git diff --check
```

## Distribution Hygiene

Keep `.pydex/`, `.codex/`, `.codex-memory/`, `.venv/`, caches, and raw proof
transcripts out of source control. Public proof evidence belongs in
`docs/proofs/*.json` as sanitized summaries only.
