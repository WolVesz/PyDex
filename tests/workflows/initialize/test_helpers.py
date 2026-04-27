"""Helper-level tests for the PyDex initialize runtime."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

from pydex.initialize.service import CommandExecution, InitializeCommand, InitializeInspection

initialize_service_module: Any = import_module("pydex.initialize.service")


def _py_uv_command(_project_root: Path | None = None) -> tuple[str, ...]:
    del _project_root
    return ("py", "-3.14", "-m", "uv")


def _missing_uv(_project_root: Path | None = None) -> None:
    del _project_root
    return None


@pytest.fixture()
def helper_repo(tmp_path: Path) -> Path:
    """Create a repo for helper-level initialize tests."""

    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'sample-app'\nrequires-python = '>=3.12'\n",
        encoding="utf-8",
    )
    return tmp_path


def test_profile_detection_prefers_token_matches() -> None:
    """Profile detection should use token matches instead of broad substrings."""

    assert initialize_service_module._detect_profile("Build a FastAPI service.", ()) == "api"
    assert initialize_service_module._detect_profile("Build a SQL pipeline.", ()) == "data"
    assert initialize_service_module._detect_profile("Build a torch trainer.", ()) == "ml"
    assert (
        initialize_service_module._detect_profile(
            "Build a Python runtime service layer.",
            (),
        )
        == "cli"
    )
    assert (
        initialize_service_module._detect_profile(
            "Build a CLI-first runtime with API and ML extension paths.",
            (),
        )
        == "cli"
    )
    assert (
        initialize_service_module._detect_profile(
            "Build a packaged Python CLI.",
            ("typer>=0.19.0",),
        )
        == "cli"
    )


def test_pydantic_heavy_requires_more_than_one_dependency_hit() -> None:
    """A single settings dependency should not count as a Pydantic-heavy project."""

    assert (
        initialize_service_module._is_pydantic_heavy(
            "Plain CLI",
            ("pydantic-settings>=2.0.0",),
        )
        is False
    )
    assert initialize_service_module._is_pydantic_heavy(
        "Plain CLI",
        ("pydantic>=2.0.0", "pydantic-settings>=2.0.0"),
    ) is True
    assert initialize_service_module._is_pydantic_heavy(
        "Use pydantic models at the boundary.",
        (),
    ) is True


def test_validation_commands_add_mypy_only_for_pydantic_heavy_projects() -> None:
    """Initialize validation commands should add mypy only when it is warranted."""

    standard = initialize_service_module._build_validation_commands(
        module_name="sample_app",
        package_dir=Path("src") / "sample_app",
        pydantic_heavy=False,
    )
    heavy = initialize_service_module._build_validation_commands(
        module_name="sample_app",
        package_dir=Path("src") / "sample_app",
        pydantic_heavy=True,
    )

    assert [command.name for command in standard] == [
        "tests",
        "lint",
        "typecheck",
        "dependency_audit",
        "quality_gate",
        "package_import",
    ]
    assert [command.name for command in heavy] == [
        "tests",
        "lint",
        "typecheck",
        "dependency_audit",
        "quality_gate",
        "mypy",
        "package_import",
    ]
    flat = initialize_service_module._build_validation_commands(
        module_name="sample_app",
        package_dir=Path("sample_app"),
        pydantic_heavy=False,
    )
    assert flat[0].display == (
        "uv run pytest --cov=sample_app --cov-report=term-missing --cov-fail-under=95"
    )


def test_materialize_uv_command_rewrites_logical_uv_prefix() -> None:
    """Logical `uv` commands should materialize to the resolved runtime prefix."""

    command = InitializeCommand(
        name="tests",
        argv=("uv", "run", "pytest"),
        display="uv run pytest",
        timeout_seconds=1800,
        cwd=Path("subdir"),
    )

    materialized = initialize_service_module._materialize_uv_command(
        command,
        ("py", "-3.14", "-m", "uv"),
    )

    assert materialized.argv == ("py", "-3.14", "-m", "uv", "run", "pytest")
    assert materialized.display == "uv run pytest"
    assert materialized.timeout_seconds == 1800
    assert materialized.cwd == Path("subdir")


def test_select_python_version_prefers_python_version_file(helper_repo: Path) -> None:
    """The pinned version file should beat the preferred baseline."""

    (helper_repo / ".python-version").write_text("3.13\n", encoding="utf-8")

    version, source = initialize_service_module._select_python_version(
        project_root=helper_repo,
        requires_python=">=3.12",
    )

    assert version == "3.13"
    assert source == ".python-version"


def test_requires_python_constraints_are_evaluated() -> None:
    """Version constraint helpers should support the initialize selection logic."""

    assert initialize_service_module._parse_version_constraint(">=3.12") == (
        ">=",
        "3.12",
    )
    assert (
        initialize_service_module._requires_python_allows_version(
            ">=3.12,<3.14",
            "3.13",
        )
        is True
    )
    assert (
        initialize_service_module._requires_python_allows_version(
            ">=3.12,<3.14",
            "3.14",
        )
        is False
    )


def test_pyproject_helpers_update_existing_sections(helper_repo: Path) -> None:
    """The initialize helpers should append missing tool sections and coverage flags."""

    pyproject_path = helper_repo / "pyproject.toml"
    pyproject_path.write_text(
        "[project]\nname = 'sample-app'\nrequires-python = '>=3.12'\n\n"
        "[dependency-groups]\n"
        'dev = [\n  "pytest>=8.4.0",\n]\n\n'
        "[tool.pytest.ini_options]\n"
        'addopts = "-q"\n',
        encoding="utf-8",
    )

    assert initialize_service_module._ensure_dependency_group_packages(
        pyproject_path,
        ['"pyright>=1.1.405"', '"pip-audit>=2.9.0"'],
    )
    assert initialize_service_module._ensure_pytest_coverage_addopts(
        pyproject_path,
        Path("src") / "sample_app",
    )
    assert initialize_service_module._append_block_if_missing(
        pyproject_path,
        "[tool.ruff]",
        "[tool.ruff]\nline-length = 100\n",
    )

    content = pyproject_path.read_text(encoding="utf-8")
    assert '"pyright>=1.1.405"' in content
    assert "--cov-fail-under=95" in content
    assert "[tool.ruff]" in content


def test_pyproject_helpers_handle_inline_dev_groups_and_single_quoted_addopts(
    helper_repo: Path,
) -> None:
    """The pyproject helpers should update valid inline TOML without duplicating keys."""

    pyproject_path = helper_repo / "inline.toml"
    pyproject_path.write_text(
        "[project]\nname = 'sample-app'\nrequires-python = '>=3.12'\n\n"
        "[dependency-groups]\n"
        'dev = ["pytest>=8.4.0"]\n\n'
        "[tool.pytest.ini_options]\n"
        "addopts = '-q'\n",
        encoding="utf-8",
    )

    assert initialize_service_module._ensure_dependency_group_packages(
        pyproject_path,
        ['"pyright>=1.1.405"', '"pip-audit>=2.9.0"'],
    )
    assert initialize_service_module._ensure_pytest_coverage_addopts(
        pyproject_path,
        Path("src") / "sample_app",
    )

    content = pyproject_path.read_text(encoding="utf-8")
    assert content.count("dev = [") == 1
    assert content.count("addopts = ") == 1
    assert '"pyright>=1.1.405"' in content
    assert "--cov-fail-under=95" in content


def test_pyproject_helpers_create_missing_dev_group_and_project_metadata(helper_repo: Path) -> None:
    """Initialize should add baseline metadata when an existing project file is too minimal."""

    pyproject_path = helper_repo / "minimal.toml"
    pyproject_path.write_text(
        "[project]\nname = 'sample-app'\n",
        encoding="utf-8",
    )

    assert initialize_service_module._ensure_build_system_block(pyproject_path)
    assert initialize_service_module._ensure_project_metadata(
        pyproject_path,
        project_name="sample-app",
        python_version="3.14",
    )
    assert initialize_service_module._ensure_dependency_group_packages(
        pyproject_path,
        ['"pytest>=8.4.0"', '"pyright>=1.1.405"'],
    )
    assert initialize_service_module._append_block_if_missing(
        pyproject_path,
        "[tool.hatch.build.targets.wheel]",
        initialize_service_module._wheel_packages_block(Path("src") / "sample_app"),
    )

    content = pyproject_path.read_text(encoding="utf-8")
    assert "[build-system]" in content
    assert 'version = "0.1.0"' in content
    assert "[dependency-groups]" in content
    assert '"pyright>=1.1.405"' in content
    assert 'packages = ["src/sample_app"]' in content


def test_append_lines_if_missing_and_dedup_helpers(helper_repo: Path) -> None:
    """Simple text helpers should remain idempotent."""

    gitignore_path = helper_repo / ".gitignore"
    assert initialize_service_module._append_lines_if_missing(
        gitignore_path,
        [".venv/", "__pycache__/"],
    )
    assert (
        initialize_service_module._append_lines_if_missing(
            gitignore_path,
            [".venv/", "__pycache__/"],
        )
        is False
    )
    assert initialize_service_module._dedupe_strings(["a", "b", "a"]) == ["a", "b"]
    assert initialize_service_module._dedupe_paths([gitignore_path, gitignore_path]) == [
        gitignore_path
    ]


def test_template_builders_include_expected_contract() -> None:
    """Generated scaffold templates should expose the expected initialize baseline."""

    pyproject = initialize_service_module._build_pyproject(
        project_name="sample-app",
        package_dir=Path("src") / "sample_app",
        python_version="3.14",
        pydantic_heavy=True,
    )

    assert 'requires-python = ">=3.14"' in pyproject
    assert 'src = ["src", "tests"]' in pyproject
    assert 'include = ["src", "tests"]' in pyproject
    assert 'addopts = "--cov=src --cov-report=term-missing --cov-fail-under=95"' in pyproject
    assert initialize_service_module._PYPLEXITY_DEPENDENCY in pyproject
    assert '[tool.pyplexity]' in pyproject
    assert '[tool.pyplexity.gate]' in pyproject
    assert "kpi_minimums = { maintainability = 60.0 }" in pyproject
    assert 'preset = "balanced"' in pyproject
    readme = initialize_service_module._build_readme(
        project_name="sample-app",
        package_dir=Path("sample_app"),
        target_outcome="Build a packaged CLI.",
    )
    assert "uv run pytest --cov=sample_app --cov-report=term-missing --cov-fail-under=95" in readme
    assert (
        "uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json"
        in readme
    )
    assert "[tool.mypy]" in pyproject
    operator_config = initialize_service_module._build_operator_config()
    assert 'compatibility_bridge_mode: "off"' in operator_config
    assert "codex_policy:" in operator_config
    assert "forbid_fast_mode: true" in operator_config
    assert "model_reasoning_effort: xhigh" in operator_config
    assert "default_scope:" not in operator_config
    assert "user_scope_enabled:" not in operator_config
    logging_yaml = initialize_service_module._build_logging_yaml("sample_app")
    assert "sample_app.logging_config.JsonFormatter" in logging_yaml
    assert "class JsonFormatter" in initialize_service_module._build_project_logging_config()
    smoke_test = initialize_service_module._build_smoke_test("sample_app")
    assert "pytest" in smoke_test
    assert "from sample_app.logging_config import JsonFormatter" in smoke_test
    assert "test_logging_helpers_cover_dev_and_exception_paths" in smoke_test
    assert "pydantic.mypy" in initialize_service_module._build_agents_md(True)


def test_ensure_pyplexity_config_repairs_partial_existing_tables(helper_repo: Path) -> None:
    """Brownfield pyprojects should get both required PyPlexity tables."""

    parent_only = helper_repo / "parent-only.toml"
    parent_only.write_text(
        "[project]\nname = \"sample\"\n\n[tool.pyplexity]\npreset = \"custom\"\n",
        encoding="utf-8",
    )
    assert initialize_service_module._ensure_pyplexity_config(parent_only, "brownfield")
    parent_text = parent_only.read_text(encoding="utf-8")
    assert parent_text.count("[tool.pyplexity]") == 1
    assert parent_text.count("[tool.pyplexity.gate]") == 1
    assert 'preset = "custom"' in parent_text

    gate_only = helper_repo / "gate-only.toml"
    gate_only.write_text(
        "[project]\nname = \"sample\"\n\n[tool.pyplexity.gate]\n"
        "kpi_minimums = { maintainability = 70.0 }\n",
        encoding="utf-8",
    )
    assert initialize_service_module._ensure_pyplexity_config(gate_only, "brownfield")
    gate_text = gate_only.read_text(encoding="utf-8")
    assert gate_text.count("[tool.pyplexity]") == 1
    assert gate_text.count("[tool.pyplexity.gate]") == 1
    assert gate_text.index("[tool.pyplexity]") < gate_text.index("[tool.pyplexity.gate]")
    assert 'preset = "brownfield"' in gate_text
    assert "maintainability = 70.0" in gate_text

    complete = helper_repo / "complete.toml"
    complete.write_text(initialize_service_module._pyplexity_block("balanced"), encoding="utf-8")
    assert initialize_service_module._ensure_pyplexity_config(complete, "brownfield") is False


def test_bootstrap_toolchain_blocks_when_uv_is_missing(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should fail closed when uv cannot be resolved."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=None,
    )

    assert results == ()
    assert blocked == (
        "uv is not installed locally. Install it first or rerun with --allow-toolchain-install.",
    )


def test_bootstrap_toolchain_records_install_and_sync_paths(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should record the full install, venv, and sync sequence."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    calls: list[str] = []
    timeouts: list[int | None] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        calls.append(command.name)
        timeouts.append(command.timeout_seconds)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    monkeypatch.setattr(
        "pydex.initialize.service._resolve_uv_command_prefix",
        _py_uv_command,
    )

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=True,
        uv_command_prefix=("py", "-3.14", "-m", "uv"),
    )

    assert blocked == ()
    assert [result.name for result in results] == [
        "install_python",
        "create_venv",
        "sync_dependencies",
    ]
    assert calls == ["install_python", "create_venv", "sync_dependencies"]
    assert timeouts == [
        initialize_service_module.VALIDATION_COMMAND_TIMEOUT_SECONDS,
        initialize_service_module.VALIDATION_COMMAND_TIMEOUT_SECONDS,
        initialize_service_module.VALIDATION_COMMAND_TIMEOUT_SECONDS,
    ]


def test_apply_scaffold_updates_existing_repo_for_pydantic_heavy_profile(
    helper_repo: Path,
) -> None:
    """Scaffolding should update existing files instead of recreating them blindly."""

    (helper_repo / ".python-version").write_text("3.13\n", encoding="utf-8")
    (helper_repo / "README.md").write_text("# sample-app\n", encoding="utf-8")
    (helper_repo / "AGENTS.md").write_text("# AGENTS\n", encoding="utf-8")
    (helper_repo / ".gitignore").write_text(
        ".venv/\n__pycache__/\n.pytest_cache/\n.ruff_cache/\n.mypy_cache/\n.pyrightcache/\n"
        ".coverage\nhtmlcov/\n.pydex/\n",
        encoding="utf-8",
    )
    (helper_repo / "src" / "sample_app").mkdir(parents=True)
    (helper_repo / "src" / "sample_app" / "__init__.py").write_text(
        '"""Project package."""\n',
        encoding="utf-8",
    )
    (helper_repo / "config").mkdir(exist_ok=True)
    (helper_repo / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (helper_repo / "config" / "pydex.yaml").write_text(
        "compatibility_bridge_mode: off\n",
        encoding="utf-8",
    )
    (helper_repo / "tests").mkdir(exist_ok=True)
    (helper_repo / "tests" / "test_smoke.py").write_text(
        '"""Smoke tests."""\n',
        encoding="utf-8",
    )

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy="recommended",
        pydantic_heavy=True,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    result = initialize_service_module._apply_scaffold(
        project_root=helper_repo,
        inspection=inspection,
    )

    assert helper_repo / "pyproject.toml" in result.updated_files
    assert helper_repo / "config" / "pydex.yaml" in result.updated_files
    assert helper_repo / ".python-version" in result.preserved_files
    assert helper_repo / "README.md" in result.preserved_files
    assert helper_repo / "AGENTS.md" in result.preserved_files
    assert helper_repo / ".gitignore" in result.updated_files
    assert helper_repo / "src" / "sample_app" / "__init__.py" in result.preserved_files
    assert helper_repo / "src" / "sample_app" / "logging_config.py" in result.created_files
    assert helper_repo / "config" / "logging.yaml" in result.preserved_files
    assert helper_repo / "tests" / "test_smoke.py" in result.preserved_files
    pyproject_content = (helper_repo / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.mypy]" in pyproject_content
    assert "[tool.pyplexity]" in pyproject_content
    assert "[tool.pyplexity.gate]" in pyproject_content
    assert 'preset = "brownfield"' in pyproject_content
    normalized_operator_config = (helper_repo / "config" / "pydex.yaml").read_text(
        encoding="utf-8"
    )
    assert 'compatibility_bridge_mode: "off"' in normalized_operator_config
    assert "codex_policy:" in normalized_operator_config
    assert "release_signoff: qa" in normalized_operator_config
    assert "default_scope:" not in normalized_operator_config
    assert "user_scope_enabled:" not in normalized_operator_config


def test_apply_scaffold_updates_old_generated_smoke_test(helper_repo: Path) -> None:
    """Generated smoke tests should be normalized when the scaffold contract changes."""

    (helper_repo / "src" / "sample_app").mkdir(parents=True)
    (helper_repo / "src" / "sample_app" / "__init__.py").write_text("", encoding="utf-8")
    (helper_repo / "config").mkdir(exist_ok=True)
    (helper_repo / "tests").mkdir(exist_ok=True)
    (helper_repo / "tests" / "test_smoke.py").write_text(
        initialize_service_module._build_smoke_test("sample_app"),
        encoding="utf-8",
    )

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    legacy_smoke_path = helper_repo / "tests" / "test_smoke.py"
    legacy_smoke_path.write_text(
        legacy_smoke_path.read_text(encoding="utf-8").replace(
            "test_logging_helpers_cover_dev_and_exception_paths",
            "test_runtime_logging_helpers",
        ),
        encoding="utf-8",
    )

    result = initialize_service_module._apply_scaffold(
        project_root=helper_repo,
        inspection=inspection,
    )

    assert legacy_smoke_path in result.updated_files
    updated_smoke = legacy_smoke_path.read_text(encoding="utf-8")
    assert "test_logging_helpers_cover_dev_and_exception_paths" in updated_smoke
    assert "from sample_app.logging_config import JsonFormatter" in updated_smoke


def test_apply_scaffold_creates_missing_pyproject_and_normalizes_operator_config(
    helper_repo: Path,
) -> None:
    """Scaffolding should create a full baseline and refresh legacy operator config."""

    (helper_repo / "pyproject.toml").unlink()
    (helper_repo / "config").mkdir(exist_ok=True)
    (helper_repo / "config" / "pydex.yaml").write_text(
        'compatibility_bridge_mode: "off"\n',
        encoding="utf-8",
    )
    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=None,
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
        target_outcome="Build a Python CLI.",
    )

    result = initialize_service_module._apply_scaffold(
        project_root=helper_repo,
        inspection=inspection,
    )

    assert helper_repo / "pyproject.toml" in result.created_files
    assert helper_repo / "src" / "sample_app" / "logging_config.py" in result.created_files
    assert helper_repo / "config" / "pydex.yaml" in result.updated_files
    operator_config = (helper_repo / "config" / "pydex.yaml").read_text(encoding="utf-8")
    assert "codex_policy:" in operator_config
    assert "release_signoff: qa" in operator_config
    assert 'preset = "balanced"' in (helper_repo / "pyproject.toml").read_text(
        encoding="utf-8"
    )


def test_bootstrap_toolchain_reuses_existing_valid_venv(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should reuse an existing valid repo-local virtual environment."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    venv_path = helper_repo / ".venv"
    (venv_path / "Scripts").mkdir(parents=True)
    (venv_path / "pyvenv.cfg").write_text("home = python\nversion = 3.14.3\n", encoding="utf-8")
    (venv_path / "Scripts" / "python.exe").write_text("", encoding="utf-8")

    calls: list[str] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        calls.append(command.name)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert blocked == ()
    assert [result.name for result in results] == ["create_venv", "sync_dependencies"]
    assert results[0].stdout == "Reusing existing repo-local `.venv`.\n"
    assert calls == ["sync_dependencies"]


def test_bootstrap_toolchain_skips_sync_when_dependency_surface_is_unchanged(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idempotent reruns should not resync when the pyproject baseline did not change."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    venv_path = helper_repo / ".venv"
    (venv_path / "Scripts").mkdir(parents=True)
    (venv_path / "pyvenv.cfg").write_text("home = python\nversion = 3.14.3\n", encoding="utf-8")
    (venv_path / "Scripts" / "python.exe").write_text("", encoding="utf-8")

    calls: list[str] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        calls.append(command.name)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
        dependency_sync_requested=False,
    )

    assert blocked == ()
    assert [result.name for result in results] == ["create_venv"]
    assert results[0].stdout == "Reusing existing repo-local `.venv`.\n"
    assert calls == []


def test_bootstrap_toolchain_uses_no_install_project_when_self_hosted(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Self-hosted reruns should avoid reinstalling the running project entrypoint."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    (helper_repo / "src" / "pydex").mkdir(parents=True)

    seen_argv: list[tuple[str, ...]] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        seen_argv.append(command.argv)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    monkeypatch.setattr(
        "pydex.initialize.service.package_root",
        lambda: helper_repo / "src" / "pydex",
    )

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert blocked == ()
    assert [result.name for result in results] == ["create_venv", "sync_dependencies"]
    assert seen_argv[1] == ("uv", "sync", "--no-install-project")


def test_bootstrap_toolchain_preserves_active_project_operator_venv(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dependency sync should not prune PyDex from the venv running initialize."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
        uv_command_prefix=("uv",),
    )
    scripts_dir = helper_repo / ".venv" / (
        "Scripts" if initialize_service_module.os.name == "nt" else "bin"
    )
    interpreter = scripts_dir / (
        "python.exe" if initialize_service_module.os.name == "nt" else "python"
    )
    seen_argv: list[tuple[str, ...]] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        seen_argv.append(command.argv)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    monkeypatch.setattr(initialize_service_module.sys, "executable", str(interpreter))

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=inspection.uv_command_prefix,
    )

    assert blocked == ()
    assert [result.name for result in results] == ["create_venv", "sync_dependencies"]
    assert seen_argv[1] == ("uv", "sync", "--inexact")


def test_sync_arguments_install_target_project_when_pydex_is_in_project_venv(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PyDex installed in the target `.venv` should not skip target project install."""

    scripts_dir = helper_repo / ".venv" / (
        "Scripts" if initialize_service_module.os.name == "nt" else "bin"
    )
    interpreter = scripts_dir / (
        "python.exe" if initialize_service_module.os.name == "nt" else "python"
    )
    package_dir = helper_repo / ".venv" / "Lib" / "site-packages" / "pydex"

    monkeypatch.setattr(initialize_service_module.sys, "executable", str(interpreter))
    monkeypatch.setattr("pydex.initialize.service.package_root", lambda: package_dir)

    assert initialize_service_module._sync_arguments(helper_repo) == ("sync", "--inexact")


