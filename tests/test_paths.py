"""Path resolution tests for the PyDex package foundation."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pydex import paths as paths_module
from pydex.paths import (
    compatibility_state_root,
    find_project_root,
    logging_config_path,
    operator_command,
    operator_python_executable,
    package_root,
    project_operator_root,
    project_python_executable,
    require_auxiliary_operator_python,
    require_local_operator_python,
    runtime_owner_root,
    runtime_state_root,
)


def _ignore_all_project_markers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a tmp directory behave like it has no PyDex, Python, or Git parent root."""

    def no_project_root(_path: Path) -> bool:
        return False

    monkeypatch.setattr(paths_module, "_looks_like_project_root", no_project_root)
    monkeypatch.setattr(paths_module, "_looks_like_uninitialized_project_root", no_project_root)


def _isolate_markers_to_target(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    """Make root discovery ignore parent repo markers while preserving target semantics."""

    resolved_target = target.resolve()
    real_project_root = paths_module._looks_like_project_root
    real_uninitialized_root = paths_module._looks_like_uninitialized_project_root

    def target_project_root(candidate: Path) -> bool:
        return candidate.resolve() == resolved_target and real_project_root(candidate)

    def target_uninitialized_root(candidate: Path) -> bool:
        return candidate.resolve() == resolved_target and real_uninitialized_root(candidate)

    monkeypatch.setattr(paths_module, "_looks_like_project_root", target_project_root)
    monkeypatch.setattr(
        paths_module,
        "_looks_like_uninitialized_project_root",
        target_uninitialized_root,
    )


def test_find_project_root_walks_up_from_nested_path(tmp_path: Path) -> None:
    """Project root detection should work from nested directories."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "sample_app").mkdir(parents=True)
    nested = tmp_path / "src" / "sample_app" / "nested"
    nested.mkdir(parents=True)

    assert find_project_root(nested) == tmp_path


def test_find_project_root_accepts_initialized_pydex_state_without_pyproject(
    tmp_path: Path,
) -> None:
    """After setup, `.pydex` should identify the project until initialize writes metadata."""

    (tmp_path / ".pydex" / "state").mkdir(parents=True)
    nested = tmp_path / "docs"
    nested.mkdir()

    assert find_project_root(nested) == tmp_path


def test_find_project_root_prefers_existing_parent_before_uninitialized_fallback(
    tmp_path: Path,
) -> None:
    """Bare-root setup mode should not split runtime state from an existing parent repo."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='parent'\n", encoding="utf-8")
    nested = tmp_path / "src" / "package"
    nested.mkdir(parents=True)

    assert find_project_root(nested, allow_uninitialized=True) == tmp_path


def test_find_project_root_uses_nested_git_root_before_parent_repo(
    tmp_path: Path,
) -> None:
    """A nested git repo without pyproject should still be a valid bare setup root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='parent'\n", encoding="utf-8")
    nested_repo = tmp_path / "examples" / "bare-app"
    (nested_repo / ".git").mkdir(parents=True)

    assert find_project_root(nested_repo, allow_uninitialized=True) == nested_repo


def test_find_project_root_uses_parent_git_root_for_nested_setup(
    tmp_path: Path,
) -> None:
    """Setup mode should reuse a bare Git parent before falling back to the cwd."""

    (tmp_path / ".git").mkdir()
    nested = tmp_path / "src" / "package"
    nested.mkdir(parents=True)

    assert find_project_root(nested, allow_uninitialized=True) == tmp_path


def test_find_project_root_can_use_explicit_uninitialized_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup needs an explicit current directory root before project files exist."""

    _ignore_all_project_markers(monkeypatch)

    assert find_project_root(tmp_path, allow_uninitialized=True) == tmp_path


def test_find_project_root_rejects_unmarked_directory_without_setup_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict project discovery should still reject empty directories."""

    _ignore_all_project_markers(monkeypatch)

    with pytest.raises(FileNotFoundError):
        find_project_root(tmp_path)


def test_find_project_root_rejects_empty_pydex_directory_without_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stray `.pydex` directory should not mark initialized runtime state."""

    (tmp_path / ".pydex").mkdir()
    _isolate_markers_to_target(monkeypatch, tmp_path)

    with pytest.raises(FileNotFoundError):
        find_project_root(tmp_path)


def test_find_project_root_rejects_bare_git_repo_without_setup_mode(tmp_path: Path) -> None:
    """Bare git repositories should not become PyDex roots outside setup bootstrap mode."""

    (tmp_path / ".git").mkdir()

    with pytest.raises(FileNotFoundError):
        find_project_root(tmp_path)


def test_find_project_root_raises_when_repo_shape_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project root detection should fail loudly outside a PyDex repo."""

    def no_project_root(_path: Path) -> bool:
        return False

    monkeypatch.setattr(paths_module, "_looks_like_project_root", no_project_root)

    with pytest.raises(FileNotFoundError):
        find_project_root(tmp_path)


def test_helper_paths_are_resolved_from_project_root(tmp_path: Path) -> None:
    """Derived config and runtime paths should stay under the repo root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "sample_app").mkdir(parents=True)

    assert logging_config_path(tmp_path) == tmp_path / "config" / "logging.yaml"
    assert runtime_state_root(tmp_path) == tmp_path / ".pydex"
    assert compatibility_state_root(tmp_path) == tmp_path / ".codex-memory"


