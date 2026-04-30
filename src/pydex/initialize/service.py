"""Low-level Python-first initialization helpers for PyDex-managed projects."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from pydex.paths import package_root
from pydex.toolchain import (
    UV_INSTALL_DISPLAY,
    UV_INSTALL_TIMEOUT_SECONDS,
    UV_VENV_REQUIRED_MESSAGE,
    is_active_virtual_environment,
    isolated_toolchain_environment,
    uv_install_command,
)
from pydex.toolchain import (
    resolve_uv_command_prefix as _shared_resolve_uv_command_prefix,
)

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback
    try:
        import tomli as tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:  # pragma: no cover - optional fallback
        tomllib = None  # type: ignore[assignment]

type InitializeProfile = Literal["cli", "api", "data", "ml"]

_OPERATOR_DEPENDENCY_FLOORS = {
    "click": Version("8.2.1"),
    "packaging": Version("25.0"),
    "pydantic": Version("2.7.0"),
    "pydantic-settings": Version("2.11.0"),
    "pyyaml": Version("6.0.2"),
    "typer": Version("0.19.0"),
}
_PYPLEXITY_DEPENDENCY = '"pyplexity @ git+https://github.com/WolVesz/PyPlexity.git"'
_PYPLEXITY_ARTIFACT_PATH = ".pydex/artifacts/pyplexity.json"
_PYPLEXITY_VALIDATION_DISPLAY = (
    "uv run pyplexity check --format text --json-out "
    f"{_PYPLEXITY_ARTIFACT_PATH}"
)
VALIDATION_COMMAND_TIMEOUT_SECONDS = 30 * 60


@dataclass(frozen=True)
class InitializeContext:
    """Plan-derived context used to inspect or apply initialization."""

    plan_revision: str | None
    next_ready_work_id: str | None
    target_outcome: str | None
    desired_final_output: str | None
    purpose: str | None
    accepted_defaults: tuple[str, ...]
    worktree_policy: str | None


@dataclass(frozen=True)
class InitializeCommand:
    """A resolved initialize command."""

    name: str
    argv: tuple[str, ...]
    display: str
    timeout_seconds: int | None = None
    cwd: Path | None = None


@dataclass(frozen=True)
class CommandExecution:
    """A completed initialize command execution."""

    name: str
    argv: tuple[str, ...]
    display: str
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float = 0.0


@dataclass(frozen=True)
class InitializeInspection:
    """Resolved initialization posture for a project."""

    project_root: Path
    project_name: str
    module_name: str
    profile: InitializeProfile
    python_version: str
    python_version_source: str
    requires_python: str | None
    plan_revision: str | None
    next_ready_work_id: str | None
    worktree_policy: str | None
    pydantic_heavy: bool
    missing_paths: tuple[Path, ...]
    scaffold_targets: tuple[Path, ...]
    notes: tuple[str, ...]
    blocked_reasons: tuple[str, ...]
    validation_commands: tuple[InitializeCommand, ...]
    target_outcome: str | None = None
    uv_command_prefix: tuple[str, ...] | None = None


@dataclass(frozen=True)
class InitializeExecution:
    """Apply result for project initialization."""

    inspection: InitializeInspection
    created_files: tuple[Path, ...]
    updated_files: tuple[Path, ...]
    preserved_files: tuple[Path, ...]
    toolchain_results: tuple[CommandExecution, ...]
    validation_results: tuple[CommandExecution, ...]
    notes: tuple[str, ...]
    blocked_reasons: tuple[str, ...]


class InitializeRuntimeService:
    """Inspect and apply a Python-first repository initialization baseline."""

    def __init__(self, project_root: Path):
        self.project_root = project_root.resolve()

    def inspect(self, context: InitializeContext) -> InitializeInspection:
        """Resolve the initialization posture without mutating the project."""

        pyproject_path = self.project_root / "pyproject.toml"
        pyproject_data, pyproject_error = _load_pyproject_data(pyproject_path)
        project_name = _infer_project_name(self.project_root, pyproject_data)
        explicit_packages = _extract_explicit_wheel_packages(pyproject_data)
        discovered_packages = _discover_existing_packages(self.project_root)
        dynamic_fields = _extract_project_dynamic_fields(pyproject_data)
        module_name = _infer_module_name(
            self.project_root,
            project_name,
            pyproject_data,
        )
        dependencies = _collect_python_dependencies(pyproject_data)
        intent_text = "\n".join(
            value
            for value in (context.target_outcome, context.desired_final_output, context.purpose)
            if value
        )
        profile = _detect_profile(intent_text, dependencies)
        pydantic_heavy = _is_pydantic_heavy(intent_text, dependencies)
        requires_python = _extract_requires_python(pyproject_data)
        python_version, version_source = _select_python_version(
            project_root=self.project_root,
            requires_python=requires_python,
        )
        package_dir = _package_dir_for_module(self.project_root, module_name)
        validation_commands = _build_validation_commands(
            module_name=module_name,
            package_dir=package_dir,
            pydantic_heavy=pydantic_heavy,
        )
        scaffold_targets = _scaffold_targets(self.project_root, module_name)
        missing_paths = tuple(path for path in scaffold_targets if not path.exists())
        notes: list[str] = []
        blocked_reasons: list[str] = []
        if pyproject_error is not None:
            blocked_reasons.append(pyproject_error)
        if "version" in dynamic_fields and not _supports_dynamic_version(pyproject_data):
            blocked_reasons.append(
                "The project declares a dynamic version, but initialize cannot safely "
                "normalize it without explicit build-backend version configuration. "
                "Add supported dynamic-version metadata or pin a static version before "
                "rerunning initialize."
            )
        if len(explicit_packages) > 1:
            blocked_reasons.append(
                "Initialize could not infer the package root because wheel-package "
                "metadata declares multiple package entries. Narrow the wheel package "
                "configuration to one authoritative package before rerunning initialize."
            )
        if (
            not explicit_packages
            and len(discovered_packages) > 1
            and module_name not in discovered_packages
        ):
            blocked_reasons.append(
                "Initialize could not infer the package root because the repo already "
                "contains multiple `src/*` packages. Add explicit wheel package "
                "metadata or narrow the repo structure before rerunning initialize."
            )
        if context.plan_revision is None:
            blocked_reasons.append(
                "No accepted plan revision is available in canonical state. "
                "Run `pydex plan draft` first."
            )
        if (
            version_source == ".python-version"
            and requires_python is not None
            and not _requires_python_allows_version(requires_python, python_version)
        ):
            blocked_reasons.append(
                "The pinned `.python-version` selects Python "
                f"{python_version}, but `requires-python` ({requires_python}) "
                "does not allow it. Update the pin or the project constraint before "
                "rerunning initialize."
            )
        if context.target_outcome is None and context.desired_final_output is None:
            blocked_reasons.append(
                "No accepted intent contract is available for initialization. "
                "Run `pydex plan draft` first."
            )
        uv_command_prefix = _resolve_uv_command_prefix(self.project_root)
        if uv_command_prefix is None:
            blocked_reasons.append(
                "uv is not installed locally. Install it or rerun apply with "
                "--allow-toolchain-install."
            )
        if missing_paths:
            notes.append(
                "Initialization will create or normalize the missing "
                "project-baseline files before running the harness."
            )
        if context.worktree_policy is not None:
            notes.append(f"Current plan worktree policy: {context.worktree_policy}.")
        return InitializeInspection(
            project_root=self.project_root,
            project_name=project_name,
            module_name=module_name,
            profile=profile,
            python_version=python_version,
            python_version_source=version_source,
            requires_python=requires_python,
            plan_revision=context.plan_revision,
            next_ready_work_id=context.next_ready_work_id,
            worktree_policy=context.worktree_policy,
            pydantic_heavy=pydantic_heavy,
            missing_paths=missing_paths,
            scaffold_targets=scaffold_targets,
            notes=tuple(notes),
            blocked_reasons=tuple(blocked_reasons),
            validation_commands=validation_commands,
            target_outcome=context.target_outcome,
            uv_command_prefix=uv_command_prefix,
        )

    def apply(
        self,
        context: InitializeContext,
        *,
        allow_toolchain_install: bool = False,
        validation_results_override: tuple[CommandExecution, ...] | None = None,
    ) -> InitializeExecution:
        """Apply initialization and validate the resulting harness."""

        inspection = self.inspect(context)
        created_files: list[Path] = []
        updated_files: list[Path] = []
        preserved_files: list[Path] = []
        notes = list(inspection.notes)
        blocked_reasons: list[str] = []
        toolchain_results: list[CommandExecution] = []

        if inspection.plan_revision is None or (
            context.target_outcome is None and context.desired_final_output is None
        ):
            blocked_reasons.extend(inspection.blocked_reasons)
            return InitializeExecution(
                inspection=inspection,
                created_files=tuple(),
                updated_files=tuple(),
                preserved_files=tuple(),
                toolchain_results=tuple(),
                validation_results=tuple(),
                notes=tuple(notes),
                blocked_reasons=tuple(blocked_reasons),
            )
        fatal_blockers = tuple(
            reason
            for reason in inspection.blocked_reasons
            if not reason.startswith("uv is not installed locally.")
        )
        if fatal_blockers:
            blocked_reasons.extend(fatal_blockers)
            return InitializeExecution(
                inspection=inspection,
                created_files=tuple(),
                updated_files=tuple(),
                preserved_files=tuple(),
                toolchain_results=tuple(),
                validation_results=tuple(),
                notes=tuple(notes),
                blocked_reasons=tuple(blocked_reasons),
            )
        if (
            not allow_toolchain_install
            and any(
                reason.startswith("uv is not installed locally.")
                for reason in inspection.blocked_reasons
            )
        ):
            blocked_reasons.append(
                "uv is not installed locally. Install it or rerun apply with "
                "--allow-toolchain-install."
            )
            return InitializeExecution(
                inspection=inspection,
                created_files=tuple(),
                updated_files=tuple(),
                preserved_files=tuple(),
                toolchain_results=tuple(),
                validation_results=tuple(),
                notes=tuple(notes),
                blocked_reasons=tuple(_dedupe_strings(blocked_reasons)),
            )

        uv_command_prefix = inspection.uv_command_prefix
        if allow_toolchain_install or uv_command_prefix is None:
            (
                prerequisite_results,
                prerequisite_blockers,
                uv_command_prefix,
            ) = _prepare_toolchain_prerequisites(
                project_root=self.project_root,
                inspection=inspection,
                allow_toolchain_install=allow_toolchain_install,
                uv_command_prefix=uv_command_prefix,
            )
            toolchain_results.extend(prerequisite_results)
            if prerequisite_blockers:
                blocked_reasons.extend(prerequisite_blockers)
                return InitializeExecution(
                    inspection=inspection,
                    created_files=tuple(),
                    updated_files=tuple(),
                    preserved_files=tuple(),
                    toolchain_results=tuple(toolchain_results),
                    validation_results=tuple(),
                    notes=tuple(notes),
                    blocked_reasons=tuple(_dedupe_strings(blocked_reasons)),
                )

        scaffold_result = _apply_scaffold(
            project_root=self.project_root,
            inspection=inspection,
        )
        pyproject_path = self.project_root / "pyproject.toml"
        created_files.extend(scaffold_result.created_files)
        updated_files.extend(scaffold_result.updated_files)
        preserved_files.extend(scaffold_result.preserved_files)
        notes.extend(scaffold_result.notes)

        apply_toolchain_results, toolchain_blockers = _bootstrap_toolchain(
            project_root=self.project_root,
            inspection=inspection,
            allow_toolchain_install=False,
            uv_command_prefix=uv_command_prefix,
            dependency_sync_requested=pyproject_path in {
                *created_files,
                *updated_files,
            },
        )
        toolchain_results.extend(apply_toolchain_results)
        if toolchain_blockers:
            blocked_reasons.extend(toolchain_blockers)
            return InitializeExecution(
                inspection=inspection,
                created_files=tuple(created_files),
                updated_files=tuple(updated_files),
                preserved_files=tuple(preserved_files),
                toolchain_results=tuple(toolchain_results),
                validation_results=tuple(),
                notes=tuple(notes),
                blocked_reasons=tuple(blocked_reasons),
            )

        if uv_command_prefix is None:
            return InitializeExecution(
                inspection=inspection,
                created_files=tuple(created_files),
                updated_files=tuple(updated_files),
                preserved_files=tuple(preserved_files),
                toolchain_results=tuple(toolchain_results),
                validation_results=tuple(),
                notes=tuple(notes),
                blocked_reasons=("uv is not installed locally.",),
            )

        if _can_reuse_validation_results(
            validation_results_override,
            validation_commands=inspection.validation_commands,
            uv_command_prefix=uv_command_prefix,
            created_files=created_files,
            updated_files=updated_files,
            toolchain_results=toolchain_results,
        ):
            validation_results = validation_results_override or tuple()
            notes.append("Reused matching initialize validation evidence.")
        else:
            validation_results = tuple(
                _run_command(
                    self.project_root,
                    _materialize_uv_command(command, uv_command_prefix),
                )
                for command in inspection.validation_commands
            )
        failed_validation = [result for result in validation_results if result.returncode != 0]
        if failed_validation:
            blocked_reasons.append(
                "Post-init harness validation failed. Fix the local baseline "
                "before development starts."
            )
            notes.append(
                "Initialization stops on the first failed harness round "
                "instead of handing a broken repo to development."
            )

        return InitializeExecution(
            inspection=inspection,
            created_files=tuple(created_files),
            updated_files=tuple(updated_files),
            preserved_files=tuple(preserved_files),
            toolchain_results=tuple(toolchain_results),
            validation_results=validation_results,
            notes=tuple(notes),
            blocked_reasons=tuple(blocked_reasons),
        )


@dataclass(frozen=True)
class _ScaffoldResult:
    created_files: tuple[Path, ...]
    updated_files: tuple[Path, ...]
    preserved_files: tuple[Path, ...]
    notes: tuple[str, ...]


def _apply_scaffold(*, project_root: Path, inspection: InitializeInspection) -> _ScaffoldResult:
    created_files: list[Path] = []
    updated_files: list[Path] = []
    preserved_files: list[Path] = []
    notes: list[str] = []

    python_version = inspection.python_version
    module_name = inspection.module_name
    package_dir = _package_dir_for_module(project_root, module_name)
    pydantic_heavy = inspection.pydantic_heavy
    pyproject_path = project_root / "pyproject.toml"
    pyproject_exists = pyproject_path.exists()
    pyplexity_preset = "brownfield" if pyproject_exists else "balanced"

    if _ensure_text_file(project_root / ".python-version", python_version + "\n"):
        created_files.append(project_root / ".python-version")
    else:
        preserved_files.append(project_root / ".python-version")

    if _ensure_text_file(
        pyproject_path,
        _build_pyproject(
            project_name=inspection.project_name,
            package_dir=package_dir,
            python_version=python_version,
            pydantic_heavy=pydantic_heavy,
            pyplexity_preset=pyplexity_preset,
        ),
    ):
        created_files.append(pyproject_path)
    else:
        changed = False
        if _ensure_build_system_block(pyproject_path):
            changed = True
        if _ensure_project_metadata(
            pyproject_path,
            project_name=inspection.project_name,
            python_version=python_version,
        ):
            changed = True
        if _ensure_dependency_group_packages(
            pyproject_path,
            _required_dev_packages(pydantic_heavy),
        ):
            changed = True
        if _append_block_if_missing(
            pyproject_path,
            "[tool.hatch.build.targets.wheel]",
            _wheel_packages_block(package_dir),
        ):
            changed = True
        if _append_block_if_missing(
            pyproject_path,
            "[tool.ruff]",
            _ruff_block(python_version, package_dir),
        ):
            changed = True
        if _append_block_if_missing(
            pyproject_path,
            "[tool.pyright]",
            _pyright_block(python_version, package_dir),
        ):
            changed = True
        if _append_block_if_missing(
            pyproject_path,
            "[tool.pytest.ini_options]",
            _pytest_block(package_dir),
        ):
            changed = True
        if _ensure_pyplexity_config(pyproject_path, pyplexity_preset):
            changed = True
        if _ensure_pytest_coverage_addopts(pyproject_path, package_dir):
            changed = True
        if pydantic_heavy and _append_block_if_missing(
            pyproject_path,
            "[tool.mypy]",
            _mypy_block(python_version),
        ):
            changed = True
        if changed:
            updated_files.append(pyproject_path)
        else:
            preserved_files.append(pyproject_path)

    readme_path = project_root / "README.md"
    if _ensure_text_file(
        readme_path,
        _build_readme(
            project_name=inspection.project_name,
            package_dir=package_dir,
            target_outcome=inspection.target_outcome or inspection.project_name or "the project",
        ),
    ):
        created_files.append(readme_path)
    else:
        preserved_files.append(readme_path)

    agents_path = project_root / "AGENTS.md"
    if _ensure_text_file(agents_path, _build_agents_md(pydantic_heavy)):
        created_files.append(agents_path)
    else:
        preserved_files.append(agents_path)

    gitignore_path = project_root / ".gitignore"
    if _append_lines_if_missing(
        gitignore_path,
        [
            ".venv/",
            ".codex/",
            ".codex-memory/",
            "__pycache__/",
            ".pytest_cache/",
            ".cache/",
            ".ruff_cache/",
            ".mypy_cache/",
            ".pyrightcache/",
            ".coverage",
            "htmlcov/",
            ".pydex/",
        ],
    ):
        updated_files.append(gitignore_path)
    elif gitignore_path.exists():
        preserved_files.append(gitignore_path)

    package_init_path = project_root / package_dir / "__init__.py"
    if _ensure_text_file(package_init_path, '"""Project package."""\n'):
        created_files.append(package_init_path)
    else:
        preserved_files.append(package_init_path)

    logging_module_path = project_root / package_dir / "logging_config.py"
    if _ensure_text_file(logging_module_path, _build_project_logging_config()):
        created_files.append(logging_module_path)
    else:
        preserved_files.append(logging_module_path)

    logging_path = project_root / "config" / "logging.yaml"
    if _ensure_text_file(logging_path, _build_logging_yaml(module_name)):
        created_files.append(logging_path)
    else:
        preserved_files.append(logging_path)

    operator_config_path = project_root / "config" / "pydex.yaml"
    if _ensure_text_file(operator_config_path, _build_operator_config()):
        created_files.append(operator_config_path)
        notes.append("Created `config/pydex.yaml` with explicit project-scope defaults.")
    elif _normalize_operator_config(operator_config_path):
        updated_files.append(operator_config_path)
        notes.append("Normalized `config/pydex.yaml` to the current operator contract.")
    elif operator_config_path.exists():
        preserved_files.append(operator_config_path)

    smoke_test_path = project_root / "tests" / "test_smoke.py"
    if _ensure_text_file(smoke_test_path, _build_smoke_test(module_name)):
        created_files.append(smoke_test_path)
    elif _normalize_generated_smoke_test(smoke_test_path, module_name):
        updated_files.append(smoke_test_path)
    else:
        preserved_files.append(smoke_test_path)

    return _ScaffoldResult(
        created_files=tuple(_dedupe_paths(created_files)),
        updated_files=tuple(_dedupe_paths(updated_files)),
        preserved_files=tuple(_dedupe_paths(preserved_files)),
        notes=tuple(notes),
    )


def _bootstrap_toolchain(
    *,
    project_root: Path,
    inspection: InitializeInspection,
    allow_toolchain_install: bool,
    uv_command_prefix: tuple[str, ...] | None,
    dependency_sync_requested: bool = True,
) -> tuple[tuple[CommandExecution, ...], tuple[str, ...]]:
    results: list[CommandExecution] = []
    blocked_reasons: list[str] = []
    should_sync_dependencies = dependency_sync_requested
    if uv_command_prefix is None and allow_toolchain_install:
        install_result, uv_command_prefix, uv_blockers = _install_uv_in_active_environment(
            project_root,
        )
        if install_result is not None:
            results.append(install_result)
        blocked_reasons.extend(uv_blockers)

    if uv_command_prefix is None:
        blocked_reasons.append(
            "uv is not installed locally. Install it first or rerun with --allow-toolchain-install."
        )
        return tuple(results), tuple(_dedupe_strings(blocked_reasons))

    if allow_toolchain_install:
        install_python = InitializeCommand(
            name="install_python",
            argv=(*uv_command_prefix, "python", "install", inspection.python_version),
            display=f"uv python install {inspection.python_version}",
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        )
        install_python_result = _run_command(project_root, install_python)
        results.append(install_python_result)
        if install_python_result.returncode != 0:
            blocked_reasons.append(
                f"Unable to prepare Python {inspection.python_version} through uv."
            )
            return tuple(results), tuple(_dedupe_strings(blocked_reasons))

    existing_venv = project_root / ".venv"
    venv_command = InitializeCommand(
        name="create_venv",
        argv=(*uv_command_prefix, "venv", "--python", inspection.python_version, ".venv"),
        display=f"uv venv --python {inspection.python_version} .venv",
        timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
    )
    if existing_venv.exists():
        if not _is_valid_local_venv(existing_venv):
            blocked_reasons.append(
                "The repo-local `.venv` exists but is not a valid virtual environment. "
                "Remove or repair it before rerunning initialize."
            )
            return tuple(results), tuple(_dedupe_strings(blocked_reasons))
        if _local_venv_version(existing_venv) == inspection.python_version:
            results.append(
                CommandExecution(
                    name=venv_command.name,
                    argv=venv_command.argv,
                    display=venv_command.display,
                    returncode=0,
                    stdout="Reusing existing repo-local `.venv`.\n",
                    stderr="",
                )
            )
        else:
            if _active_interpreter_is_project_venv(project_root):
                blocked_reasons.append(
                    "The active PyDex interpreter is running from this repo's `.venv`, "
                    f"but initialize selected Python {inspection.python_version} and the "
                    "existing `.venv` uses a different version. Recreate `.venv` with the "
                    "selected Python version, reinstall PyDex there, then rerun initialize; "
                    "PyDex will not clear the environment currently running it."
                )
                return tuple(results), tuple(_dedupe_strings(blocked_reasons))
            recreate_command = InitializeCommand(
                name="create_venv",
                argv=(
                    *uv_command_prefix,
                    "venv",
                    "--clear",
                    "--python",
                    inspection.python_version,
                    ".venv",
                ),
                display=f"uv venv --clear --python {inspection.python_version} .venv",
                timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
            )
            venv_result = _run_command(project_root, recreate_command)
            results.append(venv_result)
            if venv_result.returncode != 0:
                blocked_reasons.append("uv could not recreate the repo-local `.venv`.")
                return tuple(results), tuple(_dedupe_strings(blocked_reasons))
            should_sync_dependencies = True
    else:
        venv_result = _run_command(project_root, venv_command)
        results.append(venv_result)
        if venv_result.returncode != 0:
            blocked_reasons.append("uv could not create the repo-local `.venv`.")
            return tuple(results), tuple(_dedupe_strings(blocked_reasons))
        should_sync_dependencies = True

    if (project_root / "pyproject.toml").exists() and should_sync_dependencies:
        dependency_conflicts = _operator_dependency_conflicts(project_root)
        if dependency_conflicts:
            blocked_reasons.append(
                "The project dependency constraints conflict with PyDex's operator "
                "runtime in the shared `.venv`: "
                + "; ".join(dependency_conflicts)
                + ". Loosen those constraints or run PyDex from a separate operator "
                "environment before syncing project dependencies."
            )
            return tuple(results), tuple(_dedupe_strings(blocked_reasons))
        sync_args = _sync_arguments(project_root)
        sync_command = InitializeCommand(
            name="sync_dependencies",
            argv=(*uv_command_prefix, *sync_args),
            display="uv " + " ".join(sync_args),
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        )
        sync_result = _run_command(project_root, sync_command)
        results.append(sync_result)
        if sync_result.returncode != 0:
            blocked_reasons.append("uv sync failed for the initialized project.")

    return tuple(results), tuple(_dedupe_strings(blocked_reasons))


def _can_reuse_validation_results(
    validation_results_override: tuple[CommandExecution, ...] | None,
    *,
    validation_commands: tuple[InitializeCommand, ...],
    uv_command_prefix: tuple[str, ...],
    created_files: list[Path],
    updated_files: list[Path],
    toolchain_results: list[CommandExecution],
) -> bool:
    """Return whether initialization side effects left prior validation evidence valid."""

    if validation_results_override is None or created_files or updated_files:
        return False
    if not all(_toolchain_result_is_existing_venv_reuse(result) for result in toolchain_results):
        return False
    if len(validation_results_override) != len(validation_commands):
        return False
    return all(
        _matches_validation_command(result, command, uv_command_prefix)
        for result, command in zip(
            validation_results_override,
            validation_commands,
            strict=True,
        )
    )


def _matches_validation_command(
    result: CommandExecution,
    command: InitializeCommand,
    uv_command_prefix: tuple[str, ...],
) -> bool:
    """Return whether a reused result exactly matches the current validation command."""

    materialized = _materialize_uv_command(command, uv_command_prefix)
    return (
        result.returncode == 0
        and result.name == materialized.name
        and result.display == materialized.display
        and result.argv == materialized.argv
    )


def _toolchain_result_is_existing_venv_reuse(result: CommandExecution) -> bool:
    """Return whether a toolchain result only observed an already-valid venv."""

    return (
        result.name == "create_venv"
        and result.returncode == 0
        and "Reusing existing repo-local `.venv`." in result.stdout
    )


def _run_command(project_root: Path, command: InitializeCommand) -> CommandExecution:
    environment = _command_environment(project_root, command)
    started_at = time.monotonic()
    try:
        completed = subprocess.run(
            command.argv,
            cwd=command.cwd or project_root,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            env=environment,
            timeout=command.timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=-9,
            stdout=_command_output_text(exc.stdout),
            stderr=f"Timed out after {command.timeout_seconds} seconds.",
            duration_seconds=time.monotonic() - started_at,
        )
    except OSError as exc:
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=-127,
            stdout="",
            stderr=f"Could not start initialize command `{command.display}`: {exc}",
            duration_seconds=time.monotonic() - started_at,
        )
    return CommandExecution(
        name=command.name,
        argv=command.argv,
        display=command.display,
        returncode=completed.returncode,
        stdout=completed.stdout[-4000:],
        stderr=completed.stderr[-4000:],
        duration_seconds=time.monotonic() - started_at,
    )


def _command_output_text(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")[-4000:]
    return value[-4000:]


def _command_environment(project_root: Path, command: InitializeCommand) -> dict[str, str]:
    if command.name == "install_uv":
        return isolated_toolchain_environment()
    environment = os.environ.copy()
    if command.name != "tests" or not any(
        argument.startswith("--cov") for argument in command.argv
    ):
        return environment
    coverage_root = project_root / ".pytest_cache" / "coverage"
    coverage_root.mkdir(parents=True, exist_ok=True)
    environment["COVERAGE_FILE"] = str((coverage_root / f"initialize-{uuid4().hex}").resolve())
    return environment


def _load_pyproject_data(pyproject_path: Path) -> tuple[dict[str, object], str | None]:
    if not pyproject_path.exists() or tomllib is None:
        return {}, None
    try:
        with pyproject_path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError:
        return {}, (
            "`pyproject.toml` is malformed. Fix the TOML before running initialize apply."
        )
    return cast(dict[str, object], data), None


def _infer_project_name(project_root: Path, pyproject_data: dict[str, object]) -> str:
    project = cast(dict[str, Any] | None, pyproject_data.get("project"))
    if project is not None:
        name = project.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return project_root.name or "project"


def _infer_module_name(
    project_root: Path,
    project_name: str,
    pyproject_data: dict[str, object],
) -> str:
    explicit_packages = _extract_explicit_wheel_packages(pyproject_data)
    if len(explicit_packages) == 1:
        return explicit_packages[0]

    discovered_packages = _discover_existing_packages(project_root)
    preferred = _sanitize_module_name(project_name)
    if preferred in discovered_packages:
        return preferred
    if len(discovered_packages) == 1:
        return discovered_packages[0]
    return preferred


def _sanitize_module_name(name: str) -> str:
    sanitized = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip().lower()).strip("_")
    if not sanitized:
        sanitized = "app"
    if sanitized[0].isdigit():
        sanitized = f"app_{sanitized}"
    return sanitized


def _collect_python_dependencies(pyproject_data: dict[str, object]) -> tuple[str, ...]:
    dependencies: list[str] = []
    project = cast(dict[str, Any] | None, pyproject_data.get("project"))
    if project is not None:
        project_dependencies = cast(list[object] | None, project.get("dependencies"))
        if project_dependencies is not None:
            dependencies.extend(
                dep for dep in project_dependencies if isinstance(dep, str)
            )
        optional_dependencies = cast(
            dict[str, Any] | None,
            project.get("optional-dependencies"),
        )
        if optional_dependencies is not None:
            for values in optional_dependencies.values():
                value_list = cast(list[object] | None, values)
                if value_list is not None:
                    dependencies.extend(dep for dep in value_list if isinstance(dep, str))
    dependency_groups = cast(dict[str, Any] | None, pyproject_data.get("dependency-groups"))
    if dependency_groups is not None:
        for values in dependency_groups.values():
            value_list = cast(list[object] | None, values)
            if value_list is not None:
                dependencies.extend(dep for dep in value_list if isinstance(dep, str))
    return tuple(dependencies)


def _extract_explicit_wheel_packages(pyproject_data: dict[str, object]) -> tuple[str, ...]:
    tool_section = cast(dict[str, Any] | None, pyproject_data.get("tool"))
    if tool_section is None:
        return ()
    hatch_section = cast(dict[str, Any] | None, tool_section.get("hatch"))
    if hatch_section is None:
        return ()
    build_section = cast(dict[str, Any] | None, hatch_section.get("build"))
    if build_section is None:
        return ()
    targets_section = cast(dict[str, Any] | None, build_section.get("targets"))
    if targets_section is None:
        return ()
    wheel_section = cast(dict[str, Any] | None, targets_section.get("wheel"))
    if wheel_section is None:
        return ()
    packages = cast(list[object] | None, wheel_section.get("packages"))
    if packages is None:
        return ()
    resolved: list[str] = []
    for value in packages:
        if not isinstance(value, str):
            continue
        package_path = Path(value.replace("\\", "/"))
        if package_path.name:
            resolved.append(package_path.name)
    return tuple(_dedupe_strings(resolved))


def _discover_src_packages(project_root: Path) -> tuple[str, ...]:
    src_root = project_root / "src"
    if not src_root.is_dir():
        return ()
    package_names = [
        candidate.parent.name
        for candidate in src_root.glob("*/__init__.py")
        if candidate.parent.is_dir()
    ]
    return tuple(_dedupe_strings(sorted(package_names)))


def _discover_flat_packages(project_root: Path) -> tuple[str, ...]:
    excluded = {"config", "docs", "scripts", "sql", "src", "tests"}
    package_names = [
        candidate.parent.name
        for candidate in project_root.glob("*/__init__.py")
        if candidate.parent.is_dir()
        and not candidate.parent.name.startswith(".")
        and candidate.parent.name not in excluded
    ]
    return tuple(_dedupe_strings(sorted(package_names)))


def _discover_existing_packages(project_root: Path) -> tuple[str, ...]:
    return tuple(
        _dedupe_strings(
            [
                *_discover_src_packages(project_root),
                *_discover_flat_packages(project_root),
            ]
        )
    )


def _detect_profile(intent_text: str, dependencies: tuple[str, ...]) -> InitializeProfile:
    lowered_intent = intent_text.lower()
    tokens = set(
        re.findall(
            r"[a-z0-9_]+",
            "\n".join(
                [intent_text.lower(), *[dependency.lower() for dependency in dependencies]]
            ),
        )
    )
    if (
        "cli-first" in lowered_intent
        or {"cli", "command", "operator"} & tokens
        or any("typer" in dependency.lower() for dependency in dependencies)
    ):
        return "cli"
    if "fastapi" in tokens or any("fastapi" in dependency.lower() for dependency in dependencies):
        return "api"
    if {"api", "endpoint", "rest", "router", "http"} & tokens:
        return "api"
    if {"sql", "pipeline", "warehouse", "query", "etl"} & tokens:
        return "data"
    if {"torch", "lightning", "neural", "trainer", "model"} & tokens:
        return "ml"
    return "cli"


def _is_pydantic_heavy(intent_text: str, dependencies: tuple[str, ...]) -> bool:
    intent_tokens = set(re.findall(r"[a-z0-9_]+", intent_text.lower()))
    dependency_hits = sum(
        1
        for dependency in dependencies
        if "pydantic" in dependency.lower()
    )
    return (
        "pydantic" in intent_tokens
        or "basemodel" in intent_tokens
        or dependency_hits > 1
    )


def _extract_requires_python(pyproject_data: dict[str, object]) -> str | None:
    project = cast(dict[str, Any] | None, pyproject_data.get("project"))
    if project is None:
        return None
    requires_python = project.get("requires-python")
    return requires_python if isinstance(requires_python, str) else None


def _select_python_version(*, project_root: Path, requires_python: str | None) -> tuple[str, str]:
    version_file = project_root / ".python-version"
    if version_file.exists():
        value = version_file.read_text(encoding="utf-8").strip()
        if value:
            return _extract_first_python_version(value) or value, ".python-version"

    candidate_versions = _preferred_python_versions()
    if requires_python:
        for candidate in candidate_versions:
            if _requires_python_allows_version(requires_python, candidate):
                source = "preferred Python baseline"
                if candidate != candidate_versions[0]:
                    source = f"requires-python constrained preferred baseline ({requires_python})"
                return candidate, source
        bounded_version = _fallback_python_version(requires_python)
        if bounded_version is not None:
            return (
                bounded_version,
                f"requires-python constrained preferred baseline ({requires_python})",
            )

    return candidate_versions[0], "preferred Python baseline"


def _preferred_python_versions() -> list[str]:
    candidates = ["3.14", f"{sys.version_info.major}.{sys.version_info.minor}", "3.13", "3.12"]
    ordered: list[str] = []
    for candidate in candidates:
        if candidate not in ordered:
            ordered.append(candidate)
    return ordered


def _parse_version_constraint(value: str) -> tuple[str | None, str | None]:
    """Parse a simple leading comparison constraint for compatibility helpers."""

    match = re.fullmatch(r"\s*(<=|>=|==|!=|<|>)\s*(\d+\.\d+)\s*", value)
    if match is None:
        return None, None
    operator, version = match.groups()
    return operator, version


def _extract_first_python_version(value: str) -> str | None:
    """Extract the first `major.minor` Python version token from free-form text."""

    match = re.search(r"(?<!\d)(\d+\.\d+)(?!\d)", value)
    if match is None:
        return None
    return match.group(1)


def _requires_python_allows_version(requires_python: str, version: str) -> bool:
    try:
        return Version(version) in SpecifierSet(requires_python)
    except (InvalidSpecifier, InvalidVersion):
        return False


def _prepare_toolchain_prerequisites(
    *,
    project_root: Path,
    inspection: InitializeInspection,
    allow_toolchain_install: bool,
    uv_command_prefix: tuple[str, ...] | None,
) -> tuple[tuple[CommandExecution, ...], tuple[str, ...], tuple[str, ...] | None]:
    """Prepare uv and the requested Python version before scaffold mutation."""

    results: list[CommandExecution] = []
    blocked_reasons: list[str] = []
    resolved_uv = uv_command_prefix
    if resolved_uv is None and allow_toolchain_install:
        install_result, resolved_uv, uv_blockers = _install_uv_in_active_environment(
            project_root,
        )
        if install_result is not None:
            results.append(install_result)
        blocked_reasons.extend(uv_blockers)

    if resolved_uv is None:
        blocked_reasons.append(
            "uv is not installed locally. Install it first or rerun with --allow-toolchain-install."
        )
        return tuple(results), tuple(_dedupe_strings(blocked_reasons)), None

    if allow_toolchain_install:
        install_python = InitializeCommand(
            name="install_python",
            argv=(*resolved_uv, "python", "install", inspection.python_version),
            display=f"uv python install {inspection.python_version}",
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        )
        install_python_result = _run_command(project_root, install_python)
        results.append(install_python_result)
        if install_python_result.returncode != 0:
            blocked_reasons.append(
                f"Unable to prepare Python {inspection.python_version} through uv."
            )

    return tuple(results), tuple(_dedupe_strings(blocked_reasons)), resolved_uv


def _fallback_python_version(requires_python: str) -> str | None:
    _, anchored_version = _parse_version_constraint(requires_python)
    anchor = anchored_version or _extract_first_python_version(requires_python)
    candidates: list[str] = []
    for major in range(3, 5):
        for minor in range(20, 7, -1):
            candidate = f"{major}.{minor}"
            if candidate not in candidates:
                candidates.append(candidate)
    if anchor is not None:
        anchor_major = anchor.split(".", maxsplit=1)[0]
        preferred = [
            candidate
            for candidate in candidates
            if candidate.split(".", maxsplit=1)[0] == anchor_major
        ]
        fallback = [
            candidate
            for candidate in candidates
            if candidate.split(".", maxsplit=1)[0] != anchor_major
        ]
        candidates = [*preferred, *fallback]
    for candidate in candidates:
        if _requires_python_allows_version(requires_python, candidate):
            return candidate
    return None


def _build_validation_commands(
    *,
    module_name: str,
    package_dir: Path,
    pydantic_heavy: bool,
) -> tuple[InitializeCommand, ...]:
    coverage_target = _coverage_target(package_dir)
    commands = [
        InitializeCommand(
            name="tests",
            argv=(
                "uv",
                "run",
                "pytest",
                f"--cov={coverage_target}",
                "--cov-report=term-missing",
                "--cov-fail-under=95",
            ),
            display=(
                f"uv run pytest --cov={coverage_target} "
                "--cov-report=term-missing --cov-fail-under=95"
            ),
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        ),
        InitializeCommand(
            name="lint",
            argv=("uv", "run", "ruff", "check", "."),
            display="uv run ruff check .",
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        ),
        InitializeCommand(
            name="typecheck",
            argv=("uv", "run", "pyright"),
            display="uv run pyright",
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        ),
        InitializeCommand(
            name="dependency_audit",
            argv=("uv", "run", "pip-audit", "."),
            display="uv run pip-audit .",
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        ),
        InitializeCommand(
            name="quality_gate",
            argv=(
                "uv",
                "run",
                "pyplexity",
                "check",
                "--format",
                "text",
                "--json-out",
                _PYPLEXITY_ARTIFACT_PATH,
            ),
            display=_PYPLEXITY_VALIDATION_DISPLAY,
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        ),
    ]
    if pydantic_heavy:
        commands.append(
            InitializeCommand(
                name="mypy",
                argv=("uv", "run", "mypy", package_dir.as_posix()),
                display=f"uv run mypy {package_dir.as_posix()}",
                timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
            )
        )
    commands.append(
        InitializeCommand(
            name="package_import",
            argv=("uv", "run", "python", "-c", f"import {module_name}"),
            display=f'uv run python -c "import {module_name}"',
            timeout_seconds=VALIDATION_COMMAND_TIMEOUT_SECONDS,
        )
    )
    return tuple(commands)


def _scaffold_targets(project_root: Path, module_name: str) -> tuple[Path, ...]:
    package_dir = _package_dir_for_module(project_root, module_name)
    return (
        project_root / ".python-version",
        project_root / "pyproject.toml",
        project_root / "README.md",
        project_root / "AGENTS.md",
        project_root / ".gitignore",
        project_root / "config" / "logging.yaml",
        project_root / "config" / "pydex.yaml",
        project_root / package_dir / "__init__.py",
        project_root / package_dir / "logging_config.py",
        project_root / "tests" / "test_smoke.py",
    )


def _package_dir_for_module(project_root: Path, module_name: str) -> Path:
    src_package_dir = project_root / "src" / module_name
    if src_package_dir.joinpath("__init__.py").exists():
        return Path("src") / module_name
    flat_package_dir = project_root / module_name
    if flat_package_dir.joinpath("__init__.py").exists():
        return Path(module_name)
    return Path("src") / module_name


def _install_uv_in_active_environment(
    project_root: Path,
) -> tuple[CommandExecution | None, tuple[str, ...] | None, list[str]]:
    """Install uv into the active venv for initialize's optional toolchain prep."""

    if not is_active_virtual_environment():
        return None, None, [UV_VENV_REQUIRED_MESSAGE]
    install_uv = InitializeCommand(
        name="install_uv",
        argv=uv_install_command(),
        display=UV_INSTALL_DISPLAY,
        timeout_seconds=UV_INSTALL_TIMEOUT_SECONDS,
        cwd=Path(sys.executable).resolve().parent,
    )
    install_result = _run_command(project_root, install_uv)
    resolved_uv = _resolve_uv_command_prefix(project_root)
    if install_result.returncode == 0 and resolved_uv is not None:
        return install_result, resolved_uv, []
    return install_result, resolved_uv, ["Unable to install uv automatically."]