def _patch_active_project_venv_symlink(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate POSIX venv python resolving to a base interpreter outside `.venv`."""

    scripts_dir = helper_repo / ".venv" / "bin"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    interpreter = scripts_dir / "python"
    interpreter.write_text("", encoding="utf-8")
    base_interpreter = helper_repo / "base-python" / "python"
    base_interpreter.parent.mkdir()
    base_interpreter.write_text("", encoding="utf-8")
    original_resolve = initialize_service_module.Path.resolve

    def fake_resolve(self: Path, *args: object, **kwargs: object) -> Path:
        if self == interpreter:
            return base_interpreter
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(initialize_service_module.Path, "resolve", fake_resolve)
    monkeypatch.setattr(initialize_service_module.sys, "executable", str(interpreter))
    monkeypatch.setattr(initialize_service_module.sys, "prefix", str(helper_repo / ".venv"))


def test_active_project_venv_detection_handles_symlinked_posix_python(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `.venv/bin/python` symlink should still count as the active project venv."""

    _patch_active_project_venv_symlink(helper_repo, monkeypatch)

    assert initialize_service_module._sync_arguments(helper_repo) == ("sync", "--inexact")


def test_operator_dependency_conflicts_detect_active_symlinked_project_venv(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dependency conflict guards should still run for symlinked POSIX venv Python."""

    (helper_repo / "pyproject.toml").write_text(
        "[project]\n"
        "name = 'sample-app'\n"
        "dependencies = ['typer<0.19']\n",
        encoding="utf-8",
    )
    _patch_active_project_venv_symlink(helper_repo, monkeypatch)

    assert initialize_service_module._operator_dependency_conflicts(helper_repo) == (
        "typer<0.19 conflicts with >=0.19.0",
    )


def test_bootstrap_toolchain_blocks_shared_operator_dependency_conflict(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shared operator/project `.venv` should not sync incompatible PyDex deps."""

    (helper_repo / "pyproject.toml").write_text(
        "[project]\n"
        "name = 'sample-app'\n"
        "requires-python = '>=3.12'\n"
        "dependencies = ['typer<0.19']\n",
        encoding="utf-8",
    )
    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
        uv_command_prefix=("uv",),
    )
    scripts_dir = helper_repo / ".venv" / (
        "Scripts" if initialize_service_module.os.name == "nt" else "bin"
    )
    interpreter = scripts_dir / (
        "python.exe" if initialize_service_module.os.name == "nt" else "python"
    )

    seen_argv: list[tuple[str, ...]] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        seen_argv.append(command.argv)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    monkeypatch.setattr(initialize_service_module.sys, "executable", str(interpreter))

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=inspection.uv_command_prefix,
    )

    assert [result.name for result in results] == ["create_venv"]
    assert seen_argv == [("uv", "venv", "--python", "3.14", ".venv")]
    assert blocked == (
        "The project dependency constraints conflict with PyDex's operator runtime in "
        "the shared `.venv`: typer<0.19 conflicts with >=0.19.0. Loosen those "
        "constraints or run PyDex from a separate operator environment before syncing "
        "project dependencies.",
    )


