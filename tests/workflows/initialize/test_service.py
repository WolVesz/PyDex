"""Service-level tests for the PyDex initialize workflow."""

from __future__ import annotations

from pathlib import Path

import pytest

from pydex.initialize.service import (
    CommandExecution,
    InitializeCommand,
    InitializeContext,
    InitializeRuntimeService,
)
from pydex.workflows.initialize.service import InitializeWorkflowService


def _uv_command(_project_root: Path | None = None) -> tuple[str, ...]:
    del _project_root
    return ("uv",)


def _missing_uv(_project_root: Path | None = None) -> None:
    del _project_root
    return None


def _missing_project_root(
    _start: Path | None = None,
    *,
    allow_uninitialized: bool = False,
) -> Path:
    del _start
    del allow_uninitialized
    raise FileNotFoundError("Could not find a PyDex project root")


@pytest.fixture()
def initialize_repo(tmp_path: Path) -> Path:
    """Create a minimal generic Python repo for initialize-service tests."""

    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'sample-app'\nrequires-python = '>=3.12'\n",
        encoding="utf-8",
    )
    return tmp_path


def test_inspect_prefers_python_314_when_allowed(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize inspection should prefer Python 3.14 when the repo allows it."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy="recommended",
        )
    )

    assert inspection.profile == "cli"
    assert inspection.python_version == "3.14"
    assert inspection.python_version_source == "preferred Python baseline"
    assert initialize_repo / "config" / "pydex.yaml" in inspection.missing_paths