def _resolve_uv_command_prefix(project_root: Path | None = None) -> tuple[str, ...] | None:
    return _shared_resolve_uv_command_prefix(untrusted_root=project_root)


def _sync_arguments(project_root: Path) -> tuple[str, ...]:
    """Build `uv sync` arguments while preserving the active PyDex operator venv."""

    args = ["sync"]
    if _should_skip_project_install_on_sync(project_root):
        args.append("--no-install-project")
    if _active_interpreter_is_project_venv(project_root):
        args.append("--inexact")
    return tuple(args)


def _active_interpreter_is_project_venv(project_root: Path) -> bool:
    project_venv = project_root / ".venv"
    active_paths = (Path(sys.executable), Path(sys.prefix))
    return any(_path_is_within(active_path, project_venv) for active_path in active_paths)


def _path_is_within(path: Path, root: Path) -> bool:
    """Return whether ``path`` is under ``root`` without losing venv symlink identity."""

    raw_path = path.absolute()
    raw_root = root.absolute()
    try:
        raw_path.relative_to(raw_root)
    except ValueError:
        pass
    else:
        return True
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _operator_dependency_conflicts(project_root: Path) -> tuple[str, ...]:
    if not _active_interpreter_is_project_venv(project_root):
        return ()
    pyproject_data, pyproject_error = _load_pyproject_data(project_root / "pyproject.toml")
    if pyproject_error is not None:
        return ()
    conflicts: list[str] = []
    for dependency in _collect_python_dependencies(pyproject_data):
        try:
            requirement = Requirement(dependency)
        except InvalidRequirement:
            continue
        package_name = canonicalize_name(requirement.name)
        minimum = _OPERATOR_DEPENDENCY_FLOORS.get(package_name)
        if minimum is None:
            continue
        if _requirement_conflicts_with_floor(requirement, minimum):
            conflicts.append(
                f"{requirement.name}{requirement.specifier} conflicts with >={minimum}"
            )
    return tuple(conflicts)