def test_operator_dependency_conflicts_detects_incompatible_wildcard_pins() -> None:
    """Wildcard equality pins should still block when they cannot satisfy PyDex floors."""

    requirement = initialize_service_module.Requirement("typer==0.18.*")
    minimum = initialize_service_module.Version("0.19.0")

    assert initialize_service_module._requirement_conflicts_with_floor(requirement, minimum)

    compatible = initialize_service_module.Requirement("typer==0.19.*")
    assert not initialize_service_module._requirement_conflicts_with_floor(
        compatible,
        minimum,
    )


def test_bootstrap_toolchain_recreates_existing_venv_on_version_drift(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should recreate an existing env when its Python version drifts."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    venv_path = helper_repo / ".venv"
    (venv_path / "Scripts").mkdir(parents=True)
    (venv_path / "pyvenv.cfg").write_text("home = python\nversion = 3.12.9\n", encoding="utf-8")
    (venv_path / "Scripts" / "python.exe").write_text("", encoding="utf-8")

    calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        calls.append((command.name, command.argv))
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert blocked == ()
    assert [result.name for result in results] == ["create_venv", "sync_dependencies"]
    assert "--clear" in calls[0][1]
    assert results[0].stdout == "ok"


def test_bootstrap_toolchain_blocks_active_project_venv_recreation(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should not clear the `.venv` currently running PyDex."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    _patch_active_project_venv_symlink(helper_repo, monkeypatch)
    (helper_repo / ".venv" / "pyvenv.cfg").write_text(
        "home = python\nversion = 3.12.9\n",
        encoding="utf-8",
    )

    def fake_run(*_args: object, **_kwargs: object) -> CommandExecution:
        raise AssertionError("active project `.venv` must not be cleared")

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert results == ()
    assert blocked == (
        "The active PyDex interpreter is running from this repo's `.venv`, "
        "but initialize selected Python 3.14 and the existing `.venv` uses a different "
        "version. Recreate `.venv` with the selected Python version, reinstall PyDex "
        "there, then rerun initialize; PyDex will not clear the environment currently "
        "running it.",
    )


def test_bootstrap_toolchain_blocks_on_invalid_existing_venv(helper_repo: Path) -> None:
    """Toolchain bootstrap should fail closed on a broken repo-local `.venv`."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    (helper_repo / ".venv").mkdir()

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert results == ()
    assert blocked == (
        "The repo-local `.venv` exists but is not a valid virtual environment. "
        "Remove or repair it before rerunning initialize.",
    )


def test_bootstrap_toolchain_blocks_when_recreating_drifted_venv_fails(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recreating a drifted env should fail closed if uv cannot rebuild it."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    venv_path = helper_repo / ".venv"
    (venv_path / "Scripts").mkdir(parents=True)
    (venv_path / "pyvenv.cfg").write_text("home = python\nversion = 3.12.9\n", encoding="utf-8")
    (venv_path / "Scripts" / "python.exe").write_text("", encoding="utf-8")

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=1 if command.name == "create_venv" else 0,
            stdout="",
            stderr="failed",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert [result.name for result in results] == ["create_venv"]
    assert blocked == ("uv could not recreate the repo-local `.venv`.",)


def test_bootstrap_toolchain_blocks_when_uv_install_fails(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should surface install and runtime blockers when uv stays missing."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        assert command.name == "install_uv"
        assert command.argv[:3] == (
            initialize_service_module.sys.executable,
            "-I",
            "-m",
        )
        assert "--isolated" in command.argv
        assert command.cwd == Path(initialize_service_module.sys.executable).resolve().parent
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=1,
            stdout="",
            stderr="failed",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _missing_uv)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=True,
        uv_command_prefix=None,
    )

    assert [result.name for result in results] == ["install_uv"]
    assert blocked == (
        "Unable to install uv automatically.",
        "uv is not installed locally. Install it first or rerun with --allow-toolchain-install.",
    )


def test_bootstrap_toolchain_blocks_when_python_install_fails(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should stop before venv creation if uv Python prep fails."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=1 if command.name == "install_python" else 0,
            stdout="",
            stderr="failed",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=True,
        uv_command_prefix=("uv",),
    )

    assert [result.name for result in results] == ["install_python"]
    assert blocked == ("Unable to prepare Python 3.14 through uv.",)


def test_prepare_toolchain_prerequisites_uses_timeout_for_python_install(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-scaffold Python installation should be bounded like post-scaffold bootstrap."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )
    seen_timeouts: list[int | None] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        seen_timeouts.append(command.timeout_seconds)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked, resolved_uv = initialize_service_module._prepare_toolchain_prerequisites(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=True,
        uv_command_prefix=("uv",),
    )

    assert [result.name for result in results] == ["install_python"]
    assert blocked == ()
    assert resolved_uv == ("uv",)
    assert seen_timeouts == [initialize_service_module.VALIDATION_COMMAND_TIMEOUT_SECONDS]


def test_bootstrap_toolchain_reports_sync_failure(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toolchain bootstrap should surface sync failures after a successful venv step."""

    inspection = InitializeInspection(
        project_root=helper_repo,
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy=None,
        pydantic_heavy=False,
        missing_paths=(),
        scaffold_targets=(),
        notes=(),
        blocked_reasons=(),
        validation_commands=(),
    )

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=1 if command.name == "sync_dependencies" else 0,
            stdout="",
            stderr="sync failed" if command.name == "sync_dependencies" else "",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    results, blocked = initialize_service_module._bootstrap_toolchain(
        project_root=helper_repo,
        inspection=inspection,
        allow_toolchain_install=False,
        uv_command_prefix=("uv",),
    )

    assert [result.name for result in results] == ["create_venv", "sync_dependencies"]
    assert blocked == ("uv sync failed for the initialized project.",)


def test_run_command_captures_subprocess_output(helper_repo: Path) -> None:
    """Command execution should record stdout and stderr without raising."""

    result = initialize_service_module._run_command(
        helper_repo,
        InitializeCommand(
            name="capture",
            argv=(
                initialize_service_module.sys.executable,
                "-c",
                "import sys; print('out'); print('err', file=sys.stderr)",
            ),
            display="python -c capture",
        ),
    )

    assert result.returncode == 0
    assert "out" in result.stdout
    assert "err" in result.stderr


def test_command_environment_isolates_initialize_coverage_file(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize test runs should use a repo-local isolated coverage database."""

    monkeypatch.delenv("COVERAGE_FILE", raising=False)
    environment = initialize_service_module._command_environment(
        helper_repo,
        InitializeCommand(
            name="tests",
            argv=("uv", "run", "pytest", "--cov=src"),
            display="uv run pytest --cov=src",
        ),
    )

    coverage_root = (helper_repo / ".pytest_cache" / "coverage").resolve()
    assert coverage_root.is_dir()
    assert environment["COVERAGE_FILE"].startswith(str(coverage_root))


def test_command_environment_leaves_non_test_commands_unmodified(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-test commands should not add initialize-only coverage overrides."""

    monkeypatch.delenv("COVERAGE_FILE", raising=False)
    environment = initialize_service_module._command_environment(
        helper_repo,
        InitializeCommand(
            name="typecheck",
            argv=("uv", "run", "pyright"),
            display="uv run pyright",
        ),
    )

    assert "COVERAGE_FILE" not in environment


def test_load_pyproject_data_handles_missing_and_invalid_toml(helper_repo: Path) -> None:
    """Pyproject loading should fail closed for missing or invalid TOML files."""

    missing, missing_error = initialize_service_module._load_pyproject_data(
        helper_repo / "missing.toml"
    )
    invalid_path = helper_repo / "invalid.toml"
    invalid_path.write_text("[project\nname='broken'\n", encoding="utf-8")

    assert missing == {}
    assert missing_error is None
    invalid, invalid_error = initialize_service_module._load_pyproject_data(invalid_path)
    assert invalid == {}
    assert invalid_error == (
        "`pyproject.toml` is malformed. Fix the TOML before running initialize apply."
    )


def test_project_name_and_module_name_helpers_cover_fallbacks(helper_repo: Path) -> None:
    """Project-name helpers should cover empty metadata and invalid module names."""

    assert initialize_service_module._infer_project_name(helper_repo, {}) == helper_repo.name
    (helper_repo / "src" / "custom_pkg").mkdir(parents=True)
    (helper_repo / "src" / "custom_pkg" / "__init__.py").write_text("", encoding="utf-8")
    assert (
        initialize_service_module._infer_module_name(
            helper_repo,
            "sample-app",
            {},
        )
        == "custom_pkg"
    )
    flat_repo = helper_repo / "flat"
    flat_repo.mkdir()
    (flat_repo / "custom_flat").mkdir()
    (flat_repo / "custom_flat" / "__init__.py").write_text("", encoding="utf-8")
    assert (
        initialize_service_module._infer_module_name(flat_repo, "sample-app", {})
        == "custom_flat"
    )
    assert initialize_service_module._sanitize_module_name("123 bad-name!") == "app_123_bad_name"
    assert initialize_service_module._sanitize_module_name("!!!") == "app"


def test_collect_python_dependencies_and_requires_python_cover_optional_sections() -> None:
    """Dependency extraction should include project, optional, and dev-group dependencies."""

    pyproject_data = {
        "project": {
            "dependencies": ["fastapi>=0.115.0"],
            "optional-dependencies": {"dev": ["sqlalchemy>=2.0.0"]},
            "requires-python": ">=3.12",
        },
        "dependency-groups": {
            "dev": ["pyright>=1.1.405"],
        },
    }

    dependencies = initialize_service_module._collect_python_dependencies(pyproject_data)

    assert dependencies == (
        "fastapi>=0.115.0",
        "sqlalchemy>=2.0.0",
        "pyright>=1.1.405",
    )
    assert initialize_service_module._extract_requires_python(pyproject_data) == ">=3.12"
    assert initialize_service_module._extract_requires_python({}) is None


def test_explicit_wheel_packages_and_src_discovery_cover_empty_shapes(helper_repo: Path) -> None:
    """Package discovery should handle explicit wheel paths and empty repos cleanly."""

    explicit = initialize_service_module._extract_explicit_wheel_packages(
        {
            "tool": {
                "hatch": {
                    "build": {
                        "targets": {
                            "wheel": {
                                "packages": ["src/custom_pkg"],
                            }
                        }
                    }
                }
            }
        }
    )

    assert explicit == ("custom_pkg",)
    assert initialize_service_module._discover_src_packages(helper_repo) == ()
    flat_root = helper_repo / "flat_pkg"
    flat_root.mkdir()
    (flat_root / "__init__.py").write_text("", encoding="utf-8")
    assert initialize_service_module._discover_flat_packages(helper_repo) == ("flat_pkg",)
    assert initialize_service_module._package_dir_for_module(helper_repo, "flat_pkg") == Path(
        "flat_pkg"
    )


def test_python_version_selection_and_constraint_helpers_cover_fallbacks(
    helper_repo: Path,
) -> None:
    """Version helpers should cover bounded fallback and unknown constraint shapes."""

    version, source = initialize_service_module._select_python_version(
        project_root=helper_repo,
        requires_python="<3.12",
    )

    assert version == "3.11"
    assert source == "requires-python constrained preferred baseline (<3.12)"
    assert initialize_service_module._parse_version_constraint("python>=3.12") == (None, None)
    assert initialize_service_module._extract_first_python_version("no version") is None
    assert initialize_service_module._fallback_python_version(">=4.8,<4.10") == "4.9"
    assert initialize_service_module._fallback_python_version("<3.0") is None


def test_project_metadata_helpers_respect_dynamic_version_fields(helper_repo: Path) -> None:
    """Dynamic PEP 621 fields should not be overwritten with static scaffold values."""

    pyproject_path = helper_repo / "dynamic.toml"
    pyproject_path.write_text(
        "[project]\nname = 'sample-app'\ndynamic = ['version']\n",
        encoding="utf-8",
    )

    assert initialize_service_module._ensure_project_metadata(
        pyproject_path,
        project_name="sample-app",
        python_version="3.14",
    )

    content = pyproject_path.read_text(encoding="utf-8")
    assert 'dynamic = [\'version\']' in content
    assert 'version = "0.1.0"' not in content


def test_dynamic_version_support_detection_covers_supported_and_blocked_shapes() -> None:
    """Dynamic-version support detection should follow the configured build backend."""

    assert (
        initialize_service_module._supports_dynamic_version(
            {
                "project": {"dynamic": ["version"]},
                "build-system": {"build-backend": "hatchling.build"},
                "tool": {"hatch": {"version": {"path": "src/sample_app/__init__.py"}}},
            }
        )
        is True
    )
    assert (
        initialize_service_module._supports_dynamic_version(
            {
                "project": {"dynamic": ["version"]},
                "build-system": {"build-backend": "setuptools.build_meta"},
                "tool": {"setuptools_scm": {"version_scheme": "guess-next-dev"}},
            }
        )
        is True
    )
    assert (
        initialize_service_module._supports_dynamic_version(
            {"project": {"dynamic": ["version"]}}
        )
        is False
    )
    assert initialize_service_module._extract_project_dynamic_fields(
        {"project": {"dynamic": ["version", "readme"]}}
    ) == {"version", "readme"}


def test_package_layout_helpers_cover_src_and_flat_layouts() -> None:
    """Layout helpers should derive validation targets for both supported package shapes."""

    src_package = Path("src") / "sample_app"
    flat_package = Path("sample_app")

    assert initialize_service_module._source_root_for_package(src_package) == "src"
    assert initialize_service_module._source_root_for_package(flat_package) == "sample_app"
    assert initialize_service_module._coverage_target(src_package) == "src"
    assert initialize_service_module._coverage_target(flat_package) == "sample_app"
    assert (
        initialize_service_module._coverage_addopts(flat_package)
        == "--cov=sample_app --cov-report=term-missing --cov-fail-under=95"
    )


def test_requires_python_supports_additional_operators() -> None:
    """Constraint evaluation should support strict, exact, and compatible releases."""

    assert initialize_service_module._requires_python_allows_version(">3.12", "3.13") is True
    assert initialize_service_module._requires_python_allows_version("<=3.13", "3.14") is False
    assert initialize_service_module._requires_python_allows_version("==3.14", "3.14") is True
    assert initialize_service_module._requires_python_allows_version("~=3.12", "3.13") is True
    assert initialize_service_module._requires_python_allows_version("!=3.14", "3.14") is False


def test_resolve_uv_command_prefix_delegates_to_shared_resolver(
    helper_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should use the same validated uv resolver as setup/develop/review."""

    seen_roots: list[Path | None] = []

    def fake_shared_resolver(
        *,
        untrusted_root: Path | None = None,
    ) -> tuple[str, ...]:
        seen_roots.append(untrusted_root)
        return ("uv",)

    monkeypatch.setattr(
        initialize_service_module,
        "_shared_resolve_uv_command_prefix",
        fake_shared_resolver,
    )

    assert initialize_service_module._resolve_uv_command_prefix(helper_repo) == ("uv",)
    assert seen_roots == [helper_repo]


def test_materialize_uv_command_passthrough_and_venv_validation(helper_repo: Path) -> None:
    """Non-uv commands should pass through unchanged and venv validation should be strict."""

    command = InitializeCommand(
        name="noop",
        argv=("python", "-V"),
        display="python -V",
    )
    assert (
        initialize_service_module._materialize_uv_command(command, ("uv",))
        is command
    )

    invalid_venv = helper_repo / ".venv-invalid"
    invalid_venv.mkdir()
    assert initialize_service_module._is_valid_local_venv(invalid_venv) is False
    assert initialize_service_module._local_venv_version(invalid_venv) is None


def test_append_block_helpers_cover_missing_and_present_markers(helper_repo: Path) -> None:
    """Block append helpers should cover missing files and existing markers cleanly."""

    path = helper_repo / "pyproject.toml"
    path.write_text("[project]\nname='sample-app'", encoding="utf-8")

    assert initialize_service_module._append_block_if_missing(
        helper_repo / "missing.toml",
        "[tool.ruff]",
        "[tool.ruff]\nline-length = 100\n",
    ) is False
    assert initialize_service_module._append_block_if_missing(
        path,
        "[tool.ruff]",
        "[tool.ruff]\nline-length = 100\n",
    ) is True
    assert initialize_service_module._append_block_if_missing(
        path,
        "[tool.ruff]",
        "[tool.ruff]\nline-length = 100\n",
    ) is False
    assert initialize_service_module._find_toml_section_bounds(
        path.read_text(encoding="utf-8"),
        "missing.section",
    ) is None


def test_normalize_operator_config_repairs_legacy_falsey_bridge_mode(helper_repo: Path) -> None:
    """Legacy bridge-mode values should be rewritten to the supported string literal."""

    config_path = helper_repo / "config" / "pydex.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        "default_scope: project\ncompatibility_bridge_mode: off\nuser_scope_enabled: false\n",
        encoding="utf-8",
    )

    assert initialize_service_module._normalize_operator_config(config_path) is True
    assert initialize_service_module._normalize_operator_config(config_path) is False
    normalized_operator_config = config_path.read_text(encoding="utf-8")
    assert 'compatibility_bridge_mode: "off"' in normalized_operator_config
    assert "codex_policy:" in normalized_operator_config
    assert "forbid_fast_mode: true" in normalized_operator_config
    assert "default_scope:" not in normalized_operator_config
    assert "user_scope_enabled:" not in normalized_operator_config


def test_normalize_operator_config_preserves_inline_codex_policy(helper_repo: Path) -> None:
    """Inline codex_policy YAML should not receive a duplicate default block."""

    config_path = helper_repo / "config" / "pydex.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        'compatibility_bridge_mode: "off"\ncodex_policy: {forbid_fast_mode: true}\n',
        encoding="utf-8",
    )

    assert initialize_service_module._normalize_operator_config(config_path) is False
    normalized_operator_config = config_path.read_text(encoding="utf-8")
    assert normalized_operator_config.count("codex_policy:") == 1
    assert "profiles:" not in normalized_operator_config


def test_dependency_group_package_helpers_cover_missing_sections(helper_repo: Path) -> None:
    """Dependency-group helpers should add missing dev blocks and no-op when already satisfied."""

    path = helper_repo / "groups.toml"
    path.write_text("[dependency-groups]\nprod = []\n", encoding="utf-8")

    assert initialize_service_module._ensure_dependency_group_packages(
        helper_repo / "missing.toml",
        ['"ruff>=0.11.13"'],
    ) is False
    assert initialize_service_module._ensure_dependency_group_packages(
        path,
        ['"ruff>=0.11.13"'],
    ) is True
    assert initialize_service_module._ensure_dependency_group_packages(
        path,
        ['"ruff>=0.11.13"'],
    ) is False


def test_project_metadata_helpers_cover_missing_targets(helper_repo: Path) -> None:
    """Project metadata helpers should fail closed when the target file or section is absent."""

    missing = helper_repo / "missing.toml"
    assert initialize_service_module._ensure_project_metadata(
        missing,
        project_name="sample-app",
        python_version="3.14",
    ) is False
    assert initialize_service_module._ensure_toml_key_in_section(
        helper_repo / "pyproject.toml",
        "missing.section",
        "name",
        '"sample-app"',
    ) is False
    assert (
        initialize_service_module._normalize_operator_config(
            helper_repo / "config" / "missing.yaml"
        )
        is False
    )


def test_pytest_coverage_addopts_handles_missing_sections_and_new_entries(
    helper_repo: Path,
) -> None:
    """Pytest addopts helper should fail closed on missing sections and append when absent."""

    missing_path = helper_repo / "missing.toml"
    assert (
        initialize_service_module._ensure_pytest_coverage_addopts(
            missing_path,
            Path("src") / "sample_app",
        )
        is False
    )

    no_section = helper_repo / "no-section.toml"
    no_section.write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    assert (
        initialize_service_module._ensure_pytest_coverage_addopts(
            no_section,
            Path("src") / "sample_app",
        )
        is False
    )

    path = helper_repo / "pytest.toml"
    path.write_text("[tool.pytest.ini_options]\nminversion = '8.0'\n", encoding="utf-8")
    assert (
        initialize_service_module._ensure_pytest_coverage_addopts(
            path,
            Path("sample_app"),
        )
        is True
    )
    assert (
        initialize_service_module._ensure_pytest_coverage_addopts(
            path,
            Path("sample_app"),
        )
        is False
    )
    assert "--cov=sample_app" in path.read_text(encoding="utf-8")


def test_required_dev_packages_include_optional_mypy() -> None:
    """Required dev package selection should only add mypy for Pydantic-heavy projects."""

    assert '"mypy>=1.11.0"' not in initialize_service_module._required_dev_packages(False)
    assert '"mypy>=1.11.0"' in initialize_service_module._required_dev_packages(True)
    assert initialize_service_module._PYPLEXITY_DEPENDENCY in (
        initialize_service_module._required_dev_packages(False)
    )
