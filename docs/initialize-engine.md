# Initialize Engine

PyDex now exposes the native initialize workflow through:

```powershell
py -3.14 -m uv run pydex initialize inspect --json
py -3.14 -m uv run pydex initialize apply --json
py -3.14 -m uv run pydex initialize apply --allow-toolchain-install --json
```

## Contract

- `inspect` is read-only. It reports the accepted plan revision, inferred Python profile, preferred interpreter version, missing scaffold files, and the validation commands that must pass before development.
- `apply` is mutating. It normalizes the Python-first baseline, bootstraps `uv` plus a repo-local `.venv`, runs `uv sync`, and then enforces the post-init harness.
- A blocked initialize run exits nonzero and still emits structured JSON when `--json` is used.
- If a valid repo-local `.venv/` already exists and matches the selected Python version, `apply` reuses it. If the version drifts, PyDex recreates the environment instead of silently reusing the wrong interpreter.
- If `config/pydex.yaml` was created by an older scaffold with a bare `compatibility_bridge_mode: off`, `apply` repairs it to the current quoted operator contract before validation.
- If an existing `pyproject.toml` is valid but too minimal, `apply` adds the missing build metadata, dev-tool dependency group, wheel-package block, and validation-tool sections needed for a runnable baseline.
- If the repo already contains more than one real package root and wheel-package metadata does not disambiguate the target, `inspect` and `apply` fail closed instead of inventing a shadow package root.
- If `.python-version` conflicts with `requires-python`, initialize blocks before mutation instead of creating the wrong virtual environment first.
- If the repo declares `project.dynamic = ["version"]` without supported build-backend version metadata, initialize blocks before scaffold repair or `uv sync`.
- Initialize-run pytest coverage is isolated from the repo's default `.coverage` database so `python -m pydex initialize apply` and `pydex.exe initialize apply` remain idempotent operator paths.
- On external repos, invoke initialize through an already installed PyDex interpreter or binary. A raw `uv run pydex ...` call from a not-yet-normalized consumer repo can fail before PyDex runs because `uv` parses that repo's `pyproject.toml` first.

## Python-First Defaults

- Prefer Python `3.14` when the current repo and `requires-python` constraints allow it.
- Use `uv` with a repo-local `.venv/`.
- Keep runtime config in `config/*.yaml` and tool config in `pyproject.toml`.
- Use Pyright, pytest coverage, Ruff, and `pip-audit` in the initialized harness.
- Add mypy only when the dependency surface is Pydantic-heavy.

## Scaffold Behavior

The current initialize engine creates or normalizes:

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

Existing files are preserved unless PyDex needs to append missing validation-tool sections or coverage flags to `pyproject.toml`.
Existing `config/pydex.yaml` files are also normalized when they still carry the legacy unquoted bridge-mode value that breaks the operator loader.
When an existing package root already exists, initialize reuses it in either `src/<package>/` or flat `<package>/` layout instead of synthesizing a new package from `project.name`.
Generated `tests/test_smoke.py` files are also normalized forward when PyDex needs to bring an older scaffold up to the current baseline contract.

## Handoff Rule

Initialization is not considered complete until the local harness passes. If any post-init validation command fails, PyDex stops and returns a blocked report instead of handing a broken baseline to development.