def _requirement_conflicts_with_floor(requirement: Requirement, minimum: Version) -> bool:
    for specifier in requirement.specifier:
        operator = specifier.operator
        version_text = specifier.version
        if version_text.endswith(".*"):
            if operator == "==" and minimum not in SpecifierSet(str(specifier)):
                return True
            continue
        try:
            version = Version(version_text)
        except InvalidVersion:
            continue
        if operator == "<" and version <= minimum:
            return True
        if operator == "<=" and version < minimum:
            return True
        if operator == "==" and version < minimum:
            return True
        if operator == "~=" and minimum not in SpecifierSet(str(specifier)):
            return True
    return False


def _should_skip_project_install_on_sync(project_root: Path) -> bool:
    runtime_package_root = package_root().resolve()
    resolved_project_root = project_root.resolve()
    try:
        runtime_package_root.relative_to((resolved_project_root / ".venv").resolve())
    except ValueError:
        pass
    else:
        return False
    try:
        runtime_package_root.relative_to(resolved_project_root)
    except ValueError:
        return False
    return True


def _materialize_uv_command(
    command: InitializeCommand,
    uv_command_prefix: tuple[str, ...],
) -> InitializeCommand:
    if not command.argv or command.argv[0] != "uv":
        return command
    return InitializeCommand(
        name=command.name,
        argv=(*uv_command_prefix, *command.argv[1:]),
        display=command.display,
        timeout_seconds=command.timeout_seconds,
        cwd=command.cwd,
    )