def test_inspect_respects_requires_python_upper_bound(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize inspection should downgrade from 3.14 when `requires-python` forbids it."""

    (initialize_repo / "pyproject.toml").write_text(
        "[project]\nname = 'sample-app'\nrequires-python = '>=3.12,<3.14'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert inspection.python_version == "3.13"
    assert "requires-python constrained preferred baseline" in inspection.python_version_source


def test_inspect_blocks_when_python_version_pin_conflicts_with_requires_python(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should fail closed when `.python-version` contradicts `requires-python`."""

    (initialize_repo / ".python-version").write_text("3.11\n", encoding="utf-8")
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert inspection.python_version == "3.11"
    assert inspection.python_version_source == ".python-version"
    assert inspection.blocked_reasons == (
        "The pinned `.python-version` selects Python 3.11, but `requires-python` (>=3.12) "
        "does not allow it. Update the pin or the project constraint before rerunning initialize.",
    )


def test_inspect_blocks_without_plan_intent_or_uv(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should fail closed when canonical planning context is missing."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _missing_uv)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision=None,
            next_ready_work_id=None,
            target_outcome=None,
            desired_final_output=None,
            purpose=None,
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert inspection.blocked_reasons == (
        "No accepted plan revision is available in canonical state. "
        "Run `pydex plan draft` first.",
        "No accepted intent contract is available for initialization. "
        "Run `pydex plan draft` first.",
        "uv is not installed locally. Install it or rerun apply with "
        "--allow-toolchain-install.",
    )


def test_inspect_blocks_when_multiple_packages_make_module_selection_ambiguous(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should fail closed in ambiguous multi-package repos."""

    (initialize_repo / "src" / "alpha_pkg").mkdir(parents=True)
    (initialize_repo / "src" / "alpha_pkg" / "__init__.py").write_text("", encoding="utf-8")
    (initialize_repo / "src" / "beta_pkg").mkdir(parents=True)
    (initialize_repo / "src" / "beta_pkg" / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert inspection.blocked_reasons == (
        "Initialize could not infer the package root because the repo already "
        "contains multiple `src/*` packages. Add explicit wheel package "
        "metadata or narrow the repo structure before rerunning initialize.",
    )


def test_inspect_blocks_when_wheel_metadata_declares_multiple_packages(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should fail closed when wheel metadata names multiple packages."""

    (initialize_repo / "pyproject.toml").write_text(
        "[project]\nname = 'sample-app'\nrequires-python = '>=3.12'\n\n"
        "[tool.hatch.build.targets.wheel]\n"
        'packages = ["src/alpha_pkg", "src/beta_pkg"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert inspection.blocked_reasons == (
        "Initialize could not infer the package root because wheel-package metadata "
        "declares multiple package entries. Narrow the wheel package configuration to "
        "one authoritative package before rerunning initialize.",
    )


def test_apply_creates_scaffold_and_runs_validation(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should scaffold the repo, bootstrap uv, and run validation."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy="recommended",
        )
    )

    assert execution.blocked_reasons == ()
    assert initialize_repo / "config" / "pydex.yaml" in execution.created_files
    assert initialize_repo / "tests" / "test_smoke.py" in execution.created_files
    assert [result.name for result in execution.toolchain_results] == [
        "create_venv",
        "sync_dependencies",
    ]
    assert [result.name for result in execution.validation_results] == [
        "tests",
        "lint",
        "typecheck",
        "dependency_audit",
        "quality_gate",
        "package_import",
    ]
    readme = (initialize_repo / "README.md").read_text(encoding="utf-8")
    assert "Build a Python CLI." in readme


def test_apply_rejects_empty_validation_reuse_override(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partial reuse override must not suppress the current validation harness."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    context = InitializeContext(
        plan_revision="plan-test",
        next_ready_work_id="work-010-initialize-project",
        target_outcome="Build a Python CLI.",
        desired_final_output="A packaged CLI.",
        purpose="Operators need a repeatable command surface.",
        accepted_defaults=(),
        worktree_policy="recommended",
    )

    def successful_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", successful_run)
    service = InitializeRuntimeService(initialize_repo)
    first_execution = service.apply(context)
    assert first_execution.blocked_reasons == ()

    def reused_venv_bootstrap(
        **_: object,
    ) -> tuple[tuple[CommandExecution, ...], tuple[str, ...]]:
        return (
            (
                CommandExecution(
                    name="create_venv",
                    argv=("uv", "venv"),
                    display="uv venv",
                    returncode=0,
                    stdout="Reusing existing repo-local `.venv`.",
                    stderr="",
                ),
            ),
            (),
        )

    executed_validation: list[str] = []

    def record_validation(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        executed_validation.append(command.name)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._bootstrap_toolchain", reused_venv_bootstrap)
    monkeypatch.setattr("pydex.initialize.service._run_command", record_validation)

    second_execution = service.apply(context, validation_results_override=tuple())

    assert second_execution.created_files == ()
    assert second_execution.updated_files == ()
    assert executed_validation == [
        "tests",
        "lint",
        "typecheck",
        "dependency_audit",
        "quality_gate",
        "package_import",
    ]
    assert "Reused matching initialize validation evidence." not in second_execution.notes


def test_apply_does_not_mutate_repo_when_prerequisite_toolchain_install_fails(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked prerequisite toolchain preparation should not scaffold project files."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _missing_uv)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=1,
            stdout="",
            stderr=f"{command.name} failed",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy="recommended",
        ),
        allow_toolchain_install=True,
    )

    assert execution.blocked_reasons == (
        "Unable to install uv automatically.",
        "uv is not installed locally. Install it first or rerun with --allow-toolchain-install.",
    )
    assert execution.toolchain_results[0].name == "install_uv"
    assert execution.created_files == ()
    assert execution.updated_files == ()
    assert not (initialize_repo / "README.md").exists()
    assert not (initialize_repo / "AGENTS.md").exists()
    assert not (initialize_repo / ".python-version").exists()
    assert not (initialize_repo / "config" / "pydex.yaml").exists()


def test_workflow_inspect_requires_setup_before_bare_repo_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The high-level initialize workflow should require setup-created runtime state."""

    monkeypatch.setattr("pydex.state.layout.find_project_root", _missing_project_root)

    with pytest.raises(FileNotFoundError, match="Could not find a PyDex project root"):
        InitializeWorkflowService(tmp_path).inspect_current_project()
    assert not (tmp_path / ".pydex").exists()


def test_workflow_apply_requires_setup_before_bare_repo_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The high-level initialize workflow should not bootstrap a bare repo path."""

    monkeypatch.setattr("pydex.state.layout.find_project_root", _missing_project_root)

    with pytest.raises(FileNotFoundError, match="Could not find a PyDex project root"):
        InitializeWorkflowService(tmp_path).apply_current_project()
    assert not (tmp_path / ".pydex").exists()
    assert not (tmp_path / "pyproject.toml").exists()


def test_apply_blocks_when_post_init_harness_fails(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should fail closed when the post-init harness does not pass."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        returncode = 1 if command.name == "typecheck" else 0
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=returncode,
            stdout="",
            stderr="pyright failed" if returncode else "",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.blocked_reasons == (
        "Post-init harness validation failed. Fix the local baseline before development starts.",
    )
    assert any(
        result.name == "typecheck" and result.returncode == 1
        for result in execution.validation_results
    )


def test_apply_reuses_inspection_uv_resolution(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Apply should not probe uv twice after inspect already resolved it."""

    resolve_calls = 0

    def fake_resolve(_project_root: Path | None = None) -> tuple[str, ...]:
        del _project_root
        nonlocal resolve_calls
        resolve_calls += 1
        return ("uv",)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", fake_resolve)
    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    execution = InitializeRuntimeService(initialize_repo).apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.blocked_reasons == ()
    assert resolve_calls == 1


def test_apply_returns_early_when_plan_or_intent_is_missing(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should stop before scaffolding when canonical state is missing."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision=None,
            next_ready_work_id=None,
            target_outcome=None,
            desired_final_output=None,
            purpose=None,
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.created_files == ()
    assert execution.updated_files == ()
    assert execution.validation_results == ()
    assert execution.blocked_reasons == (
        "No accepted plan revision is available in canonical state. "
        "Run `pydex plan draft` first.",
        "No accepted intent contract is available for initialization. "
        "Run `pydex plan draft` first.",
    )


def test_apply_blocks_on_malformed_pyproject(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should fail closed when `pyproject.toml` is malformed."""

    (initialize_repo / "pyproject.toml").write_text("[project\nname='broken'\n", encoding="utf-8")
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.created_files == ()
    assert execution.updated_files == ()
    assert execution.blocked_reasons == (
        "`pyproject.toml` is malformed. Fix the TOML before running initialize apply.",
    )


def test_apply_returns_toolchain_blockers_without_validation(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should return the blocked toolchain result before validation."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    def fake_bootstrap_toolchain(
        **_: object,
    ) -> tuple[tuple[CommandExecution, ...], tuple[str, ...]]:
        return (
            (
                CommandExecution(
                    name="create_venv",
                    argv=("uv", "venv"),
                    display="uv venv",
                    returncode=1,
                    stdout="",
                    stderr="blocked",
                ),
            ),
            ("uv could not create the repo-local `.venv`.",),
        )

    monkeypatch.setattr("pydex.initialize.service._bootstrap_toolchain", fake_bootstrap_toolchain)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.validation_results == ()
    assert execution.toolchain_results[0].name == "create_venv"
    assert execution.blocked_reasons == ("uv could not create the repo-local `.venv`.",)


def test_apply_returns_uv_missing_when_bootstrap_yields_no_prefix(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should still fail closed if no runtime prefix is available."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _missing_uv)
    def fake_bootstrap_toolchain(
        **_: object,
    ) -> tuple[tuple[CommandExecution, ...], tuple[str, ...]]:
        return (), ()

    monkeypatch.setattr("pydex.initialize.service._bootstrap_toolchain", fake_bootstrap_toolchain)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.toolchain_results == ()
    assert execution.validation_results == ()
    assert execution.blocked_reasons == (
        "uv is not installed locally. Install it or rerun apply with "
        "--allow-toolchain-install.",
    )


def test_apply_does_not_mutate_repo_when_uv_is_missing_and_install_is_not_allowed(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should fail closed before scaffolding when uv is unavailable locally."""

    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _missing_uv)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.created_files == ()
    assert execution.updated_files == ()
    assert execution.toolchain_results == ()
    assert not (initialize_repo / ".python-version").exists()
    assert not (initialize_repo / "README.md").exists()
    assert not (initialize_repo / "AGENTS.md").exists()
    assert execution.blocked_reasons == (
        "uv is not installed locally. Install it or rerun apply with "
        "--allow-toolchain-install.",
    )


def test_apply_normalizes_existing_pyproject_and_respects_existing_package(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should normalize a minimal repo without creating a shadow package."""

    (initialize_repo / "src" / "custom_pkg").mkdir(parents=True)
    (initialize_repo / "src" / "custom_pkg" / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.blocked_reasons == ()
    assert execution.inspection.module_name == "custom_pkg"
    assert not (initialize_repo / "src" / "sample_app" / "__init__.py").exists()
    assert initialize_repo / "src" / "custom_pkg" / "logging_config.py" in execution.created_files
    pyproject_content = (initialize_repo / "pyproject.toml").read_text(encoding="utf-8")
    assert "[build-system]" in pyproject_content
    assert 'version = "0.1.0"' in pyproject_content
    assert "[dependency-groups]" in pyproject_content
    assert "[tool.hatch.build.targets.wheel]" in pyproject_content
    assert 'packages = ["src/custom_pkg"]' in pyproject_content
    logging_content = (initialize_repo / "config" / "logging.yaml").read_text(encoding="utf-8")
    assert "custom_pkg.logging_config.JsonFormatter" in logging_content
    assert any(
        result.name == "package_import" and "custom_pkg" in result.display
        for result in execution.validation_results
    )


def test_apply_normalizes_existing_flat_layout_package_without_shadowing(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should reuse a flat package root when the repo already has one."""

    (initialize_repo / "custom_flat").mkdir()
    (initialize_repo / "custom_flat" / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.blocked_reasons == ()
    assert execution.inspection.module_name == "custom_flat"
    assert not (initialize_repo / "src" / "sample_app" / "__init__.py").exists()
    assert initialize_repo / "custom_flat" / "logging_config.py" in execution.created_files
    pyproject_content = (initialize_repo / "pyproject.toml").read_text(encoding="utf-8")
    readme_content = (initialize_repo / "README.md").read_text(encoding="utf-8")
    assert 'packages = ["custom_flat"]' in pyproject_content
    assert (
        "uv run pytest --cov=custom_flat --cov-report=term-missing --cov-fail-under=95"
        in readme_content
    )


def test_apply_blocks_on_unsupported_dynamic_version_projects(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should fail closed when dynamic-version metadata is unsupported."""

    (initialize_repo / "pyproject.toml").write_text(
        "[project]\nname = 'sample-app'\ndynamic = ['version']\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    execution = service.apply(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert execution.created_files == ()
    assert execution.validation_results == ()
    assert execution.blocked_reasons == (
        "The project declares a dynamic version, but initialize cannot safely normalize it "
        "without explicit build-backend version configuration. Add supported dynamic-version "
        "metadata or pin a static version before rerunning initialize.",
    )
    pyproject_content = (initialize_repo / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = [\'version\']' in pyproject_content
    assert 'version = "0.1.0"' not in pyproject_content


def test_inspect_blocks_on_unsupported_dynamic_version_projects(
    initialize_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect should surface the dynamic-version blocker before initialize mutates the repo."""

    (initialize_repo / "pyproject.toml").write_text(
        "[project]\nname = 'sample-app'\ndynamic = ['version']\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeRuntimeService(initialize_repo)

    inspection = service.inspect(
        InitializeContext(
            plan_revision="plan-test",
            next_ready_work_id="work-010-initialize-project",
            target_outcome="Build a Python CLI.",
            desired_final_output="A packaged CLI.",
            purpose="Operators need a repeatable command surface.",
            accepted_defaults=(),
            worktree_policy=None,
        )
    )

    assert inspection.blocked_reasons == (
        "The project declares a dynamic version, but initialize cannot safely normalize it "
        "without explicit build-backend version configuration. Add supported dynamic-version "
        "metadata or pin a static version before rerunning initialize.",
    )