def test_runtime_owner_root_rejects_empty_pointer(tmp_path: Path) -> None:
    """An empty shared-root pointer should fail closed."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = tmp_path / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("\n", encoding="utf-8")

    with pytest.raises(ValueError, match="is empty"):
        runtime_owner_root(tmp_path)


def test_runtime_owner_root_rejects_invalid_pointer_target(tmp_path: Path) -> None:
    """A shared-root pointer should resolve to a valid PyDex project root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = tmp_path / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text(str(tmp_path / "missing-owner"), encoding="utf-8")

    with pytest.raises(ValueError, match="does not resolve to a valid PyDex project root"):
        runtime_owner_root(tmp_path)


def test_runtime_owner_root_resolves_relative_pointer(tmp_path: Path) -> None:
    """A relative shared-root pointer should resolve from the current project root."""

    owner_root = tmp_path / "owner"
    owner_root.mkdir()
    (owner_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")

    worktree_root = owner_root / "worktrees" / "lane-a"
    worktree_root.mkdir(parents=True)
    (worktree_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = worktree_root / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("..\\..", encoding="utf-8")

    assert runtime_owner_root(worktree_root) == owner_root.resolve()
    assert runtime_state_root(worktree_root) == owner_root.resolve() / ".pydex"
    assert compatibility_state_root(worktree_root) == owner_root.resolve() / ".codex-memory"


def test_runtime_owner_root_rejects_pointer_to_unrelated_valid_repo(tmp_path: Path) -> None:
    """A shared-root pointer must only target the owner for this checkout, not any valid repo."""

    owner_root = tmp_path / "owner"
    owner_root.mkdir()
    (owner_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")

    unrelated_root = tmp_path / "other-owner"
    unrelated_root.mkdir()
    (unrelated_root / "pyproject.toml").write_text(
        "[project]\nname='pydex-other'\n",
        encoding="utf-8",
    )

    worktree_root = owner_root.parent / ".pydex-worktrees" / owner_root.name / "lane-a"
    worktree_root.mkdir(parents=True)
    (worktree_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = worktree_root / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text(str(unrelated_root), encoding="utf-8")

    with pytest.raises(ValueError, match="managed PyDex owner root"):
        runtime_owner_root(worktree_root)


def test_operator_helpers_prefer_checkout_local_operator_over_shared_runtime(
    tmp_path: Path,
) -> None:
    """Operator helpers should stay anchored to the active checkout even with shared state."""

    owner_root = tmp_path / "owner"
    owner_root.mkdir()
    (owner_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    owner_python = owner_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    owner_python.parent.mkdir(parents=True)
    owner_python.write_text("", encoding="utf-8")

    worktree_root = owner_root / "worktrees" / "lane-a"
    worktree_root.mkdir(parents=True)
    (worktree_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = worktree_root / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("..\\..", encoding="utf-8")
    local_python = worktree_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    local_python.parent.mkdir(parents=True, exist_ok=True)
    local_python.write_text("", encoding="utf-8")
    local_launcher = worktree_root / ".pydex" / "operator" / "Scripts" / "pydex.exe"
    local_launcher.write_text("", encoding="utf-8")

    assert project_operator_root(worktree_root) == worktree_root / ".pydex" / "operator"
    assert operator_python_executable(worktree_root) == local_python
    assert require_local_operator_python(worktree_root) == local_python
    assert operator_command(worktree_root) == [str(local_launcher)]


def test_require_local_operator_python_fails_closed_when_missing(tmp_path: Path) -> None:
    """Checkout-local packaged-operator helpers should fail closed when absent."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="checkout-local packaged operator"):
        require_local_operator_python(tmp_path)


def test_require_auxiliary_operator_python_falls_back_to_repo_local_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auxiliary operator helpers should accept a repo-local `.venv` fallback."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_true(*_args: object, **_kwargs: object) -> bool:
        return True

    monkeypatch.setattr(paths_module, "_interpreter_supports_pydex_module", probe_true)

    assert require_auxiliary_operator_python(tmp_path) == venv_python


def test_require_auxiliary_operator_python_rejects_nonimportable_repo_local_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repo-local `.venv` fallback must actually be able to run the PyDex module."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_false(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(paths_module, "_interpreter_supports_pydex_module", probe_false)

    with pytest.raises(FileNotFoundError, match="can run `python -m pydex`"):
        require_auxiliary_operator_python(tmp_path)


def test_project_python_executable_falls_back_when_repo_local_venv_is_not_runnable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch fallback should ignore a repo-local `.venv` that cannot import PyDex."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_false(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(paths_module, "_interpreter_supports_pydex_module", probe_false)

    assert project_python_executable(tmp_path) == Path(sys.executable)


def test_interpreter_supports_pydex_module_uses_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bad repo-local interpreter probe should fail closed instead of hanging."""

    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")

    def fake_run(*_args: object, **kwargs: object) -> object:
        assert kwargs["timeout"] == paths_module.PYDEX_MODULE_PROBE_TIMEOUT_SECONDS
        raise paths_module.subprocess.TimeoutExpired(cmd=str(python), timeout=1)

    monkeypatch.setattr(paths_module.subprocess, "run", fake_run)

    assert paths_module._interpreter_supports_pydex_module(
        python,
        project_root=tmp_path,
    ) is False


def test_package_root_points_to_installed_package_dir() -> None:
    """The package root helper should resolve to the package directory."""

    assert package_root().name == "pydex"