def _is_valid_local_venv(venv_path: Path) -> bool:
    if not venv_path.is_dir():
        return False
    if not (venv_path / "pyvenv.cfg").exists():
        return False
    python_candidates = (
        venv_path / "Scripts" / "python.exe",
        venv_path / "bin" / "python",
        venv_path / "bin" / "python3",
    )
    return any(candidate.exists() for candidate in python_candidates)


def _local_venv_version(venv_path: Path) -> str | None:
    pyvenv_path = venv_path / "pyvenv.cfg"
    if not pyvenv_path.exists():
        return None
    match = re.search(
        r"(?m)^version(?:_info)?\s*=\s*(3\.\d{1,2})(?:\.\d+)?",
        pyvenv_path.read_text(encoding="utf-8"),
    )
    return match.group(1) if match else None


def _ensure_text_file(path: Path, content: str) -> bool:
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def _append_lines_if_missing(path: Path, lines: list[str]) -> bool:
    existing = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    existing_set = set(existing)
    additions = [line for line in lines if line not in existing_set]
    if not additions:
        return False
    content = existing + additions
    path.write_text("\n".join(content).rstrip() + "\n", encoding="utf-8")
    return True


def _append_block_if_missing(path: Path, marker: str, block: str) -> bool:
    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8")
    if marker in content:
        return False
    if not content.endswith("\n"):
        content += "\n"
    path.write_text(content + "\n" + block.strip() + "\n", encoding="utf-8")
    return True


def _ensure_pyplexity_config(path: Path, preset: str) -> bool:
    """Ensure PyPlexity's parent and gate tables both exist in a pyproject file."""

    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8")
    changed = False
    if not _has_toml_section(content, "tool.pyplexity"):
        content = _insert_or_append_toml_block(
            content,
            _pyplexity_parent_block(preset),
            before_header="tool.pyplexity.gate",
        )
        changed = True
    if not _has_toml_section(content, "tool.pyplexity.gate"):
        content = _append_toml_block(content, _pyplexity_gate_block())
        changed = True
    if changed:
        path.write_text(content, encoding="utf-8")
    return changed


def _has_toml_section(content: str, header: str) -> bool:
    return re.search(rf"(?m)^\[{re.escape(header)}\]\s*$", content) is not None


def _append_toml_block(content: str, block: str) -> str:
    return content.rstrip() + "\n\n" + block.strip() + "\n"


def _insert_or_append_toml_block(content: str, block: str, *, before_header: str) -> str:
    marker = re.search(rf"(?m)^\[{re.escape(before_header)}\]\s*$", content)
    if marker is None:
        return _append_toml_block(content, block)
    prefix = content[: marker.start()].rstrip()
    suffix = content[marker.start() :].lstrip("\r\n")
    return prefix + "\n\n" + block.strip() + "\n\n" + suffix


def _find_toml_section_bounds(content: str, header: str) -> tuple[int, int] | None:
    header_match = re.search(rf"(?m)^\[{re.escape(header)}\]\s*$", content)
    if not header_match:
        return None
    section_start = header_match.end()
    next_section = re.search(r"(?m)^\[.*\]\s*$", content[section_start:])
    section_end = section_start + next_section.start() if next_section else len(content)
    return section_start, section_end


def _ensure_dependency_group_packages(path: Path, packages: list[str]) -> bool:
    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8")
    section_bounds = _find_toml_section_bounds(content, "dependency-groups")
    if not section_bounds:
        addition_block = "[dependency-groups]\n" + "dev = [\n" + "".join(
            f"  {package},\n" for package in packages
        ) + "]\n"
        updated = content.rstrip() + "\n\n" + addition_block
        path.write_text(updated, encoding="utf-8")
        return True
    section_start, section_end = section_bounds
    section = content[section_start:section_end]
    inline_match = re.search(r'(?m)^dev\s*=\s*\[(?P<body>[^\n]*)\]\s*$', section)
    if inline_match:
        existing_packages = _quoted_toml_string_values(inline_match.group("body"))
        additions = [
            package
            for package in packages
            if _strip_toml_quotes(package) not in existing_packages
        ]
        if not additions:
            return False
        preserved_literals = re.findall(r"""(?:"[^"]*"|'[^']*')""", inline_match.group("body"))
        updated_packages = ", ".join([*preserved_literals, *additions])
        updated_section = (
            section[: inline_match.start()]
            + f"dev = [{updated_packages}]\n"
            + section[inline_match.end() :]
        )
        updated = content[:section_start] + updated_section + content[section_end:]
        path.write_text(updated, encoding="utf-8")
        return True

    match = re.search(r"(?ms)^dev\s*=\s*\[(?P<body>.*?)^\]\s*$", section)
    if not match:
        addition_block = "dev = [\n" + "".join(
            f"  {package},\n" for package in packages
        ) + "]\n"
        separator = "\n" if section and not section.endswith("\n") else ""
        updated = content[:section_end] + separator + addition_block + content[section_end:]
        path.write_text(updated, encoding="utf-8")
        return True

    body = match.group("body")
    existing_packages = _quoted_toml_string_values(body)
    additions = [
        package
        for package in packages
        if _strip_toml_quotes(package) not in existing_packages
    ]
    if not additions:
        return False

    insert_at = section_start + match.end() - 1
    existing_indent_match = re.search(r"(?m)^(\s*)\"", body)
    indent = existing_indent_match.group(1) if existing_indent_match else "  "
    addition_text = "".join(f"{indent}{package},\n" for package in additions)
    updated = content[:insert_at] + addition_text + content[insert_at:]
    path.write_text(updated, encoding="utf-8")
    return True


def _quoted_toml_string_values(text: str) -> list[str]:
    values: list[str] = []
    for double_quoted in re.findall(r'"([^"]*)"', text):
        values.append(double_quoted)
    for single_quoted in re.findall(r"'([^']*)'", text):
        values.append(single_quoted)
    return values


def _strip_toml_quotes(text: str) -> str:
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in {'"', "'"}:
        return stripped[1:-1]
    return stripped


def _ensure_pytest_coverage_addopts(path: Path, package_dir: Path) -> bool:
    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8")
    section_bounds = _find_toml_section_bounds(content, "tool.pytest.ini_options")
    if not section_bounds:
        return False
    section_start, section_end = section_bounds
    section = content[section_start:section_end]
    match = re.search(r'(?m)^addopts\s*=\s*(?P<quote>["\'])(?P<value>.*?)(?P=quote)\s*$', section)
    if not match:
        addition = f'addopts = "{_coverage_addopts(package_dir)}"\n'
        updated = content[:section_end] + addition + content[section_end:]
        path.write_text(updated, encoding="utf-8")
        return True

    existing = match.group("value")
    required_flags = _coverage_addopts(package_dir).split()
    missing = [flag for flag in required_flags if flag not in existing]
    desired_cov_flag = required_flags[0]
    updated_addopts = existing
    cov_match = re.search(r"--cov=\S+", updated_addopts)
    if cov_match and cov_match.group(0) != desired_cov_flag:
        updated_addopts = updated_addopts.replace(cov_match.group(0), desired_cov_flag, 1)
        missing = [flag for flag in required_flags if flag not in updated_addopts]
    if not missing:
        return False

    updated_addopts = (updated_addopts.strip() + " " + " ".join(missing)).strip()
    updated = (
        content[: section_start + match.start("value")]
        + updated_addopts
        + content[section_start + match.end("value") :]
    )
    path.write_text(updated, encoding="utf-8")
    return True


def _required_dev_packages(pydantic_heavy: bool) -> list[str]:
    packages = [
        '"pytest>=8.4.0"',
        '"pytest-cov>=7.0.0"',
        '"ruff>=0.11.13"',
        '"pyright>=1.1.405"',
        '"pip-audit>=2.9.0"',
        _PYPLEXITY_DEPENDENCY,
    ]
    if pydantic_heavy:
        packages.append('"mypy>=1.11.0"')
    return packages


def _ensure_build_system_block(path: Path) -> bool:
    return _append_block_if_missing(path, "[build-system]", _build_system_block())


def _ensure_project_metadata(
    path: Path,
    *,
    project_name: str,
    python_version: str,
) -> bool:
    if not path.exists():
        return False
    changed = False
    if _append_block_if_missing(
        path,
        "[project]",
        _project_block(project_name=project_name, python_version=python_version),
    ):
        return True
    dynamic_fields = _project_dynamic_fields(path)
    for key, value in (
        ("name", f'"{project_name}"'),
        ("version", '"0.1.0"'),
        ("description", '"Project scaffold initialized by PyDex."'),
        ("readme", '"README.md"'),
        ("requires-python", f'">={python_version}"'),
        ("dependencies", "[]"),
    ):
        if key in dynamic_fields:
            continue
        if _ensure_toml_key_in_section(path, "project", key, value):
            changed = True
    return changed


def _project_dynamic_fields(path: Path) -> set[str]:
    data, _ = _load_pyproject_data(path)
    return _extract_project_dynamic_fields(data)


def _extract_project_dynamic_fields(pyproject_data: dict[str, object]) -> set[str]:
    project = cast(dict[str, Any] | None, pyproject_data.get("project"))
    if project is None:
        return set()
    dynamic = cast(list[object] | None, project.get("dynamic"))
    if dynamic is None:
        return set()
    return {value for value in dynamic if isinstance(value, str)}


def _supports_dynamic_version(pyproject_data: dict[str, object]) -> bool:
    dynamic_fields = _extract_project_dynamic_fields(pyproject_data)
    if "version" not in dynamic_fields:
        return True
    build_system = cast(dict[str, Any] | None, pyproject_data.get("build-system"))
    if build_system is None:
        return False
    build_backend = build_system.get("build-backend")
    if not isinstance(build_backend, str):
        return False
    tool_section = cast(dict[str, Any] | None, pyproject_data.get("tool"))
    if tool_section is None:
        return False
    if build_backend == "hatchling.build":
        hatch_section = cast(dict[str, Any] | None, tool_section.get("hatch"))
        if hatch_section is None:
            return False
        version_section = cast(dict[str, Any] | None, hatch_section.get("version"))
        return version_section is not None
    if build_backend == "setuptools.build_meta":
        setuptools_scm = cast(dict[str, Any] | None, tool_section.get("setuptools_scm"))
        return setuptools_scm is not None
    return False


def _ensure_toml_key_in_section(path: Path, header: str, key: str, value: str) -> bool:
    content = path.read_text(encoding="utf-8")
    section_bounds = _find_toml_section_bounds(content, header)
    if section_bounds is None:
        return False
    section_start, section_end = section_bounds
    section = content[section_start:section_end]
    if re.search(rf"(?m)^{re.escape(key)}\s*=", section):
        return False
    addition = f"{key} = {value}\n"
    updated = content[:section_end] + addition + content[section_end:]
    path.write_text(updated, encoding="utf-8")
    return True


def _build_pyproject(
    *,
    project_name: str,
    package_dir: Path,
    python_version: str,
    pydantic_heavy: bool,
    pyplexity_preset: str = "balanced",
) -> str:
    content = (
        _build_system_block()
        + "\n\n"
        + _project_block(project_name=project_name, python_version=python_version)
        + "\n\n"
        "[dependency-groups]\n"
        "dev = [\n"
        + "\n".join(f"  {package}," for package in _required_dev_packages(pydantic_heavy))
        + "\n]\n\n"
        + _ruff_block(python_version, package_dir)
        + "\n\n"
        + _pyright_block(python_version, package_dir)
        + "\n\n"
        + _pytest_block(package_dir)
        + "\n\n"
        + _pyplexity_block(pyplexity_preset)
        + "\n\n"
        + _wheel_packages_block(package_dir)
    )
    if pydantic_heavy:
        content += "\n" + _mypy_block(python_version) + "\n"
    return content


def _build_system_block() -> str:
    return (
        "[build-system]\n"
        'requires = ["hatchling>=1.27.0"]\n'
        'build-backend = "hatchling.build"\n'
    )


def _project_block(*, project_name: str, python_version: str) -> str:
    return (
        "[project]\n"
        f'name = "{project_name}"\n'
        'version = "0.1.0"\n'
        'description = "Project scaffold initialized by PyDex."\n'
        'readme = "README.md"\n'
        f'requires-python = ">={python_version}"\n'
        "dependencies = []\n"
    )


def _wheel_packages_block(package_dir: Path) -> str:
    return (
        "[tool.hatch.build.targets.wheel]\n"
        f'packages = ["{package_dir.as_posix()}"]\n'
    )


def _source_root_for_package(package_dir: Path) -> str:
    if package_dir.parts[:1] == ("src",):
        return "src"
    return package_dir.as_posix()


def _coverage_target(package_dir: Path) -> str:
    if package_dir.parts[:1] == ("src",):
        return "src"
    return package_dir.as_posix()


def _coverage_addopts(package_dir: Path) -> str:
    return (
        f"--cov={_coverage_target(package_dir)} "
        "--cov-report=term-missing --cov-fail-under=95"
    )


def _ruff_block(python_version: str, package_dir: Path) -> str:
    source_root = _source_root_for_package(package_dir)
    return (
        "[tool.ruff]\n"
        "line-length = 100\n"
        f'target-version = "py{python_version.replace(".", "")}"\n'
        f'src = ["{source_root}", "tests"]\n\n'
        "[tool.ruff.lint]\n"
        'select = ["E", "F", "I", "B", "UP", "RUF"]\n'
    )


def _pyright_block(python_version: str, package_dir: Path) -> str:
    source_root = _source_root_for_package(package_dir)
    return (
        "[tool.pyright]\n"
        f'include = ["{source_root}", "tests"]\n'
        f'pythonVersion = "{python_version}"\n'
        'typeCheckingMode = "strict"\n'
        'venvPath = "."\n'
        'venv = ".venv"\n'
    )


def _pytest_block(package_dir: Path) -> str:
    return (
        "[tool.pytest.ini_options]\n"
        f'addopts = "{_coverage_addopts(package_dir)}"\n'
        'testpaths = ["tests"]\n'
    )


def _pyplexity_block(preset: str) -> str:
    return _pyplexity_parent_block(preset) + "\n" + _pyplexity_gate_block()


def _pyplexity_parent_block(preset: str) -> str:
    return (
        "[tool.pyplexity]\n"
        f'preset = "{preset}"\n'
        f'json_out = "{_PYPLEXITY_ARTIFACT_PATH}"\n'
        "exclude = [\n"
        '  ".pydex/**",\n'
        '  ".codex/**",\n'
        '  ".codex-memory/**",\n'
        '  ".venv/**",\n'
        '  "build/**",\n'
        '  "dist/**",\n'
        '  ".cache/**",\n'
        '  ".pytest_cache/**",\n'
        '  ".mypy_cache/**",\n'
        '  ".ruff_cache/**",\n'
        '  ".pyrightcache/**",\n'
        '  "__pycache__/**",\n'
        '  "**/__pycache__/**",\n'
        '  "htmlcov/**",\n'
        '  "site/**",\n'
        '  "vendor/**",\n'
        '  "generated/**",\n'
        '  "docs/plans/**",\n'
        '  "docs/proofs/**",\n'
        "]\n"
        "overrides = [\n"
        '  { match = "tests/*.py", changed_file_min = 65.0 },\n'
        '  { match = "tests/**/*.py", changed_file_min = 65.0 },\n'
        "]\n"
    )


def _pyplexity_gate_block() -> str:
    return (
        "[tool.pyplexity.gate]\n"
        "kpi_minimums = { maintainability = 60.0 }\n"
    )


def _mypy_block(python_version: str) -> str:
    return (
        "[tool.mypy]\n"
        f'python_version = "{python_version}"\n'
        'plugins = ["pydantic.mypy"]\n'
        "pretty = true\n"
        "warn_unused_configs = true\n"
    )


def _build_readme(*, project_name: str, package_dir: Path, target_outcome: str) -> str:
    return (
        f"# {project_name}\n\n"
        "## Objective\n\n"
        f"{target_outcome}\n\n"
        "## Local Commands\n\n"
        "```bash\n"
        "uv sync\n"
        f"uv run pytest {_coverage_addopts(package_dir)}\n"
        "uv run pyright\n"
        "uv run ruff check .\n"
        "uv run pip-audit .\n"
        f"{_PYPLEXITY_VALIDATION_DISPLAY}\n"
        "```\n"
    )


def _build_agents_md(pydantic_heavy: bool) -> str:
    mypy_line = (
        "- Run mypy in CI with `pydantic.mypy` because this project is Pydantic-heavy.\n"
        if pydantic_heavy
        else "- Add mypy in CI with `pydantic.mypy` only if the project becomes Pydantic-heavy.\n"
    )
    return (
        "# AGENTS\n\n"
        "This project uses the PyDex plan-initialize-develop-review workflow.\n\n"
        "## Python Defaults\n\n"
        "- Use `uv` with a repo-local `.venv/`.\n"
        "- Prefer Typer for CLIs and FastAPI for APIs.\n"
        "- Keep runtime config in `config/*.yaml` and tool config in `pyproject.toml`.\n"
        "- Use Pyright, pytest coverage, Ruff, `pip-audit`, and PyPlexity in the local harness.\n"
        "- Ground plans in the existing repository before locking packets.\n"
        "- Prefer the smallest packet that can deliver the accepted goal correctly.\n"
        "- Avoid speculative abstractions, broad rewrites, and dependencies that the plan "
        "does not require.\n"
        "- Require review and QA to check scope against the accepted plan, intent contract, "
        "packet boundaries, and allowed write paths.\n"
        "- Prefer `pydantic.BaseModel` at system boundaries, `dataclass` for "
        "simple internal domain objects, and plain `dict` only for "
        "short-lived transport or SQL parameter maps.\n"
        "- Keep raw parameterized SQL in `sql/*.sql`.\n"
        "- Update the README or examples whenever behavior changes.\n"
        f"{mypy_line}"
    )


def _build_logging_yaml(module_name: str) -> str:
    return (
        "version: 1\n"
        "disable_existing_loggers: false\n"
        "formatters:\n"
        "  dev_console:\n"
        '    format: "%(asctime)s | %(levelname)s | %(name)s | %(message)s"\n'
        '    datefmt: "%Y-%m-%d %H:%M:%S"\n'
        "  json:\n"
        f"    (): {module_name}.logging_config.JsonFormatter\n"
        "handlers:\n"
        "  console:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: dev_console\n"
        "    stream: ext://sys.stdout\n"
        "  console_json:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: json\n"
        "    stream: ext://sys.stdout\n"
        "root:\n"
        "  level: INFO\n"
        "  handlers: [console]\n"
        "loggers:\n"
        "  pydex:\n"
        "    level: INFO\n"
        "    handlers: [console]\n"
        "    propagate: false\n"
    )


def _build_project_logging_config() -> str:
    return (
        '"""Project-local logging helpers for initialized repos."""\n\n'
        "from __future__ import annotations\n\n"
        "import json\n"
        "import logging\n"
        "from datetime import UTC, datetime\n"
        "from typing import Any\n\n\n"
        "class JsonFormatter(logging.Formatter):\n"
        '    """Format log records as compact JSON for production output."""\n\n'
        "    def format(self, record: logging.LogRecord) -> str:\n"
        '        """Render ``record`` as a JSON object."""\n\n'
        "        payload: dict[str, Any] = {\n"
        '            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),\n'
        '            "level": record.levelname,\n'
        '            "logger": record.name,\n'
        '            "message": record.getMessage(),\n'
        "        }\n"
        '        correlation_id = getattr(record, "correlation_id", None)\n'
        "        if correlation_id is not None:\n"
        '            payload["correlation_id"] = correlation_id\n'
        "        if record.exc_info:\n"
        '            payload["exception"] = self.formatException(record.exc_info)\n'
        "        return json.dumps(payload, sort_keys=True)\n"
    )


def _build_operator_config() -> str:
    return (
        'compatibility_bridge_mode: "off"\n'
        "launch_default_command:\n"
        "  - status\n"
        "logging_profile: dev\n"
        + _codex_policy_config_block()
    )


def _build_smoke_test(module_name: str) -> str:
    return (
        '"""Smoke tests for the initialized project baseline."""\n\n'
        "import logging\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "try:\n"
        "    import tomllib\n"
        "except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback\n"
        "    import tomli as tomllib  # type: ignore[import-not-found]\n\n"
        f"from {module_name}.logging_config import JsonFormatter\n\n"
        "PROJECT_ROOT = Path(__file__).resolve().parents[1]\n\n"
        "def test_pyproject_contains_core_validation_sections() -> None:\n"
        '    """Require Ruff, Pyright, and pytest configuration in the initialized repo."""\n'
        '    with (PROJECT_ROOT / "pyproject.toml").open("rb") as handle:\n'
        "        data = tomllib.load(handle)\n"
        '    tool = data.get("tool", {})\n'
        '    assert "ruff" in tool\n'
        '    assert "pyright" in tool\n'
        '    assert "pytest" in tool\n\n'
        '    assert "pyplexity" in tool\n\n'
        "def test_runtime_config_files_exist() -> None:\n"
        '    """Require the shared logging and operator config files."""\n'
        '    assert (PROJECT_ROOT / "config" / "logging.yaml").exists()\n'
        '    assert (PROJECT_ROOT / "config" / "pydex.yaml").exists()\n'
        "\n"
        "def test_logging_helpers_cover_dev_and_exception_paths() -> None:\n"
        '    """Exercise the generated logging helper so the scaffold passes coverage."""\n'
        "    formatter = JsonFormatter()\n"
        "    record = logging.LogRecord(\n"
        f'        "{module_name}", logging.INFO, __file__, 10, "ready", (), None\n'
        "    )\n"
        '    record.correlation_id = "corr-123"\n'
        "    rendered = formatter.format(record)\n"
        '    assert \'"correlation_id": "corr-123"\' in rendered\n'
        "    try:\n"
        '        raise RuntimeError("boom")\n'
        "    except RuntimeError:\n"
        "        exc_info = sys.exc_info()\n"
        "    exc_record = logging.LogRecord(\n"
        f'        "{module_name}", logging.ERROR, __file__, 20, "boom", (), exc_info\n'
        "    )\n"
        '    assert \'"exception":\' in formatter.format(exc_record)\n'
    )


def _normalize_generated_smoke_test(path: Path, module_name: str) -> bool:
    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8")
    if '"""Smoke tests for the initialized project baseline."""' not in content:
        return False
    updated = _build_smoke_test(module_name)
    if content == updated:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def _normalize_operator_config(path: Path) -> bool:
    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8")
    updated = re.sub(
        r"(?m)^compatibility_bridge_mode:\s*(?:off|false)\s*$",
        'compatibility_bridge_mode: "off"',
        content,
    )
    updated = re.sub(r"(?m)^default_scope:\s*.*\n?", "", updated)
    updated = re.sub(r"(?m)^user_scope_enabled:\s*.*\n?", "", updated)
    if not re.search(r"(?m)^codex_policy\s*:", updated):
        updated = updated.rstrip() + "\n" + _codex_policy_config_block()
    updated = re.sub(r"\n{3,}", "\n\n", updated).strip() + "\n"
    if updated == content:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def _codex_policy_config_block() -> str:
    """Return the generated Codex policy YAML block without duplicating root settings."""

    return (
        "codex_policy:\n"
        "  forbid_fast_mode: true\n"
        "  profiles:\n"
        "    planning:\n"
        "      model: gpt-5.5\n"
        "      model_reasoning_effort: xhigh\n"
        "      plan_mode_reasoning_effort: xhigh\n"
        "    qa:\n"
        "      model: gpt-5.5\n"
        "      model_reasoning_effort: xhigh\n"
        "    develop:\n"
        "      model: gpt-5.5\n"
        "      model_reasoning_effort: medium\n"
        "  workflow_profiles:\n"
        "    plan: planning\n"
        "    plan_review: planning\n"
        "    team: planning\n"
        "    merge: planning\n"
        "    review: qa\n"
        "    recursive_qa: qa\n"
        "    release_signoff: qa\n"
        "    initialize: develop\n"
        "    develop: develop\n"
    )


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    ordered: list[Path] = []
    for path in paths:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        ordered.append(path)
    return ordered


def _dedupe_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered
